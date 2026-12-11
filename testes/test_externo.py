# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Testes do programa externo (extensao/externo/nlpsolver_scipy.py) e do
protocolo (inclusive o Parar), SEM LibreOffice: uma "planilha falsa" em Python puro faz o papel
do avaliador, e o lado do LibreOffice (canal + sessao.servir) e o mesmo
codigo da extensao.

Uso:  python testes/test_externo.py      (ou: python -m pytest testes)
Precisa de um Python com SciPy (o mesmo que a extensao vai usar).
"""
import math
import os
import sys
import tempfile
import time
import types
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "extensao", "pythonpath"))

from nlpsolver_lo.avaliador import Interrompido  # noqa: E402
from nlpsolver_lo.canal import Canal  # noqa: E402
from nlpsolver_lo.sessao import conferir, servir  # noqa: E402

# Comando do Python externo nos testes. NLPSOLVER_TESTE_CMD (uma lista em JSON)
# troca o Python deste processo por outro, por exemplo um que so enxergue o
# NumPy e o SciPy descompactados pelo instalador.
import json  # noqa: E402
PYTHON_EXTERNO = json.loads(os.environ.get("NLPSOLVER_TESTE_CMD") or "null") or [sys.executable]


class PlanilhaFalsa(object):
    """Faz o papel do Avaliador: y = F(x), gradiente por diferenca finita."""

    def __init__(self, F):
        self.F = F
        self.n_aval = 0

    def aval(self, x):
        self.n_aval += 1
        return list(self.F([float(v) for v in x]))

    def avals(self, xs):
        return [self.aval(x) for x in xs]

    def grad(self, x, h):
        x = [float(v) for v in x]
        y0 = self.aval(x)
        dy = []
        for j, hj in enumerate(h):
            if not hj:
                dy.append([0.0] * len(y0))
                continue
            xj = list(x)
            xj[j] += hj
            yj = self.aval(xj)
            dy.append([(a - b) / hj for a, b in zip(yj, y0)])
        return y0, dy


def modelo(n, m, x0, obj, sentido, linhas, lb=None, ub=None, inteiras=(), linear=False, alvo=0.0):
    return {"n": n, "m": m, "x0": list(x0), "obj": obj, "sentido": sentido, "alvo": alvo,
            "lb": list(lb) if lb is not None else [0.0] * n,
            "ub": list(ub) if ub is not None else [math.inf] * n,
            "linhas": [{"rel": r, "a": list(a), "b": list(b)} for r, a, b in linhas],
            "origem_linhas": ["linha %d" % (i + 1) for i in range(len(linhas))],
            "inteiras": list(inteiras), "linear": linear, "motor": 2 if linear else 1,
            "nomes_x": ["x%d" % j for j in range(n)], "nomes_y": ["y%d" % k for k in range(m)]}


class PlanilhaQueInterrompe(PlanilhaFalsa):
    """Simula o Parar clicado no meio de um gradiente (o pulso do Avaliador)."""

    def __init__(self, F, no_gradiente):
        PlanilhaFalsa.__init__(self, F)
        self.no_gradiente = no_gradiente
        self.n_grad = 0

    def grad(self, x, h):
        self.n_grad += 1
        if self.n_grad == self.no_gradiente:
            raise Interrompido()
        return PlanilhaFalsa.grad(self, x, h)


def resolver(mod, F, opcoes=None, avaliador=None, deve_parar=None, pausado=None, planilha=None):
    canal = Canal(PYTHON_EXTERNO)
    try:
        ola = canal.receber(timeout=120)
        assert ola.get("ok"), ola
        canal.enviar({"cmd": "resolver", "modelo": mod, "opcoes": opcoes or {}, "planilha": planilha})
        progresso = []
        fim = servir(canal, avaliador or PlanilhaFalsa(F),
                     progresso=lambda msg: progresso.append(msg) and False,
                     timeout=300, pulso=(lambda: None) if deve_parar else None, deve_parar=deve_parar,
                     pausado=pausado)
        fim["_progresso"] = progresso
        return fim
    finally:
        canal.fechar()


ROSENBROCK = lambda x: [(1 - x[0]) ** 2 + 100 * (x[1] - x[0] ** 2) ** 2]


class TestesLineares(unittest.TestCase):
    def test_lp_simples(self):
        # min 2a + 3b  com  a + b >= 4,  a - b <= 1,  a, b >= 0  ->  a = 2,5; b = 1,5; custo 9,5
        F = lambda x: [2 * x[0] + 3 * x[1], x[0] + x[1], x[0] - x[1]]
        mod = modelo(2, 3, [0, 0], 0, "min", [(">=", ("y", 1), ("c", 4)), ("<=", ("y", 2), ("c", 1))],
                     linear=True)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertTrue(r["metodo"].startswith("LP"))
        self.assertAlmostEqual(r["x"][0], 2.5, places=7)
        self.assertAlmostEqual(r["x"][1], 1.5, places=7)

    def test_lp_inteiro(self):
        # max 5a + 4b  com  6a + 4b <= 24,  a + 2b <= 6, inteiros  ->  a = 4, b = 0 (relaxado daria 21)
        F = lambda x: [5 * x[0] + 4 * x[1], 6 * x[0] + 4 * x[1], x[0] + 2 * x[1]]
        mod = modelo(2, 3, [0, 0], 0, "max", [("<=", ("y", 1), ("c", 24)), ("<=", ("y", 2), ("c", 6))],
                     inteiras=[0, 1], linear=True)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertEqual(r["x"], [4.0, 0.0])

    def test_lp_inviavel(self):
        F = lambda x: [x[0] + x[1], x[0] + x[1]]
        mod = modelo(2, 2, [1, 1], 0, "min", [(">=", ("y", 1), ("c", 5)), ("<=", ("y", 1), ("c", 3))],
                     linear=True)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "inviavel", r)

    def test_lp_ilimitado(self):
        F = lambda x: [x[0] - x[1], x[0] - x[1]]
        mod = modelo(2, 2, [0, 0], 0, "max", [(">=", ("y", 1), ("c", 0))], linear=True)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "ilimitado", r)

    def test_restricao_entre_variaveis_e_celulas(self):
        # a <= y1 (lado direito e uma celula com formula), b fixo pelo limite
        F = lambda x: [x[0] + x[1], 3 - x[1]]
        mod = modelo(2, 2, [0, 0], 0, "max", [("<=", ("x", 0), ("y", 1))], ub=[math.inf, 1.0],
                     linear=True)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0] + r["x"][1], 3.0, places=7)


class TestesNaoLineares(unittest.TestCase):
    def test_rosenbrock_no_disco(self):
        # min (1-a)^2 + 100 (b - a^2)^2  com  a^2 + b^2 <= 1; otimo ~ (0,7864; 0,6177), f ~ 0,04568
        F = lambda x: [(1 - x[0]) ** 2 + 100 * (x[1] - x[0] ** 2) ** 2, x[0] ** 2 + x[1] ** 2]
        mod = modelo(2, 2, [0, 0], 0, "min", [("<=", ("y", 1), ("c", 1))],
                     lb=[-math.inf, -math.inf])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0], 0.7864, places=3)
        self.assertAlmostEqual(r["x"][1], 0.6177, places=3)
        self.assertTrue(any(p.get("iter") for p in r["_progresso"]))

    def test_razao_com_soma_um(self):
        # Parecido com a carteira: max  m.w / sqrt(w' S w)  com  soma(w) = 1, w >= 0
        mu = [0.08, 0.12, 0.05]
        sig = [0.10, 0.25, 0.05]

        def F(w):
            ret = sum(a * b for a, b in zip(mu, w))
            risco = math.sqrt(sum((s * v) ** 2 for s, v in zip(sig, w)))
            return [ret / risco * 1000.0, sum(w)]
        mod = modelo(3, 2, [1 / 3.0] * 3, 0, "max", [("=", ("y", 1), ("c", 1))])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        # Solucao analitica (covariancia diagonal): w ~ mu / sig^2, normalizado
        alvo = [a / s ** 2 for a, s in zip(mu, sig)]
        alvo = [v / sum(alvo) for v in alvo]
        for a, b in zip(r["x"], alvo):
            self.assertAlmostEqual(a, b, places=4)

    def test_quase_zero_vira_zero(self):
        # O otimo tem b = 0 no limite: o resultado deve vir exatamente 0
        F = lambda x: [(x[0] - 2) ** 2 + (x[1] + 1) ** 2]
        mod = modelo(2, 1, [1, 1], 0, "min", [])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0], 2.0, places=5)
        self.assertEqual(r["x"][1], 0.0)

    def test_valor_desejado(self):
        # a^3 = 8  ->  a = 2
        F = lambda x: [x[0] ** 3]
        mod = modelo(1, 1, [1], 0, "valor", [], alvo=8.0)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0], 2.0, places=5)

    def test_linear_que_nao_e(self):
        # Marcado como linear, mas nao e: no modo automatico cai no SLSQP com aviso
        F = lambda x: [x[0] * x[1], x[0] + x[1]]
        mod = modelo(2, 2, [1, 1], 0, "max", [("<=", ("y", 1), ("c", 4))], linear=True)
        r = resolver(mod, F)
        self.assertIn("aviso", r)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0], 2.0, places=4)
        self.assertAlmostEqual(r["x"][1], 2.0, places=4)
        r = resolver(mod, F, {"metodo": "lp"})
        self.assertEqual(r["status"], "nao_linear", r)

    def test_inteiras_no_nao_linear(self):
        # Branch and bound sobre o GRG: min (a-2,6)^2 + (b-1,4)^2 com a + b <= 3,5, inteiras -> (2, 1)
        F = lambda x: [(x[0] - 2.6) ** 2 + (x[1] - 1.4) ** 2, x[0] + x[1]]
        mod = modelo(2, 2, [0, 0], 0, "min", [("<=", ("y", 1), ("c", 3.5))], inteiras=[0, 1])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertEqual(r["x"], [2.0, 1.0])
        self.assertIn("branch and bound", r["metodo"])

    def test_inteiras_nao_convexo_no_grg(self):
        # max a*b com a + 2b <= 10, inteiras: otimo 12 (6*2 ou 4*3)
        F = lambda x: [x[0] * x[1], x[0] + 2 * x[1]]
        mod = modelo(2, 2, [1, 1], 0, "max", [("<=", ("y", 1), ("c", 10))], inteiras=[0, 1])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertEqual(r["x"][0] * r["x"][1], 12.0, r)

    def test_inteiras_em_modelo_linear_marcado_grg(self):
        # Mochila marcada como GRG: o modelo e linear, entao vai para o LP inteiro
        F = lambda x: [5 * x[0] + 4 * x[1] + 3 * x[2], 2 * x[0] + 3 * x[1] + x[2]]
        mod = modelo(3, 2, [0, 0, 0], 0, "max", [("<=", ("y", 1), ("c", 5))], ub=[1, 1, 1],
                     inteiras=[0, 1, 2])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertTrue(r["metodo"].startswith("LP"), r)
        self.assertEqual(r["x"], [1.0, 1.0, 0.0])

    def test_restricao_que_nao_depende_das_variaveis(self):
        # "B3 = 40000" com B3 fixo deixava o SLSQP singular (como num exemplo do Excel)
        F = lambda x: [40000.0 / (x[0] * x[1]), 40000.0]
        mod = modelo(2, 2, [45, 70], 0, "valor", [("=", ("y", 1), ("c", 40000))], ub=[50, math.inf],
                     alvo=12.0)
        r = resolver(mod, F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertIn("aviso", r)
        self.assertAlmostEqual(40000.0 / (r["x"][0] * r["x"][1]), 12.0, places=5)

    def test_erro_na_celula(self):
        F = lambda x: [float("nan")]
        mod = modelo(1, 1, [1], 0, "min", [])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "erro")
        self.assertIn("y0", r["mensagem"])


class TestesParar(unittest.TestCase):
    def test_parar_entre_iteracoes(self):
        # Rosenbrock a partir de longe leva dezenas de iteracoes; para depois de 40 avaliacoes
        mod = modelo(2, 1, [-1.5, 2.0], 0, "min", [], lb=[-5, -5], ub=[5, 5])
        pf = PlanilhaFalsa(ROSENBROCK)
        r = resolver(mod, None, avaliador=pf, deve_parar=lambda: pf.n_aval > 40)
        self.assertEqual(r["status"], "interrompido", r)
        self.assertIsNotNone(r["x"])
        self.assertIn("interrompido", r["mensagem"])
        self.assertLess(r["iteracoes"], 30)

    def test_parar_no_meio_do_gradiente(self):
        mod = modelo(2, 1, [-1.5, 2.0], 0, "min", [], lb=[-5, -5], ub=[5, 5])
        pf = PlanilhaQueInterrompe(ROSENBROCK, no_gradiente=4)
        r = resolver(mod, None, avaliador=pf)
        self.assertEqual(r["status"], "interrompido", r)
        self.assertIsNotNone(r["x"])
        self.assertEqual(pf.n_grad, 4)  # nenhum gradiente depois do Parar

    def test_parar_no_linear(self):
        F = lambda x: [2 * x[0] + 3 * x[1], x[0] + x[1]]
        mod = modelo(2, 2, [0, 0], 0, "min", [(">=", ("y", 1), ("c", 4))], linear=True)
        r = resolver(mod, F, deve_parar=lambda: True)
        self.assertEqual(r["status"], "interrompido", r)
        self.assertIsNone(r["x"])

    def test_tempo_maximo(self):
        lento = lambda x: (time.sleep(0.002), ROSENBROCK(x))[1]
        mod = modelo(2, 1, [-1.5, 2.0], 0, "min", [], lb=[-5, -5], ub=[5, 5])
        r = resolver(mod, lento, {"tempo_max": 0.05})
        self.assertEqual(r["status"], "limite_tempo", r)
        self.assertIn("tempo", r["mensagem"])

    def test_pausa_nao_conta_no_tempo_maximo(self):
        # O usuario fica 1,5 s na pausa (o avaliador "trava" ali e o servir manda
        # "pausado"): com tempo maximo de 1 s, o GRG ainda assim vai ate o fim.
        mod = modelo(2, 1, [-1.5, 2.0], 0, "min", [], lb=[-5, -5], ub=[5, 5])
        estado = {"pausa": 0.0}

        class Pausa(PlanilhaFalsa):
            def grad(self, x, h):
                if self.n_aval > 20 and not estado.get("feita"):
                    estado["feita"] = True
                    time.sleep(1.5)
                    estado["pausa"] = 1.5
                return PlanilhaFalsa.grad(self, x, h)

        def pausado():
            p, estado["pausa"] = estado["pausa"], 0.0
            return p
        r = resolver(mod, None, {"tempo_max": 1.0}, avaliador=Pausa(ROSENBROCK), pausado=pausado)
        self.assertEqual(r["status"], "otimo", r)
        self.assertLess(r["t_externo"], 1.0)
        self.assertAlmostEqual(r["t_pausa"], 1.5)
        # sem descontar a pausa, o mesmo solve para no tempo maximo
        estado.clear()
        estado["pausa"] = 0.0
        r = resolver(mod, None, {"tempo_max": 1.0}, avaliador=Pausa(ROSENBROCK))
        self.assertEqual(r["status"], "limite_tempo", r)

    def test_externo_mudo_e_encerrado(self):
        # Um "externo" que nunca responde depois do pedido: o Parar o encerra.
        pasta = tempfile.mkdtemp()
        prog = os.path.join(pasta, "mudo.py")
        with open(prog, "w") as fh:
            fh.write("import sys, json, time\n"
                     "sys.stdout.write(json.dumps({'cmd': 'ola', 'ok': True}) + '\\n'); sys.stdout.flush()\n"
                     "sys.stdin.readline()\n"
                     "time.sleep(60)\n")
        canal = Canal([sys.executable], programa=prog)
        try:
            self.assertTrue(canal.receber(timeout=30)["ok"])
            canal.enviar({"cmd": "resolver"})
            t = time.perf_counter()
            with self.assertRaises(Interrompido):
                servir(canal, PlanilhaFalsa(ROSENBROCK), pulso=lambda: None,
                       deve_parar=lambda: True, espera_parada=0.5)
            self.assertLess(time.perf_counter() - t, 5)
        finally:
            canal.matar()


def quadrado_magico(x):
    q = [x[0:3], x[3:6], x[6:9]]
    return ([sum(l) for l in q] + [q[0][j] + q[1][j] + q[2][j] for j in range(3)]
            + [q[0][0] + q[1][1] + q[2][2], q[0][2] + q[1][1] + q[2][0]])


class TestesTodosDiferentes(unittest.TestCase):
    """Restricao "todos diferentes" (dif) do Excel: as N celulas ficam com
    1..N. O leitor do modelo da limites 1..N, inteiras e o grupo."""

    def mod_dif(self, n, m, x0, obj, sentido, linhas, linear=False):
        mod = modelo(n, m, x0, obj, sentido, linhas, lb=[1] * n, ub=[n] * n, inteiras=range(n), linear=linear)
        mod["diferentes"] = [list(range(n))]
        return mod

    def test_quadrado_magico_linear(self):
        mod = self.mod_dif(9, 8, [1] * 9, None, "nenhum", [("=", ("y", k), ("c", 15)) for k in range(8)])
        r = resolver(mod, quadrado_magico)
        self.assertEqual(r["status"], "otimo", r)
        self.assertEqual(sorted(r["x"]), [float(v) for v in range(1, 10)])
        self.assertEqual(quadrado_magico(r["x"]), [15.0] * 8)

    def test_nao_linear_no_grg(self):
        # min soma (x - alvo)^2 com x uma permutacao de 1..3 -> (3, 1, 2)
        alvo = [2.9, 1.2, 2.1]
        F = lambda x: [sum((a - b) ** 2 for a, b in zip(x, alvo))]
        r = resolver(self.mod_dif(3, 1, [1, 1, 1], 0, "min", []), F)
        self.assertEqual(r["status"], "otimo", r)
        self.assertEqual(r["x"], [3.0, 1.0, 2.0])

    def test_no_evolutivo(self):
        alvo = [3.8, 1.1, 2.2, 3.1]
        F = lambda x: [sum((a - b) ** 2 for a, b in zip(x, alvo))]
        r = resolver(self.mod_dif(4, 1, [1, 2, 3, 4], 0, "min", []), F,
                     {"metodo": "evolutivo", "semente": 7, "populacao": 20, "tempo_sem_melhora": 1.0})
        self.assertEqual(r["x"], [4.0, 1.0, 2.0, 3.0], r)


class TestesEvolutivo(unittest.TestCase):
    EV = {"metodo": "evolutivo", "semente": 7}

    def test_nao_suave(self):
        # Funcao com "degraus" (como SE/ARRED numa planilha): o gradiente nao serve
        F = lambda x: [abs(x[0] - 3.3) + abs(x[1] - 1.7) + 0.5 * (math.floor(x[0]) != 3)]
        mod = modelo(2, 1, [-8, 8], 0, "min", [], lb=[-10, -10], ub=[10, 10])
        r = resolver(mod, F, dict(self.EV, polir=False, populacao=40, tempo_sem_melhora=1.0))
        self.assertIn(r["status"], ("parou", "otimo"), r)
        self.assertAlmostEqual(r["x"][0], 3.3, delta=0.05)
        self.assertAlmostEqual(r["x"][1], 1.7, delta=0.05)
        self.assertTrue(r["metodo"].startswith("Evolutivo"))
        self.assertGreater(r["geracoes"], 5)

    def test_inteiras_nao_linear(self):
        # max a*b com a + 2b <= 10, a e b inteiros em [0, 10]: otimo 12 (6*2 ou 4*3)
        F = lambda x: [x[0] * x[1], x[0] + 2 * x[1]]
        mod = modelo(2, 2, [0, 0], 0, "max", [("<=", ("y", 1), ("c", 10))], lb=[0, 0], ub=[10, 10],
                     inteiras=[0, 1])
        r = resolver(mod, F, dict(self.EV, populacao=30, tempo_sem_melhora=1.0))
        self.assertEqual(r["x"][0] * r["x"][1], 12.0, r)
        self.assertTrue(all(v == round(v) for v in r["x"]))
        self.assertLessEqual(r["x"][0] + 2 * r["x"][1], 10.0)

    def test_igualdade_com_polimento(self):
        # A razao com soma 1 (como a carteira): o evolutivo chega perto e o GRG fecha
        mu, sig = [0.08, 0.12, 0.05], [0.10, 0.25, 0.05]

        def F(w):
            ret = sum(a * b for a, b in zip(mu, w))
            risco = math.sqrt(sum((s * v) ** 2 for s, v in zip(sig, w))) or 1e-12
            return [ret / risco * 1000.0, sum(w)]
        mod = modelo(3, 2, [1 / 3.0] * 3, 0, "max", [("=", ("y", 1), ("c", 1))], ub=[1, 1, 1])
        r = resolver(mod, F, dict(self.EV, populacao=30, tempo_sem_melhora=1.0))
        self.assertEqual(r["status"], "otimo", r)
        self.assertIn("SLSQP", r["metodo"])
        alvo = [a / s ** 2 for a, s in zip(mu, sig)]
        alvo = [v / sum(alvo) for v in alvo]
        for a, b in zip(r["x"], alvo):
            self.assertAlmostEqual(a, b, places=4)

    def test_custo_fixo_liga_desliga(self):
        # Custo fixo com SE(q > 0; fixo; 0): o otimo usa so o fornecedor 3
        # (300 + 1,5 * 120 = 480). Precisa do zero exato (a mutacao encosta
        # no limite) e de o conserto de "soma >= 120" nao religar os outros.
        fixo, var = [400.0, 150.0, 300.0], [1.0, 3.0, 1.5]
        F = lambda x: [sum((f if q > 0 else 0.0) + v * q for f, v, q in zip(fixo, var, x)), sum(x)]
        mod = modelo(3, 2, [40, 40, 40], 0, "min", [(">=", ("y", 1), ("c", 120))], lb=[0] * 3, ub=[200] * 3)
        r = resolver(mod, F, dict(self.EV, tempo_sem_melhora=3.0, liga_desliga=True))
        self.assertAlmostEqual(F(r["x"])[0], 480.0, delta=1e-3, msg=r)
        self.assertEqual(r["x"][:2], [0.0, 0.0], r)

    def test_frete_por_faixas(self):
        # Frete por faixas (como PROCV): tudo na fabrica 2 (2 * 100 + 260 = 460)
        def frete(q):
            if q <= 0:
                return 0.0
            for lim, c in ((10, 50.0), (30, 120.0), (60, 200.0)):
                if q <= lim:
                    return c
            return 260.0
        cu = [3.0, 2.0, 2.5, 4.0]
        F = lambda x: [sum(c * q + frete(q) for c, q in zip(cu, x)), sum(x)]
        mod = modelo(4, 2, [25] * 4, 0, "min", [("=", ("y", 1), ("c", 100))], lb=[0] * 4, ub=[100] * 4)
        r = resolver(mod, F, dict(self.EV, tempo_sem_melhora=3.0, liga_desliga=True))
        self.assertAlmostEqual(F(r["x"])[0], 460.0, delta=1e-3, msg=r)

    def test_precisa_de_limites(self):
        F = lambda x: [x[0] ** 2]
        mod = modelo(1, 1, [1], 0, "min", [])  # ub infinito
        r = resolver(mod, F, self.EV)
        self.assertEqual(r["status"], "erro")
        self.assertIn("limite", r["mensagem"])

    def test_parar_no_evolutivo(self):
        mod = modelo(2, 1, [-1.5, 2.0], 0, "min", [], lb=[-5, -5], ub=[5, 5])
        pf = PlanilhaFalsa(ROSENBROCK)
        r = resolver(mod, None, dict(self.EV, populacao=20), avaliador=pf, deve_parar=lambda: pf.n_aval > 200)
        self.assertEqual(r["status"], "interrompido", r)
        self.assertIsNotNone(r["x"])
        self.assertLess(pf.n_aval, 260)

    def test_tempo_maximo_desconta_pausa(self):
        # Respostas com "pausado" (o usuario ficou parado na pausa) nao contam no tempo maximo
        mod = modelo(2, 1, [-1.5, 2.0], 0, "min", [], lb=[-5, -5], ub=[5, 5])

        class Lenta(PlanilhaFalsa):
            def aval(self, x):
                time.sleep(0.001)
                return PlanilhaFalsa.aval(self, x)
        r = resolver(mod, None, dict(self.EV, populacao=10, tempo_max=0.5, polir=False,
                                     tempo_sem_melhora=0), avaliador=Lenta(ROSENBROCK))
        self.assertIn("tempo", r["tentativas"])


class TestesMultistart(unittest.TestCase):
    MS = {"metodo": "slsqp", "multistart": True, "partidas": 6, "semente": 1}

    def test_dois_vales(self):
        # min de -(e^-(x-2)^2 + 2 e^-(x+2)^2): de x = 3 o GRG cai no vale de x = 2 (-1);
        # o melhor e x = -2 (-2)
        F = lambda x: [-(math.exp(-(x[0] - 2) ** 2) + 2 * math.exp(-(x[0] + 2) ** 2))]
        mod = modelo(1, 1, [3.0], 0, "min", [], lb=[-5], ub=[5])
        r0 = resolver(mod, F, {"metodo": "slsqp"})
        self.assertAlmostEqual(F(r0["x"])[0], -1.0, places=3)
        r = resolver(mod, F, self.MS)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0], -2.0, places=3)
        self.assertGreaterEqual(r["partidas"], 2)
        self.assertIn("multistart", r["tentativas"])
        self.assertTrue(r["metodo"].startswith("Multistart"))

    def test_limites_da_soma(self):
        # max x0^2 + 2 x1^2 + 0,5 x2^2 com soma = 1 e x >= 0 (sem limite superior):
        # de (0,8; 0,1; 0,1) o GRG vai ao vertice x0 (1); o melhor e o vertice x1 (2).
        # Os limites x <= 1 saem da restricao "soma = 1".
        F = lambda x: [x[0] ** 2 + 2 * x[1] ** 2 + 0.5 * x[2] ** 2, x[0] + x[1] + x[2]]
        mod = modelo(3, 2, [0.8, 0.1, 0.1], 0, "max", [("=", ("y", 1), ("c", 1))])
        r0 = resolver(mod, F, {"metodo": "slsqp"})
        self.assertAlmostEqual(F(r0["x"])[0], 1.0, places=4)
        r = resolver(mod, F, self.MS)
        self.assertNotIn("aviso", r)
        self.assertAlmostEqual(F(r["x"])[0], 2.0, places=4)
        self.assertAlmostEqual(sum(r["x"]), 1.0, places=6)

    def test_sem_limites_avisa(self):
        F = lambda x: [(x[0] - 1) ** 2]
        mod = modelo(1, 1, [3.0], 0, "min", [])  # x >= 0, sem limite superior
        r = resolver(mod, F, self.MS)
        self.assertEqual(r["status"], "otimo", r)
        self.assertAlmostEqual(r["x"][0], 1.0, places=4)
        self.assertIn("Multistart não rodou", r.get("aviso", ""))

    def test_desligado_e_o_grg_de_sempre(self):
        F = lambda x: [-(math.exp(-(x[0] - 2) ** 2) + 2 * math.exp(-(x[0] + 2) ** 2))]
        mod = modelo(1, 1, [3.0], 0, "min", [], lb=[-5], ub=[5])
        r = resolver(mod, F, dict(self.MS, multistart=False))
        self.assertNotIn("partidas", r)
        self.assertAlmostEqual(r["x"][0], 2.0, places=3)


def folhas_dados(x0, formulas):
    """Folha "Dados" com as variaveis em B1:B2 e as formulas (formato do Excel) em B3, B4..."""
    F = [["", ""], ["", ""]] + [["", f] for f in formulas]
    V = [["", x0[0]], ["", x0[1]]] + [["", 0.0] for _ in formulas]
    return {"Dados": {"end": "A1:B%d" % len(F), "formulas": F, "valores": V}}


class TestesTraducao(unittest.TestCase):
    """Com as formulas ("planilha"), o externo resolve pela traducao, depois de
    conferir com a planilha; se nao bater ou nao der, resolve pela planilha."""
    X0 = [0.5, 0.5]

    def _resolver(self, F, formulas, saidas="Dados!B3:B3"):
        y0 = F(self.X0)
        d = {"folhas": folhas_dados(self.X0, formulas), "definidos": [], "folha": "Dados",
             "variaveis": ["Dados!B1:B2"], "saidas": [saidas], "y0": y0}
        d["folhas"]["Dados"]["valores"][2][1] = y0[0]
        mod = modelo(2, 1, self.X0, 0, "min", [], lb=[-5, -5], ub=[5, 5])
        plan = PlanilhaFalsa(F)
        r = resolver(mod, F, avaliador=plan, planilha=d)
        return r, plan

    def test_resolve_pela_traducao(self):
        F = lambda x: [(x[0] - 1) ** 2 + 3 * (x[1] - 2) ** 2]
        r, plan = self._resolver(F, ["=(B1-1)^2+3*(B2-2)^2"])
        self.assertEqual(r["status"], "otimo", r)
        self.assertEqual(r["traducao"]["modo"], "traduzido", r["traducao"])
        self.assertAlmostEqual(r["x"][0], 1.0, places=5)
        self.assertAlmostEqual(r["x"][1], 2.0, places=5)
        self.assertEqual(plan.n_aval, 1)              # so o ponto de teste foi a planilha
        self.assertGreater(r["avaliacoes"], 5)         # o resto, pela traducao
        self.assertAlmostEqual(r["y"][0], F(r["x"])[0], places=12)

    def test_traducao_que_nao_bate_usa_a_planilha(self):
        # a formula "lida" difere da planilha fora do ponto inicial: fica a planilha
        F = lambda x: [(x[0] - 1) ** 2 + 3 * (x[1] - 2) ** 2 + (x[0] - 0.5) ** 2]
        r, plan = self._resolver(F, ["=(B1-1)^2+3*(B2-2)^2"])
        self.assertEqual(r["traducao"]["modo"], "planilha", r["traducao"])
        self.assertIn("ponto de teste", r["traducao"]["motivo"])
        self.assertAlmostEqual(r["x"][0], 0.75, places=4)   # o otimo da planilha, nao o da formula
        self.assertGreater(plan.n_aval, 5)

    def test_formula_nao_lida_usa_a_planilha(self):
        F = lambda x: [(x[0] - 1) ** 2 + 3 * (x[1] - 2) ** 2]
        r, plan = self._resolver(F, ["=B4*1", "=FORMULA_NAO_LIDA_PELO_SOLVER()"])
        self.assertEqual(r["traducao"]["modo"], "planilha", r["traducao"])
        self.assertIn("nao foi lida", r["traducao"]["motivo"])
        self.assertAlmostEqual(r["x"][0], 1.0, places=5)


class TestesConferencia(unittest.TestCase):
    def _m(self, **k):
        base = dict(linhas=[], sentido="min", obj_indice=0, valor_alvo=0.0, n=2, lb=[0.0, 0.0],
                    ub=[1.0, 1.0], nomes_x=["A1", "B1"], nomes_y=["C1", "D1"], inteiras=set())
        base.update(k)
        return types.SimpleNamespace(**base)

    def test_viavel_e_inviavel(self):
        m = self._m(linhas=[{"rel": "<=", "a": ["y", 1], "b": ["c", 10.0], "origem": "restricao 1"}])
        self.assertTrue(conferir(m, [0.5, 0.5], [0.0, 10.0])[2])
        v, onde, ok = conferir(m, [0.5, 0.5], [0.0, 11.0])
        self.assertFalse(ok)
        self.assertAlmostEqual(v, 0.1)
        self.assertIn("restricao 1", onde)

    def test_limites_e_inteiros(self):
        m = self._m(inteiras={1})
        self.assertFalse(conferir(m, [1.5, 0.0], [0.0, 0.0])[2])
        self.assertFalse(conferir(m, [0.5, 0.5], [0.0, 0.0])[2])
        self.assertTrue(conferir(m, [0.5, 1.0], [0.0, 0.0])[2])

    def test_celula_com_erro(self):
        m = self._m(linhas=[{"rel": "=", "a": ["y", 1], "b": ["c", 1.0], "origem": "restricao 2"}])
        self.assertFalse(conferir(m, [0.0, 0.0], [0.0, float("nan")])[2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
