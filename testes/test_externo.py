# -*- coding: utf-8 -*-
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


class PlanilhaFalsa(object):
    """Faz o papel do Avaliador: y = F(x), gradiente por diferenca finita."""

    def __init__(self, F):
        self.F = F
        self.n_aval = 0

    def aval(self, x):
        self.n_aval += 1
        return list(self.F([float(v) for v in x]))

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


def resolver(mod, F, opcoes=None, avaliador=None, deve_parar=None):
    canal = Canal([sys.executable])
    try:
        ola = canal.receber(timeout=120)
        assert ola.get("ok"), ola
        canal.enviar({"cmd": "resolver", "modelo": mod, "opcoes": opcoes or {}})
        progresso = []
        fim = servir(canal, avaliador or PlanilhaFalsa(F),
                     progresso=lambda msg: progresso.append(msg) and False,
                     timeout=300, pulso=(lambda: None) if deve_parar else None, deve_parar=deve_parar)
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
        F = lambda x: [x[0] ** 2]
        mod = modelo(1, 1, [1], 0, "min", [], inteiras=[0])
        r = resolver(mod, F)
        self.assertEqual(r["status"], "erro")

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
        self.assertEqual(r["status"], "interrompido", r)
        self.assertIn("tempo", r["mensagem"])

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
