# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Solver NLP para LibreOffice - programa externo (roda no Python do usuario,
o que tem NumPy e SciPy).

A extensao abre este programa e conversa com ele por stdin/stdout, uma
mensagem JSON por linha:

  programa -> LO   {"cmd":"ola","ok":true,"scipy":...}          (ao iniciar)
  LO -> programa   {"cmd":"resolver","modelo":{...},"opcoes":{...},"planilha":{...}}
  programa -> LO   {"cmd":"aval","x":[...]}                     -> {"ok":true,"y":[...]}
  programa -> LO   {"cmd":"grad","x":[...],"h":[...]}           -> {"ok":true,"y":[...],"dy":[[...],...]}
  programa -> LO   {"cmd":"progresso","iter":k,"f":...,"x":[...]} -> {"ok":true,"parar":false}
  programa -> LO   {"cmd":"fim","status":...,"x":[...],...}      -> {"ok":true}
  LO -> programa   {"cmd":"sair"}

A planilha e vista como uma funcao y = F(x): x sao as celulas variaveis e y
as celulas que o modelo precisa ler (objetivo e restricoes). "dy" traz, para
cada variavel j, (F(x + h_j e_j) - F(x)) / h_j, calculado do lado do
LibreOffice mudando uma celula por vez.

Depois de uma pausa (o Parar da janela vira pausa, com Continuar), a
resposta seguinte traz "pausado": segundos parados; o tempo maximo do solve
desconta isso.

"planilha" (opcional) traz as formulas e os valores das folhas no formato do
Excel, as celulas variaveis e as de saida e os valores das saidas no ponto
inicial (y0). O programa traduz as formulas para NumPy (tradutor.py), confere
a traducao no ponto inicial e num ponto de teste (este pedido a planilha) e,
se bater, resolve avaliando pela traducao: so o progresso passa pelo
LibreOffice. Se algo nao puder ser traduzido, avalia pela planilha, como
antes. O "fim" traz "traducao" (o que aconteceu) e "y" (as saidas na solucao,
pela traducao, para a extensao comparar com a planilha).

Logs vao para stderr (a extensao grava num arquivo).
"""

import copy
import json
import math
import sys
import time
import traceback

VERSAO = "0.8.1"
TOL_TRADUCAO = 1e-8          # diferenca relativa aceita entre a traducao e a planilha
INTERVALO_PROGRESSO = 0.2    # com a traducao, o progresso vai ao LibreOffice no maximo a cada 0,2 s


def log(*partes):
    sys.stderr.write(" ".join(str(p) for p in partes) + "\n")
    sys.stderr.flush()


class ErroPlanilha(Exception):
    pass


class Parada(Exception):
    pass


class Planilha(object):
    """Pedidos de avaliacao a planilha, com memoria do ultimo ponto."""

    def __init__(self, enviar, receber, np):
        self.enviar = enviar
        self.receber = receber
        self.np = np
        self.n_aval = 0
        self.n_pedidos = 0
        self.t_ini = time.perf_counter()
        self.t_pausa = 0.0
        self._aval = (None, None)
        self._grad = (None, None, None)

    def _pedido(self, obj):
        self.enviar(obj)
        r = self.receber()
        self.n_pedidos += 1
        if r.get("pausado"):
            self.t_pausa += float(r["pausado"])
        if not r.get("ok"):
            if r.get("parar"):
                raise Parada()
            raise ErroPlanilha(r.get("erro", "erro na planilha"))
        return r

    def aval(self, x):
        np = self.np
        chave = x.tobytes()
        if self._aval[0] == chave:
            return self._aval[1]
        r = self._pedido({"cmd": "aval", "x": x.tolist()})
        y = np.array(r["y"], dtype=float)
        self.n_aval += 1
        self._aval = (chave, y)
        return y

    def avals(self, X):
        """Varios pontos num pedido so (as linhas de X); devolve a lista dos y."""
        np = self.np
        r = self._pedido({"cmd": "avals", "xs": X.tolist()})
        ys = [np.array(y, dtype=float) for y in r["ys"]]
        self.n_aval += len(ys)
        if ys:
            self._aval = (np.ascontiguousarray(X[-1]).tobytes(), ys[-1])
        return ys

    def grad(self, x, h):
        np = self.np
        chave = x.tobytes() + h.tobytes()
        if self._grad[0] == chave:
            return self._grad[1], self._grad[2]
        r = self._pedido({"cmd": "grad", "x": x.tolist(), "h": h.tolist()})
        y = np.array(r["y"], dtype=float)
        dy = np.array(r["dy"], dtype=float)
        J = dy.reshape(len(h), len(y)).T if len(y) else np.zeros((0, len(h)))
        self.n_aval += 1 + int(np.count_nonzero(h))
        self._grad = (chave, y, J)
        self._aval = (x.tobytes(), y)
        return y, J

    def tempo(self):
        """Segundos desde o inicio do solve, sem contar as pausas."""
        return time.perf_counter() - self.t_ini - self.t_pausa

    def progresso(self, **info):
        r = self._pedido(dict(cmd="progresso", **info))
        if r.get("parar"):
            raise Parada()


class Problema(object):
    """Objetivo e restricoes escritos em termos de z = [x, y, 1]."""

    def __init__(self, mod, np):
        self.np = np
        n, m = int(mod["n"]), int(mod["m"])
        self.n, self.m = n, m
        self.lb = np.array(mod["lb"], dtype=float)
        self.ub = np.array(mod["ub"], dtype=float)
        self.x0 = np.clip(np.array(mod["x0"], dtype=float), self.lb, self.ub)
        self.obj = mod.get("obj")
        self.sentido = mod.get("sentido", "min")
        self.inteiras = list(mod.get("inteiras") or [])
        # "todos diferentes": cada grupo fica com os inteiros de 1 a N (como no Excel)
        self.diferentes = [[int(j) for j in g] for g in (mod.get("diferentes") or []) if len(g)]
        self.linear = bool(mod.get("linear"))
        self.motor = mod.get("motor")
        self.nomes_x = mod.get("nomes_x") or ["x%d" % j for j in range(n)]
        self.nomes_y = mod.get("nomes_y") or ["y%d" % k for k in range(m)]
        linhas = list(mod.get("linhas") or [])
        origem = list(mod.get("origem_linhas") or [""] * len(linhas))
        if self.sentido == "valor" and self.obj is not None:
            linhas.append({"rel": "=", "a": ["y", self.obj], "b": ["c", float(mod.get("alvo") or 0.0)]})
            origem.append("objetivo = valor")
        self.sinal = {"max": -1.0, "min": 1.0}.get(self.sentido, 0.0)

        ri, re_, oi, oe = [], [], [], []
        for linha, org in zip(linhas, origem):
            row = np.zeros(n + m + 1)
            rel = linha["rel"]
            coef_a = -1.0 if rel == "<=" else 1.0
            for fonte, coef in ((linha["a"], coef_a), (linha["b"], -coef_a)):
                tipo, v = fonte
                if tipo == "x":
                    row[int(v)] += coef
                elif tipo == "y":
                    row[n + int(v)] += coef
                else:
                    row[n + m] += coef * float(v)
            if rel == "=":
                re_.append(row)
                oe.append(org)
            else:
                ri.append(row)
                oi.append(org)
        self.Ri = np.array(ri).reshape(-1, n + m + 1)
        self.Re = np.array(re_).reshape(-1, n + m + 1)
        self.origem_i, self.origem_e = oi, oe
        # Quais y importam (para checar erros/NaN so onde precisa).
        usados = set()
        if self.obj is not None and self.sinal != 0.0:
            usados.add(int(self.obj))
        for M in (self.Ri, self.Re):
            for k in np.nonzero(np.any(M[:, n:n + m] != 0, axis=0))[0]:
                usados.add(int(k))
        self.y_usados = sorted(usados)

    def z(self, x, y):
        return self.np.concatenate([x, y, [1.0]])

    def residuos(self, x, y):
        z = self.z(x, y)
        return self.Ri @ z, self.Re @ z

    def jac_residuos(self, J):
        n, m = self.n, self.m
        return (self.Ri[:, :n] + self.Ri[:, n:n + m] @ J,
                self.Re[:, :n] + self.Re[:, n:n + m] @ J)

    def checar_y(self, y, x):
        np = self.np
        for k in self.y_usados:
            if not np.isfinite(y[k]):
                raise ErroPlanilha("a célula %s deu erro (ou não tem número) no ponto que estava sendo "
                                   "avaliado. Confira as fórmulas ou os limites das variáveis."
                                   % self.nomes_y[k])

    def violacao(self, x, y):
        np = self.np
        ri, re_ = self.residuos(x, y)
        v = 0.0
        if len(ri):
            v = max(v, float(np.max(np.maximum(-ri, 0.0))))
        if len(re_):
            v = max(v, float(np.max(np.abs(re_))))
        v = max(v, float(np.max(np.maximum(self.lb - x, 0.0), initial=0.0)),
                float(np.max(np.maximum(x - self.ub, 0.0), initial=0.0)))
        return v

    def objetivo(self, y):
        if self.obj is None or self.sinal == 0.0:
            return 0.0
        return float(y[self.obj])


def resolver(mod, op, plan, np, scipy_opt):
    P = Problema(mod, np)
    metodo = op.get("metodo", "auto")
    if metodo == "auto":
        if P.motor == 3:
            metodo = "evolutivo"
        else:
            metodo = "lp" if P.linear else "slsqp"
    log("resolver: n=%d m=%d linhas_ineq=%d linhas_eq=%d metodo=%s"
        % (P.n, P.m, len(P.Ri), len(P.Re), metodo))
    if metodo == "lp":
        res = resolver_lp(P, plan, op, np, scipy_opt)
        if res["status"] == "nao_linear" and op.get("metodo", "auto") == "auto":
            # O modelo dizia ser linear, mas nao e: segue com o metodo nao linear.
            aviso = ("O modelo salvo está marcado como linear, mas não é (a célula %s não se comporta "
                     "como uma função linear; erro relativo %.2g). Usei o método não linear."
                     % (res["celula"], res["erro_linearidade"]))
            log(aviso)
            res = resolver_grg(P, plan, op, np, scipy_opt)
            res["aviso"] = (aviso + " " + res["aviso"]) if res.get("aviso") else aviso
        return res
    if metodo == "slsqp":
        return resolver_grg(P, plan, op, np, scipy_opt)
    if metodo == "evolutivo":
        return resolver_evolutivo(P, plan, op, np, scipy_opt)
    return {"status": "erro", "mensagem": "método desconhecido: %r" % metodo}


# ---------------------------------------------------------------------------
# Linear: extrai os coeficientes da planilha e resolve com HiGHS
# ---------------------------------------------------------------------------

def resolver_lp(P, plan, op, np, scipy_opt):
    n = P.n
    x0 = P.x0
    h = np.ones(n)
    virar = (x0 + h > P.ub) & (x0 - h >= P.lb)
    h[virar] = -1.0
    plan.progresso(iter=0, texto="extraindo os coeficientes da planilha")
    y0, J = plan.grad(x0, h)
    P.checar_y(y0, x0)
    for k in P.y_usados:
        if not np.isfinite(J[k]).all():
            raise ErroPlanilha("a célula %s deu erro (ou ficou sem número) quando as variáveis mudaram "
                               "de valor. Confira as fórmulas (uma função que esta planilha não "
                               "conhece dá erro) ou os limites das variáveis." % P.nomes_y[k])
    c0 = y0 - J @ x0

    # Confere a linearidade num ponto sorteado dentro dos limites.
    rng = np.random.default_rng(12345)
    lo = np.where(np.isfinite(P.lb), P.lb, x0 - 1.0 - np.abs(x0))
    hi = np.where(np.isfinite(P.ub), P.ub, x0 + 1.0 + np.abs(x0))
    xr = lo + rng.random(n) * (hi - lo)
    yr = plan.aval(xr)
    erro_lin = 0.0
    pior = None
    for k in P.y_usados:
        if not np.isfinite(yr[k]):
            continue
        e = abs(yr[k] - (c0[k] + J[k] @ xr)) / max(1.0, abs(yr[k]))
        if e > erro_lin:
            erro_lin, pior = e, k
    tol_lin = float(op.get("tol_linear", 1e-6))
    if erro_lin > tol_lin:
        return {"status": "nao_linear", "x": None, "metodo": "LP",
                "mensagem": "O modelo não é linear: a célula %s não se comporta como uma função linear "
                            "(erro relativo %.2g). Use o método não linear." % (P.nomes_y[pior], erro_lin),
                "erro_linearidade": erro_lin, "celula": P.nomes_y[pior]}

    nm = P.n + P.m
    Ai = P.Ri[:, :n] + P.Ri[:, n:nm] @ J
    bi = P.Ri[:, n:nm] @ c0 + P.Ri[:, nm]
    Ae = P.Re[:, :n] + P.Re[:, n:nm] @ J
    be = P.Re[:, n:nm] @ c0 + P.Re[:, nm]
    c = P.sinal * J[P.obj] if (P.obj is not None and P.sinal != 0.0) else np.zeros(n)
    limites = [(None if not np.isfinite(a) else a, None if not np.isfinite(b) else b)
               for a, b in zip(P.lb, P.ub)]
    integ = None
    if P.inteiras:
        integ = np.zeros(n)
        integ[P.inteiras] = 1
    if P.diferentes:
        # "Todos diferentes" como atribuicao: z[i, k] = 1 se a variavel i do
        # grupo vale k (1..N); cada variavel um valor, cada valor uma variavel.
        extra = sum(len(g) ** 2 for g in P.diferentes)
        tot = n + extra
        larg = lambda M: np.hstack([M, np.zeros((len(M), extra))]) if len(M) else np.zeros((0, tot))
        Ai, Ae = larg(Ai), larg(Ae)
        novas_A, novas_b = [], []
        base = n
        for g in P.diferentes:
            N = len(g)
            for i, j in enumerate(g):
                linha = np.zeros(tot)  # x_j - soma_k k z[i, k] = 0
                linha[j] = 1.0
                linha[base + i * N: base + (i + 1) * N] = -np.arange(1, N + 1)
                novas_A.append(linha)
                novas_b.append(0.0)
                linha = np.zeros(tot)  # soma_k z[i, k] = 1
                linha[base + i * N: base + (i + 1) * N] = 1.0
                novas_A.append(linha)
                novas_b.append(-1.0)
            for k in range(N):
                linha = np.zeros(tot)  # soma_i z[i, k] = 1
                linha[base + k: base + N * N: N] = 1.0
                novas_A.append(linha)
                novas_b.append(-1.0)
            base += N * N
        Ae = np.vstack([Ae, np.array(novas_A)])
        be = np.concatenate([be, np.array(novas_b)])
        c = np.concatenate([c, np.zeros(extra)])
        limites = limites + [(0.0, 1.0)] * extra
        integ = np.concatenate([integ if integ is not None else np.zeros(n), np.ones(extra)])
    plan.progresso(iter=1, texto="resolvendo o problema linear (HiGHS)")
    opcoes_highs = {}
    tempo_max = float(op.get("tempo_max", 0) or 0)
    if tempo_max:
        # Com inteiras o HiGHS pode demorar; sem elas, isto quase nunca conta.
        opcoes_highs["time_limit"] = max(0.5, tempo_max - plan.tempo())
    res = scipy_opt.linprog(c, A_ub=-Ai if len(Ai) else None, b_ub=bi if len(Ai) else None,
                            A_eq=Ae if len(Ae) else None, b_eq=-be if len(Ae) else None,
                            bounds=limites, method="highs", integrality=integ,
                            options=opcoes_highs or None)
    status = {0: "otimo", 1: "limite_iteracoes", 2: "inviavel", 3: "ilimitado"}.get(res.status, "falhou")
    x = None
    if res.x is not None:
        x = np.clip(np.array(res.x, dtype=float)[:n], P.lb, P.ub)
        if P.inteiras:
            x[P.inteiras] = np.round(x[P.inteiras])
        x = x.tolist()
    return {"status": status, "x": x,
            "mensagem": res.message, "metodo": "LP (HiGHS)" + (" inteiro" if integ is not None else ""),
            "iteracoes": int(getattr(res, "nit", 0) or 0), "erro_linearidade": erro_lin}


# ---------------------------------------------------------------------------
# Nao linear: SLSQP com gradiente por diferenca finita calculado na planilha
# ---------------------------------------------------------------------------

def resolver_slsqp(P, plan, op, np, scipy_opt):
    if P.inteiras:
        return {"status": "erro", "x": None, "metodo": "SLSQP",
                "mensagem": "Variáveis inteiras ou binárias não funcionam no método GRG Não Linear. "
                            "Use o LP Simplex (se o modelo for linear) ou o Evolutivo."}
    passo = float(op.get("passo", 1e-6))
    max_iter = int(op.get("max_iter", 500))
    ftol = float(op.get("ftol", 1e-9))
    tol_viol = float(op.get("tol_restricoes", 1e-6))
    escala = op.get("escala_objetivo", "auto")
    tempo_max = float(op.get("tempo_max", 0) or 0)
    texto_extra = op.get("_texto", "")

    def passos(x):
        h = passo * np.maximum(1.0, np.abs(x))
        virar = (x + h > P.ub) & (x - h >= P.lb)
        h[virar] = -h[virar]
        return h

    def yJ(x):
        y, J = plan.grad(x, passos(x))
        P.checar_y(y, x)
        return y, J

    def y_de(x):
        y = plan.aval(x)
        P.checar_y(y, x)
        return y

    def rodar(x_ini, transf, rotulo):
        if transf == "asinh":
            T = np.arcsinh
            dT = lambda v: 1.0 / math.sqrt(1.0 + v * v)
        else:
            T = lambda v: v
            dT = lambda v: 1.0
        s = P.sinal
        # Partida suave (opcao "partida_suave", desligada por padrao; a busca
        # local do evolutivo sempre usa): o SLSQP comeca supondo curvatura 1
        # na escala do objetivo e, com um objetivo de milhares, o primeiro
        # passo sai enorme e joga fora o ponto de partida. Aqui objetivo E
        # restricoes sao multiplicados por k (o primeiro passo anda no maximo
        # 30% da largura dos limites em cada variavel) e a tolerancia ftol
        # tambem, para os testes de |f - f0| e das restricoes ficarem os do
        # problema original. (Escalar so o objetivo afrouxava esses testes
        # 1/k vezes: o GRG parava antes do otimo.) Mesmo assim o teste de
        # otimo do SLSQP usa a curvatura suposta, e com ela "dura" o GRG pode
        # se dar por satisfeito cedo; por isso o polimento final do evolutivo
        # nao usa a partida suave.
        k = 1.0
        delta = op.get("_passo_inicial")
        if delta is None:
            delta = 0.3 if op.get("partida_suave", False) else 0.0
        delta = float(delta or 0)
        if s and delta > 0:
            y, J = yJ(x_ini)
            g = dT(float(y[P.obj])) * J[P.obj]
            larg = P.ub - P.lb
            w = np.where(np.isfinite(larg), larg, np.maximum(1.0, np.abs(x_ini)))
            usar = (w > 0) & np.isfinite(g)
            razao = float(np.max(np.abs(g[usar]) / w[usar], initial=0.0))
            if razao > delta:
                k = max(1e-3, delta / razao)
                log("%s: partida suave, objetivo e restrições vezes %.3g" % (rotulo, k))
                s = s * k

        def f(x):
            return s * float(T(P.objetivo(y_de(x)))) if s else 0.0

        def df(x):
            if not s:
                return np.zeros(P.n)
            y, J = yJ(x)
            return s * dT(float(y[P.obj])) * J[P.obj]

        cons = []
        fi, fe = filtro["i"], filtro["e"]
        if len(P.Ri) and fi.any():
            cons.append({"type": "ineq", "fun": lambda x: k * P.residuos(x, y_de(x))[0][fi],
                         "jac": lambda x: k * P.jac_residuos(yJ(x)[1])[0][fi]})
        if len(P.Re) and fe.any():
            cons.append({"type": "eq", "fun": lambda x: k * P.residuos(x, y_de(x))[1][fe],
                         "jac": lambda x: k * P.jac_residuos(yJ(x)[1])[1][fe]})
        estado = {"k": 0, "x": x_ini.copy(), "melhor": None}

        def anotar(x, y):
            # O SLSQP nao melhora a cada iteracao: se parar por limite, fica o
            # melhor ponto visitado (viaveis primeiro), nao o ultimo.
            v = P.violacao(x, y)
            c = (0, P.sinal * P.objetivo(y)) if v <= tol_viol else (1, v)
            if estado["melhor"] is None or c < estado["melhor"][0]:
                estado["melhor"] = (c, x.copy())

        anotar(x_ini, y_de(x_ini))

        def callback(xk):
            estado["k"] += 1
            estado["x"] = np.array(xk, dtype=float)
            fk = P.objetivo(y_de(estado["x"]))
            anotar(estado["x"], y_de(estado["x"]))
            plan.progresso(iter=estado["k"], f=fk, texto=texto_extra + rotulo, x=estado["x"].tolist())
            if tempo_max and plan.tempo() > tempo_max:
                estado["motivo"] = "tempo máximo atingido"
                raise Parada()

        interrompido = False
        try:
            res = scipy_opt.minimize(f, x_ini, jac=df, method="SLSQP",
                                     bounds=scipy_opt.Bounds(P.lb, P.ub), constraints=cons,
                                     callback=callback, options={"maxiter": max_iter, "ftol": ftol * k})
            x = np.clip(np.array(res.x, dtype=float), P.lb, P.ub)
            ok, msg, nit = bool(res.success), str(res.message), int(getattr(res, "nit", 0) or 0)
            if getattr(res, "status", None) == 9:
                estado["limite"] = "limite_iteracoes"
        except Parada:
            x, ok, nit = estado["x"], False, estado["k"]
            msg = estado.get("motivo", "interrompido pelo usuário")
            if "motivo" in estado:
                estado["limite"] = "limite_tempo"
            else:
                interrompido = True
        if estado.get("limite") and not interrompido:
            anotar(x, y_de(x))
            x = estado["melhor"][1]
        y = y_de(x)
        log("%s: ok=%s nit=%d f=%r msg=%s" % (rotulo, ok, nit, P.objetivo(y), msg))
        return {"x": x, "ok": ok, "mensagem": msg, "iteracoes": nit, "f": P.objetivo(y),
                "viol": P.violacao(x, y), "rotulo": rotulo, "interrompido": interrompido,
                "limite": estado.get("limite")}

    # Restricoes que ficam de fora do SLSQP (as que nao dependem das variaveis)
    filtro = {"i": np.ones(len(P.Ri), dtype=bool), "e": np.ones(len(P.Re), dtype=bool)}

    def constantes():
        """Restricoes com derivada zero no ponto inicial e num ponto sorteado
        nos limites: nao dependem das variaveis (ex.: "B3 = 40000" com B3
        fixo). Deixam a matriz do SLSQP singular."""
        rng = np.random.default_rng(12345)
        lo = np.where(np.isfinite(P.lb), P.lb, P.x0 - 1.0 - np.abs(P.x0))
        hi = np.where(np.isfinite(P.ub), P.ub, P.x0 + 1.0 + np.abs(P.x0))
        zi, ze = np.ones(len(P.Ri), dtype=bool), np.ones(len(P.Re), dtype=bool)
        for x in (P.x0, lo + rng.random(P.n) * (hi - lo)):
            try:
                Ji, Je = P.jac_residuos(yJ(x)[1])
            except ErroPlanilha:
                continue
            zi &= np.all(Ji == 0, axis=1)
            ze &= np.all(Je == 0, axis=1)
        return zi, ze

    x0 = P.x0
    f0 = P.objetivo(y_de(x0))
    if escala == "auto":
        tentativas = [("asinh", "SLSQP (objetivo em asinh)"), ("nenhuma", "SLSQP")]
    elif escala == "asinh":
        tentativas = [("asinh", "SLSQP (objetivo em asinh)")]
    else:
        tentativas = [("nenhuma", "SLSQP")]

    def tentar():
        out = []
        for transf, rotulo in tentativas:
            r = rodar(x0, transf, rotulo)
            out.append(r)
            if r["interrompido"] or r["limite"] == "limite_tempo":
                break
            moveu = not np.allclose(r["x"], x0, rtol=0, atol=1e-10)
            if r["ok"] and r["viol"] <= tol_viol and (moveu or P.sinal == 0.0):
                break
        return out

    resultados = tentar()
    aviso = None
    if not any(r["ok"] or r["interrompido"] for r in resultados) and \
            any("Singular matrix" in str(r["mensagem"]) for r in resultados):
        zi, ze = constantes()
        if zi.any() or ze.any():
            ri0, re0 = P.residuos(x0, y_de(x0))
            ruins = [P.origem_i[i] for i in np.nonzero(zi & (ri0 < -tol_viol))[0]] + \
                    [P.origem_e[i] for i in np.nonzero(ze & (np.abs(re0) > tol_viol))[0]]
            if ruins:
                return {"status": "inviavel", "x": P.x0.tolist(), "metodo": "SLSQP",
                        "mensagem": "Não depende das variáveis e não é cumprida (nenhum valor das "
                                    "variáveis resolve): %s." % "; ".join(ruins[:3])}
            filtro["i"], filtro["e"] = ~zi, ~ze
            deixadas = [P.origem_i[i] for i in np.nonzero(zi)[0]] + [P.origem_e[i] for i in np.nonzero(ze)[0]]
            aviso = ("Ficou de fora do GRG (não depende das variáveis e já está cumprida): %s."
                     % "; ".join(deixadas[:3]))
            log(aviso)
            resultados = tentar()

    def chave(r):  # viaveis primeiro (pelo melhor objetivo), depois a menor violacao
        if r["viol"] <= tol_viol:
            return (0, P.sinal * r["f"])
        return (1, r["viol"])

    melhor = limpar_limites(P, min(resultados, key=chave), y_de, tol_viol, np)
    status = "otimo" if melhor["ok"] else ("interrompido" if melhor["interrompido"] else (melhor["limite"] or "parou"))
    tentou = "; ".join("%s: %s (%d iter., objetivo %.10g)" % (r["rotulo"], "convergiu" if r["ok"] else r["mensagem"],
                                                             r["iteracoes"], r["f"]) for r in resultados)
    res = {"status": status, "x": melhor["x"].tolist(), "mensagem": melhor["mensagem"],
           "metodo": melhor["rotulo"], "iteracoes": sum(r["iteracoes"] for r in resultados),
           "objetivo_inicial": f0, "tentativas": tentou, "f": float(melhor["f"]), "viol": float(melhor["viol"])}
    if aviso:
        res["aviso"] = aviso
    return res


# ---------------------------------------------------------------------------
# Multistart: o GRG a partir de varios pontos
# ---------------------------------------------------------------------------

def resolver_grg(P, plan, op, np, scipy_opt):
    """GRG Nao Linear: com a opcao "multistart", de varios pontos; senao, do
    ponto atual (como sempre). Com inteiras, como o Excel: se o modelo for
    linear, o LP inteiro (HiGHS, exato e rapido); senao, branch and bound
    sobre o GRG."""
    if P.inteiras:
        res = resolver_lp(P, plan, op, np, scipy_opt)
        if res["status"] != "nao_linear":
            res["aviso"] = ("O modelo tem variáveis inteiras e é linear: resolvi com o LP inteiro "
                            "(branch and bound do HiGHS), que acha o ótimo exato.")
            return res
        log("GRG com inteiras: o modelo não é linear (%s); branch and bound sobre o GRG" % res["celula"])
        return resolver_bb(P, plan, op, np, scipy_opt)
    if op.get("multistart") and int(op.get("partidas", 10) or 10) > 1:
        return resolver_multistart(P, plan, op, np, scipy_opt)
    return resolver_slsqp(P, plan, op, np, scipy_opt)


def resolver_bb(P, plan, op, np, scipy_opt):
    """Branch and bound sobre o GRG (SLSQP), como o GRG do Excel com
    inteiras: resolve o problema sem a exigencia de inteiro; se uma variavel
    inteira sai fracionaria, divide em dois (x <= piso e x >= teto) e segue
    em profundidade, descartando os ramos que nao podem ganhar do melhor
    ponto inteiro ja achado. "Todos diferentes" com dois valores iguais
    divide em xi <= xj - 1 e xi >= xj + 1. Num modelo nao convexo, como no
    Excel, o resultado pode nao ser o otimo global."""
    n = P.n
    inteiras = np.zeros(n, dtype=bool)
    inteiras[P.inteiras] = True
    grupos = [np.array(g) for g in P.diferentes]
    tol_viol = float(op.get("tol_restricoes", 1e-6))
    tol_int = 1e-6
    tempo_max = float(op.get("tempo_max", 0) or 0)
    max_nos = int(op.get("max_nos", 0) or 0) or 20000
    estado = {"nos": 0, "iter": 0, "inteiras": 0, "melhor": None, "x": None, "motivo": None}

    def valor(r):
        return P.sinal * r["f"] if P.sinal else 0.0

    def relaxacao(lb, ub, extra, x_ini):
        P2 = copy.copy(P)
        P2.lb, P2.ub = lb, ub
        P2.inteiras, P2.diferentes = [], []
        if extra:
            linhas = np.zeros((len(extra), n + P.m + 1))
            for t, (coef, cte) in enumerate(extra):  # coef.x + cte >= 0
                linhas[t, :n] = coef
                linhas[t, n + P.m] = cte
            P2.Ri = np.vstack([P.Ri, linhas])
            P2.origem_i = list(P.origem_i) + ["ramificação do branch and bound"] * len(extra)
        P2.x0 = np.clip(np.array(x_ini, dtype=float), lb, ub)
        op2 = dict(op, _texto="branch and bound, %d nós: " % estado["nos"], escala_objetivo="asinh")
        return resolver_slsqp(P2, plan, op2, np, scipy_opt)

    def repetidos(x):
        """Um par (i, j) de um grupo "todos diferentes" com o mesmo valor, ou None."""
        for g in grupos:
            vistos = {}
            for j in g:
                k = round(float(x[j]))
                if k in vistos:
                    return vistos[k], int(j)
                vistos[k] = int(j)
        return None

    def anotar_inteiro(x):
        """Ponto com as inteiras inteiras: arredonda, acerta as continuas com o
        GRG (inteiras presas) e guarda se for viavel e melhor."""
        xr = np.array(x, dtype=float)
        xr[inteiras] = np.round(xr[inteiras])
        cand = None
        y = plan.aval(xr)
        if all(np.isfinite(y[k]) for k in P.y_usados) and P.violacao(xr, y) <= tol_viol:
            cand = {"x": xr, "f": P.objetivo(y)}
        if cand is None or (~inteiras & (P.ub > P.lb)).any():
            r = resolver_slsqp(_fixar_inteiras(P, xr, inteiras, np), plan,
                               dict(op, _texto="branch and bound: "), np, scipy_opt)
            estado["iter"] += r.get("iteracoes", 0)
            if r.get("x") is not None and r.get("viol", math.inf) <= tol_viol:
                if cand is None or valor(r) < (P.sinal * cand["f"] if P.sinal else 0.0):
                    cand = {"x": np.array(r["x"], dtype=float), "f": r["f"]}
        if cand is None:
            return
        estado["inteiras"] += 1
        v = P.sinal * cand["f"] if P.sinal else 0.0
        if estado["melhor"] is None or v < estado["melhor"]:
            estado["melhor"], estado["x"] = v, cand["x"]
            log("branch and bound: ponto inteiro com objetivo %r (nó %d)" % (cand["f"], estado["nos"]))

    pilha = [(P.lb.copy(), P.ub.copy(), [], P.x0.copy())]
    interrompido = False
    while pilha:
        if estado["melhor"] is not None and not P.sinal:
            break  # sem objetivo: o primeiro ponto inteiro viavel basta
        if estado["nos"] >= max_nos:
            estado["motivo"] = "limite de %d nós" % max_nos
            break
        if tempo_max and plan.tempo() > tempo_max:
            estado["motivo"] = "tempo máximo atingido"
            break
        lb, ub, extra, x_ini = pilha.pop()
        estado["nos"] += 1
        r = relaxacao(lb, ub, extra, x_ini)
        estado["iter"] += r.get("iteracoes", 0)
        if r["status"] == "interrompido":
            interrompido = True
            break
        if r.get("x") is None or r.get("viol", math.inf) > tol_viol:
            continue  # sem ponto viavel neste ramo
        if estado["melhor"] is not None and valor(r) >= estado["melhor"] - 1e-9 * max(1.0, abs(estado["melhor"])):
            continue  # este ramo nao ganha do melhor ponto inteiro
        x = np.array(r["x"], dtype=float)
        frac = np.abs(x - np.round(x))
        frac[~inteiras] = 0.0
        if frac.max() > tol_int:
            j = int(np.argmax(np.where(frac > tol_int, 0.5 - np.abs(frac - 0.5), -1.0)))
            piso, teto = math.floor(x[j]), math.ceil(x[j])
            ub_a, lb_b = ub.copy(), lb.copy()
            ub_a[j], lb_b[j] = piso, teto
            filhos = [(lb, ub_a, extra, x), (lb_b, ub, extra, x)]
            if x[j] - piso > 0.5:
                filhos.reverse()  # o ramo mais perto do valor achado primeiro
            pilha.extend(reversed(filhos))
            continue
        par = repetidos(x)
        if par is not None:
            i, j = par
            coef = np.zeros(n)
            coef[i], coef[j] = -1.0, 1.0
            pilha.append((lb, ub, extra + [(-coef, -1.0)], x))  # xi - xj - 1 >= 0
            pilha.append((lb, ub, extra + [(coef, -1.0)], x))   # xj - xi - 1 >= 0
            continue
        anotar_inteiro(x)

    if estado["x"] is None:
        status = "interrompido" if interrompido else ("limite_tempo" if estado["motivo"] == "tempo máximo atingido"
                                                      else "inviavel")
        return {"status": status, "x": None if interrompido else P.x0.tolist(), "metodo": "GRG + branch and bound",
                "iteracoes": estado["iter"],
                "mensagem": "Branch and bound: nenhum ponto com as variáveis inteiras cumpre as restrições "
                            "(%d nós%s)." % (estado["nos"], ", " + estado["motivo"] if estado["motivo"] else "")}
    completo = not pilha and not interrompido and not estado["motivo"]
    status = "otimo" if completo or not P.sinal else (
        "interrompido" if interrompido else ("limite_tempo" if estado["motivo"] == "tempo máximo atingido"
                                             else "limite_iteracoes"))
    return {"status": status, "x": estado["x"].tolist(), "metodo": "GRG + branch and bound",
            "iteracoes": estado["iter"],
            "mensagem": "Branch and bound: %d nós, %d pontos inteiros viáveis%s." % (
                estado["nos"], estado["inteiras"], "" if completo else " (" + (estado["motivo"] or "parado") + ")"),
            "tentativas": "branch and bound sobre o GRG: %d nós, %d pontos inteiros viáveis, melhor objetivo %r" % (
                estado["nos"], estado["inteiras"], (P.sinal * estado["melhor"]) if P.sinal else None)}


def _limites_implicitos(P, lin, np, voltas=3):
    """Limites que as restricoes lineares impoem as variaveis sem limite
    (em "soma = 1" com x >= 0, cada x fica <= 1). So mexe no que e infinito."""
    lb, ub = P.lb.copy(), P.ub.copy()
    if lin is None:
        return lb, ub
    Ae, be, Ai, bi = lin
    linhas = list(zip(Ai, bi)) + list(zip(Ae, be)) + [(-a, -b) for a, b in zip(Ae, be)]
    for _ in range(voltas):
        mudou = False
        for a, b in linhas:  # a.x + b >= 0
            with np.errstate(invalid="ignore"):
                M = np.where(a > 0, a * ub, np.where(a < 0, a * lb, 0.0))  # maior a_k x_k
            infinito = ~np.isfinite(M)
            if infinito.sum() > 1:
                continue
            soma = float(M[~infinito].sum())
            for j in np.nonzero(a)[0]:
                if infinito.any() and not infinito[j]:
                    continue
                L = -b - (soma - (0.0 if infinito[j] else M[j]))  # a_j x_j >= L
                v = L / a[j]
                if not np.isfinite(v):
                    continue
                if a[j] > 0 and not np.isfinite(lb[j]):
                    lb[j], mudou = v, True
                elif a[j] < 0 and not np.isfinite(ub[j]):
                    ub[j], mudou = v, True
        if not mudou:
            break
    return lb, ub


def resolver_multistart(P, plan, op, np, scipy_opt):
    """Como o Multistart do Excel: o GRG roda primeiro do ponto atual (o
    resultado nunca e pior que sem o Multistart) e depois de pontos de uma
    amostra sorteada entre os limites (cumprindo as restricoes lineares,
    avaliada num pedido so). De cada regiao da amostra so parte o melhor
    ponto dela (nenhum ponto melhor a menos da distancia critica), dos
    melhores para os piores, pulando os que estao perto de onde o GRG ja
    partiu ou chegou. Fica o melhor resultado."""
    n = P.n
    partidas = max(1, int(op.get("partidas", 10) or 10))
    S = min(1000, max(5, int(op.get("populacao", 100) or 100)))
    semente = int(op.get("semente", 0) or 0)
    tempo_max = float(op.get("tempo_max", 0) or 0)
    tol_viol = float(op.get("tol_restricoes", 1e-6))
    rng = np.random.default_rng(semente if semente else None)

    try:
        lin = _linhas_lineares(P, plan, np, rng)
    except ErroPlanilha:
        lin = None
    lb, ub = _limites_implicitos(P, lin, np)
    sem_limite = [P.nomes_x[j] for j in range(n) if not (np.isfinite(lb[j]) and np.isfinite(ub[j]))]
    if sem_limite:
        r = resolver_slsqp(P, plan, op, np, scipy_opt)
        r["aviso"] = ("O Multistart não rodou: ele sorteia os pontos de partida entre os limites das "
                      "variáveis e precisa de limite inferior e superior em todas (como no Excel). Sem "
                      "limite: %s%s. Acrescente restrições como \"%s <= 100\" ou desmarque o Multistart. "
                      "O GRG rodou só do ponto atual."
                      % (", ".join(sem_limite[:5]),
                         " e mais %d" % (len(sem_limite) - 5) if len(sem_limite) > 5 else "", sem_limite[0]))
        return r
    if np.any(lb > P.lb) or np.any(ub < P.ub):
        log("multistart: limites tirados das restrições lineares em %d variáveis"
            % int(np.sum((lb > P.lb) | (ub < P.ub))))

    livre = ub > lb
    w = np.where(livre, ub - lb, 1.0)
    nl = max(1, int(livre.sum()))

    def dist(A, b):
        """Distancia na escala dos limites (0 a 1), so nas variaveis livres."""
        return np.sqrt((((A - b) / w)[..., livre] ** 2).sum(axis=-1) / nl)

    def chave(f, v):  # viaveis primeiro (pelo melhor objetivo), depois a menor violacao
        return (0, P.sinal * f) if v <= tol_viol else (1, v)

    feitas = []
    estado = {"motivo": None}

    def rodar_de(x_ini, k):
        P2 = copy.copy(P)
        P2.x0 = np.clip(np.asarray(x_ini, dtype=float), P.lb, P.ub)
        op2 = dict(op, _texto="Multistart, partida %d de %d: " % (k, partidas))
        r = resolver_slsqp(P2, plan, op2, np, scipy_opt)
        x = np.asarray(r["x"], dtype=float) if r.get("x") is not None else P2.x0
        f, v = float(r.get("f", math.nan)), float(r.get("viol", math.inf))
        feitas.append({"k": k, "ini": P2.x0, "x": x, "f": f, "viol": v, "r": r})
        log("multistart: partida %d: %s, objetivo %r, violação %.3g" % (k, r["status"], f, v))
        if r["status"] == "interrompido":
            estado["motivo"] = "interrompido"
        elif tempo_max and plan.tempo() >= tempo_max:
            estado["motivo"] = "tempo"

    # Partida 1: o ponto atual (erros da planilha aqui valem como no GRG comum)
    try:
        rodar_de(P.x0, 1)
    except Parada:
        return {"status": "interrompido", "x": P.x0.tolist(), "metodo": "Multistart",
                "mensagem": "interrompido pelo usuário", "iteracoes": 0}
    # Amostras: quando as regioes de uma acabam antes das partidas pedidas,
    # sorteia outra (no maximo 10).
    S_usado, candidatos, lotes = 0, 0, 0
    reparar = None
    if lin is not None:
        P3 = copy.copy(P)
        P3.lb, P3.ub = lb, ub
        reparar = _reparador(P3, lin, livre, np)
    acabou = estado["motivo"] is not None or (P.sinal == 0.0 and feitas[0]["viol"] <= tol_viol)
    try:
        while not acabou and len(feitas) < partidas and lotes < 10:
            if tempo_max and plan.tempo() >= tempo_max:
                estado["motivo"] = "tempo"
                break
            lotes += 1
            X = lb + _hipercubo(rng, S, n, np) * np.where(livre, ub - lb, 0.0)
            if reparar is not None:
                X = reparar(X)
            ys = plan.avals(np.ascontiguousarray(X))
            S_usado += len(X)
            chaves = []
            for i in range(len(X)):
                y = ys[i]
                if all(np.isfinite(y[k]) for k in P.y_usados):
                    chaves.append(chave(P.objetivo(y), P.violacao(X[i], y)))
                else:
                    chaves.append((2, 0.0))
            ordem = sorted(range(len(X)), key=lambda i: chaves[i])
            posto = np.empty(len(X), dtype=int)
            posto[ordem] = np.arange(len(X))
            D = np.array([dist(X, X[i]) for i in range(len(X))])
            # Distancia critica: a mediana da distancia ao 3o vizinho mais perto.
            # Parte so o melhor ponto de cada regiao (nenhum melhor mais perto que ela).
            viz = min(3, len(X) - 1)
            raio = float(np.median(np.sort(D, axis=1)[:, viz])) if viz > 0 else 0.0
            raio = max(raio, 1e-6)  # pontos repetidos (o conserto leva varios ao mesmo lugar): uma regiao so
            lideres = [i for i in ordem if chaves[i][0] < 2 and
                       not np.any((D[i] < raio) & (posto < posto[i]))]
            candidatos += len(lideres)
            log("multistart: amostra %d de %d pontos, distância crítica %.3g, %d regiões"
                % (lotes, len(X), raio, len(lideres)))
            novas = 0
            for i in lideres:
                if len(feitas) >= partidas or estado["motivo"] is not None:
                    break
                if any(dist(p["ini"], X[i]) < raio or dist(p["x"], X[i]) < raio for p in feitas):
                    continue
                try:
                    rodar_de(X[i], len(feitas) + 1)
                    novas += 1
                except ErroPlanilha as e:
                    log("multistart: partida com erro na planilha (%s)" % e)
                if P.sinal == 0.0 and feitas[-1]["viol"] <= tol_viol:
                    acabou = True
                    break
            if novas == 0:
                break
    except Parada:
        estado["motivo"] = "interrompido"

    melhor = min(feitas, key=lambda p: chave(p["f"], p["viol"]) if math.isfinite(p["f"]) else (3, 0.0))
    if melhor["viol"] <= tol_viol:  # empate (1e-9 relativo): a primeira partida que chegou la
        melhor = next(p for p in feitas if p["viol"] <= tol_viol and math.isfinite(p["f"]) and
                      P.sinal * (p["f"] - melhor["f"]) <= 1e-9 * max(1.0, abs(melhor["f"])))
    r = dict(melhor["r"])
    r["x"] = np.asarray(melhor["x"], dtype=float).tolist()
    otimos = sorted({float("%.6g" % p["f"]) for p in feitas
                     if p["r"]["status"] == "otimo" and p["viol"] <= tol_viol and math.isfinite(p["f"])})
    if estado["motivo"] == "interrompido":
        r["status"] = "interrompido"
    elif estado["motivo"] == "tempo":
        r["status"] = "limite_tempo"
    fim = {"interrompido": "interrompido pelo usuário", "tempo": "tempo máximo atingido"}.get(
        estado["motivo"], "%d de %d partidas" % (len(feitas), partidas) if len(feitas) >= partidas
        else "%d partidas; as amostras não tinham outras regiões" % len(feitas))
    r["tentativas"] = ("multistart: %s (%d pontos sorteados, %d regiões), %d ótimos locais diferentes, "
                       "melhor na partida %d; " % (fim, S_usado, candidatos, len(otimos), melhor["k"]) +
                       "; ".join("partida %d%s: %s (%s, %d iter.)" % (
                           p["k"], " (ponto atual)" if p["k"] == 1 else "", "%.10g" % p["f"],
                           "convergiu" if p["r"]["status"] == "otimo" else p["r"]["status"],
                           p["r"].get("iteracoes", 0)) for p in feitas))
    r["metodo"] = "Multistart + " + melhor["r"].get("metodo", "SLSQP")
    r["iteracoes"] = sum(p["r"].get("iteracoes", 0) for p in feitas)
    r["objetivo_inicial"] = feitas[0]["r"].get("objetivo_inicial")
    r["partidas"] = len(feitas)
    r["amostra"] = S_usado
    if estado["motivo"] is not None:
        r["mensagem"] = "Multistart: " + fim
    return r


# ---------------------------------------------------------------------------
# Evolutivo: evolucao diferencial propria, com busca local pelo GRG
# ---------------------------------------------------------------------------

def _hipercubo(rng, S, n, np):
    """Amostra em hipercubo latino em [0, 1)^n (S pontos), sem depender da
    versao do SciPy."""
    u = (rng.random((S, n)) + np.argsort(rng.random((S, n)), axis=0)) / S
    return u


def _linhas_lineares(P, plan, np, rng, tol=1e-6):
    """Quais restricoes sao lineares nas variaveis (dentro dos limites)?
    Devolve (A_eq, b_eq, A_in, b_in): A x + b = 0 e A x + b >= 0, so com as
    linhas lineares. Custa um gradiente (n + 1 avaliacoes) e uma avaliacao
    num ponto sorteado, e so se alguma restricao depender de celulas."""
    n, m, nm = P.n, P.m, P.n + P.m
    R = np.vstack([P.Re, P.Ri]) if (len(P.Re) or len(P.Ri)) else np.zeros((0, nm + 1))
    if not len(R):
        return None
    usa_y = R[:, n:nm] != 0
    J = np.zeros((m, n))
    c = np.zeros(m)
    lineares_y = np.ones(m, dtype=bool)
    if usa_y.any():
        x0 = P.x0
        largura = P.ub - P.lb
        # Variavel sem limite (o Multistart usa isto para achar os limites que
        # as restricoes impoem): passo e sorteio na escala do valor atual.
        aberta = ~np.isfinite(largura)
        escala = np.where(aberta, 2.0 * np.maximum(1.0, np.abs(x0)), largura)
        h = 0.5 * escala
        h[x0 + h > P.ub] *= -1.0
        h[largura <= 0] = 0.0
        y0, J = plan.grad(x0, h)
        u = rng.random(n)
        xr = np.where(aberta, np.clip(x0 + (u - 0.5) * escala, P.lb, P.ub),
                      P.lb + u * np.where(aberta, 0.0, largura))
        yr = plan.aval(xr)
        prev = y0 + J @ (xr - x0)
        erro = np.abs(yr - prev) / np.maximum(1.0, np.abs(yr))
        lineares_y = np.isfinite(yr) & np.isfinite(y0) & (erro <= tol)
        c = y0 - J @ x0
    linear = ~np.any(usa_y & ~lineares_y[None, :], axis=1)
    A = R[:, :n] + R[:, n:nm] @ J
    b = R[:, n:nm] @ c + R[:, nm]
    ne = len(P.Re)
    eq, ineq = linear[:ne], linear[ne:]
    if not (eq.any() or ineq.any()):
        return None
    return A[:ne][eq], b[:ne][eq], A[ne:][ineq], b[ne:][ineq]


def _reparador(P, lin, livre, np, voltas=30, preservar=False):
    """Funcao que leva cada ponto (linhas de X) ao ponto mais proximo que
    cumpre as restricoes lineares, mexendo so nas variaveis livres: projecao
    exata em cada restricao (com os limites), repetida em ciclo. Nao avalia
    a planilha. Assim o evolutivo nao perde tempo com pontos que nao somam 1,
    por exemplo."""
    Ae, be, Ai, bi = lin
    linhas = [(a, a * livre, b, True) for a, b in zip(Ae, be)] + \
             [(a, a * livre, b, False) for a, b in zip(Ai, bi)]
    linhas = [(a, d, b, igual, float(a @ d), d != 0) for a, d, b, igual in linhas if np.any(d != 0)]
    if not linhas:
        return None
    lb, ub = P.lb, P.ub

    def _passo(Y, g, D, a, b, igual):
        # a.x + b = 0 (ou >= 0) com lb <= x <= ub, andando na direcao D de
        # cada linha: x(t) = clip(Y - t D), e a.x(t) + b cai com t.
        aD = D @ a
        with np.errstate(divide="ignore", invalid="ignore"):
            t0 = g / aD
        # Caso comum: o passo exato sem bater em limite nenhum.
        Z = Y - t0[:, None] * D
        dentro = np.all((Z >= lb) & (Z <= ub), axis=1) & np.isfinite(t0)
        if not dentro.all():
            # Os que batem em limites: g(t) = a.clip(x - t D) + b e linear por
            # partes e nao cresce; Newton (que acha a raiz em poucos passos)
            # protegido por bissecao no intervalo [lo, hi].
            F, Df = Y[~dentro], D[~dentro]
            mov = Df != 0
            with np.errstate(divide="ignore", invalid="ignore"):
                t1 = np.where(mov, (F - ub) / Df, np.nan)
                t2 = np.where(mov, (F - lb) / Df, np.nan)
            lo = np.nanmin(np.minimum(t1, t2), axis=1)
            hi = np.nanmax(np.maximum(t1, t2), axis=1)
            t = np.clip(np.nan_to_num(t0[~dentro]), lo, hi)
            tol_g = 1e-12 * (1.0 + abs(b))
            for _ in range(60):
                W = F - t[:, None] * Df
                gt = np.clip(W, lb, ub) @ a + b
                acima = gt > 0
                lo = np.where(acima, t, lo)
                hi = np.where(acima, hi, t)
                if np.all(np.abs(gt) <= tol_g):
                    break
                livre_t = (W > lb) & (W < ub)
                inclin = (livre_t * (a * Df)).sum(axis=1)
                with np.errstate(divide="ignore", invalid="ignore"):
                    tn = t + gt / inclin
                ruim = ~np.isfinite(tn) | (tn <= lo) | (tn >= hi)
                t = np.where(ruim, 0.5 * (lo + hi), tn)
            # Para ">=", fica do lado em que a.x + b >= 0.
            t = np.where(gt >= 0, t, lo) if not igual else t
            Z[~dentro] = np.clip(F - t[:, None] * Df, lb, ub)
        return np.clip(Z, lb, ub)

    def projetar(X, a, d, b, igual, ad, nz):
        # Violacoes de arredondamento (1e-9 relativo) ficam como estao: num
        # vertice com varias restricoes ativas, projetar uma de cada vez faz o
        # ponto escorregar pela quina (o otimo do GRG andava 0,004 por causa
        # de violacoes de 1e-11).
        g = X @ a + b
        tol = 1e-9 * (1.0 + abs(b))
        alvo = np.abs(g) > tol if igual else g < -tol
        if not alvo.any():
            return X
        Y = X[alvo]
        if not preservar:
            Z = _passo(Y, g[alvo], np.broadcast_to(d, Y.shape), a, b, igual)
        else:
            # Modelo de liga/desliga: primeiro sem tirar do limite as
            # variaveis que estao nele (o zero continua zero); se nao der,
            # com todas.
            D = np.where((Y > lb) & (Y < ub), d, 0.0)
            sem = ~np.any(D != 0, axis=1)
            D[sem] = d
            Z = _passo(Y, g[alvo], D, a, b, igual)
            gz = Z @ a + b
            falta = ~np.isfinite(gz) | (np.abs(gz) > tol if igual else gz < -tol)
            if falta.any():
                Z[falta] = _passo(Y[falta], g[alvo][falta], np.broadcast_to(d, Y[falta].shape), a, b, igual)
        X = X.copy()
        X[alvo] = Z
        return X

    iguais = [l for l in linhas if l[3]]

    def reparar(X, voltas=voltas):
        X = np.clip(np.asarray(X, dtype=float), lb, ub)
        for _ in range(max(1, int(voltas))):
            for a, d, b, igual, ad, nz in linhas:
                X = projetar(X, a, d, b, igual, ad, nz)
            if len(linhas) == 1:
                return X
            pior = 0.0
            for a, d, b, igual, _, _ in linhas:
                g = X @ a + b
                pior = max(pior, float((np.abs(g) if igual else -g).max()) / (1.0 + abs(b)))
            if pior <= 1e-9:
                return X
        # Sem tempo para cumprir tudo: as igualdades por ultimo (o evolutivo
        # quase nunca acerta uma igualdade sozinho; desigualdades ele acha).
        for a, d, b, igual, ad, nz in iguais:
            X = projetar(X, a, d, b, igual, ad, nz)
        return X
    return reparar


def _fixar_inteiras(P, x, inteiras, np):
    """Copia do problema com as variaveis inteiras presas nos valores de x
    (para rodar o GRG, que nao trata inteiras)."""
    P2 = copy.copy(P)
    P2.lb, P2.ub = P.lb.copy(), P.ub.copy()
    xi = np.array(x, dtype=float)
    if inteiras.any():
        xi[inteiras] = np.round(xi[inteiras])
        P2.lb[inteiras] = xi[inteiras]
        P2.ub[inteiras] = xi[inteiras]
    P2.inteiras = []
    P2.x0 = np.clip(xi, P2.lb, P2.ub)
    return P2


def resolver_evolutivo(P, plan, op, np, scipy_opt):
    """Evolucao diferencial propria (jDE: cada ponto adapta seus F e CR;
    mutacao current-to-pbest/1), com:
      - restricoes lineares cumpridas por conserto (projecao), sem avaliar;
      - regras de Deb para as restricoes (viavel ganha de inviavel; entre
        inviaveis, a menor violacao);
      - uma geracao inteira avaliada num pedido so;
      - com "polir": quando a populacao empaca, uma busca local curta com o
        GRG a partir do melhor ponto (o resultado volta para a populacao) e,
        no fim, o polimento com o GRG."""
    n = P.n
    sem_limite = [P.nomes_x[j] for j in range(n) if not (np.isfinite(P.lb[j]) and np.isfinite(P.ub[j]))]
    if sem_limite:
        return {"status": "erro", "x": None, "metodo": "Evolutivo",
                "mensagem": "O método evolutivo precisa de limite inferior e superior em todas as "
                            "variáveis, como no Excel. Sem limite: %s%s. Acrescente restrições como "
                            "\"%s <= 100\"." % (", ".join(sem_limite[:5]),
                                                " e mais %d" % (len(sem_limite) - 5) if len(sem_limite) > 5 else "",
                                                sem_limite[0])}
    S = max(5, int(op.get("populacao", 100) or 100))
    semente = int(op.get("semente", 0) or 0)
    max_ger = int(op.get("max_iter", 0) or 0) or 1000000
    tempo_max = float(op.get("tempo_max", 0) or 0)
    sem_melhora = float(op.get("tempo_sem_melhora", 30) or 0)
    convergencia = float(op.get("convergencia", 1e-4) or 0)
    tol_viol = float(op.get("tol_restricoes", 1e-6))
    polir = bool(op.get("polir", True))
    # Modelo de liga/desliga (custo fixo, faixas de PROCV): a mutacao pode
    # parar exatamente no limite e o conserto nao religa quem esta nele.
    # Desligado por padrao: num modelo continuo (a carteira de 32 fundos)
    # deixou o evolutivo mais lento.
    liga_desliga = bool(op.get("liga_desliga", False))
    # Igualdades: o evolutivo quase nunca cai exatamente nelas; ele trabalha
    # com uma folga e o GRG (se houver) aperta.
    folga_igual = float(op.get("folga_igualdade", 1e-4)) if polir else tol_viol
    inteiras = np.zeros(n, dtype=bool)
    if P.inteiras:
        inteiras[P.inteiras] = True
    lb_int, ub_int = np.ceil(P.lb), np.floor(P.ub)
    grupos_dif = [np.array(g) for g in P.diferentes]
    rng = np.random.default_rng(semente if semente else None)
    # Busca local com o GRG durante a evolucao (so com "polir" e se houver
    # variavel continua para mexer).
    hibrido = polir and not inteiras.all()

    # Restricoes lineares (como "soma = 1") sao cumpridas por construcao: cada
    # ponto do evolutivo e consertado antes de ir a planilha.
    reparar = None
    try:
        lin = _linhas_lineares(P, plan, np, rng)
        if lin is not None:
            livre = (P.ub > P.lb) & ~inteiras
            reparar = _reparador(P, lin, livre, np, preservar=liga_desliga)
    except ErroPlanilha:
        reparar = None
    if reparar is not None:
        log("evolutivo: %d restrições lineares cumpridas por conserto" % (len(lin[0]) + len(lin[2])))

    estado = {"ger": 0, "motivo": None}
    melhor = {"x": P.x0.copy(), "f": None, "viol": math.inf, "t": plan.tempo(), "ger": 0,
              "f_ref": None, "viol_ref": math.inf}
    # "Melhora" para o tempo sem melhora: so conta uma melhora relativa maior
    # que a convergencia (o Excel fala em melhora "significativa"); senao o
    # evolutivo segue por migalhas ate o tempo maximo.
    tol_melhora = convergencia if convergencia > 0 else 1e-4
    memoria = {}

    def _anotar(x, f, v):
        if not math.isfinite(v):
            return
        viavel, viavel_antes = v <= tol_viol, melhor["viol"] <= tol_viol
        if viavel and viavel_antes:
            melhorou = P.sinal * (f - melhor["f"]) < 0 if P.sinal else False
        else:
            melhorou = (viavel and not viavel_antes) or (not viavel and not viavel_antes and v < melhor["viol"])
        if melhorou or melhor["f"] is None:
            melhor.update(x=x.copy(), f=f, viol=v)
            if melhorou:
                if viavel and melhor["f_ref"] is not None and melhor["viol_ref"] <= tol_viol:
                    significativa = P.sinal * (melhor["f_ref"] - f) > tol_melhora * max(1.0, abs(melhor["f_ref"]))
                elif viavel:
                    significativa = True  # o primeiro ponto viavel
                else:
                    significativa = v < (1.0 - 10 * tol_melhora) * melhor["viol_ref"]
                if significativa:
                    melhor.update(t=plan.tempo(), ger=estado["ger"], f_ref=f, viol_ref=v)

    def _guardar(x, y):
        """Guarda (energia, violacao para o evolutivo) do ponto x."""
        if all(np.isfinite(y[k]) for k in P.y_usados):
            f = P.objetivo(y)
            v = P.violacao(x, y)
            ri, re_ = P.residuos(x, y)
            vd = max(float(np.max(-ri, initial=0.0)), float(np.max(np.abs(re_) - folga_igual, initial=0.0)))
            e = P.sinal * f if P.sinal else 0.0
        else:
            f, v, vd, e = math.nan, math.inf, math.inf, math.inf
        memoria[x.tobytes()] = (e, vd)
        _anotar(x, f, v)

    # O conserto nao pode custar mais que ~20% do tempo da planilha: com uma
    # planilha leve e muitas restricoes, faz menos voltas de projecao.
    conserto = {"voltas": 30, "t": 0.0, "pontos": 0, "t_aval": 0.0, "avals": 0}

    def ajustar(X):
        """Limites, conserto das restricoes lineares e inteiras arredondadas."""
        X = np.clip(np.asarray(X, dtype=float), P.lb, P.ub)
        if reparar is not None:
            t = time.perf_counter()
            X = reparar(X, conserto["voltas"])
            conserto["t"] += time.perf_counter() - t
            conserto["pontos"] += len(X)
        for g in grupos_dif:
            # "Todos diferentes": a ordem dos valores vira 1..N (uma permutacao)
            X[:, g] = np.argsort(np.argsort(X[:, g], axis=1, kind="stable"), axis=1) + 1.0
        if inteiras.any():
            X[:, inteiras] = np.clip(np.round(X[:, inteiras]), lb_int[inteiras], ub_int[inteiras])
        return np.ascontiguousarray(X)

    def avaliar_lote(X):
        """X (ja ajustado): pontos nas linhas. Os que ainda nao foram
        avaliados vao a planilha num pedido so (uma geracao inteira de uma
        vez: o vai e vem do canal custa mais que a planilha leve).
        Devolve (energia, violacao) de cada ponto."""
        novos = {}
        for i in range(len(X)):
            k = X[i].tobytes()
            if k not in memoria:
                novos.setdefault(k, i)
        if novos:
            if len(memoria) + len(novos) > 4 * S:
                memoria.clear()
                novos = {}
                for i in range(len(X)):
                    novos.setdefault(X[i].tobytes(), i)
            idx = list(novos.values())
            t = time.perf_counter()
            ys = plan.avals(X[idx])
            conserto["t_aval"] += time.perf_counter() - t
            conserto["avals"] += len(idx)
            for i, y in zip(idx, ys):
                _guardar(X[i].copy(), y)
        R = [memoria[X[i].tobytes()] for i in range(len(X))]
        return np.array([r[0] for r in R], dtype=float), np.array([r[1] for r in R], dtype=float)

    def ganha(e1, v1, e2, v2):
        """Regras de Deb: o ponto 1 e melhor ou igual ao 2?"""
        f1, f2 = v1 <= tol_viol, v2 <= tol_viol
        return np.where(f1 & f2, e1 <= e2, np.where(f1 != f2, f1, v1 <= v2))

    def ordem_pop(E, V):
        viavel = V <= tol_viol
        return np.lexsort((np.where(viavel, E, V), ~viavel))

    # O ponto de partida (os valores da planilha) conta como candidato.
    y0 = plan.aval(P.x0)
    _guardar(P.x0.copy(), y0)
    f0 = P.objetivo(y0) if all(np.isfinite(y0[k]) for k in P.y_usados) else None

    # Populacao inicial: o ponto atual (consertado), metade perto dele (passos
    # de 1% a 20% da largura dos limites: para melhorar a partir dele, e nao
    # so sortear longe) e o resto em hipercubo latino nos limites.
    X = P.lb + _hipercubo(rng, S, n, np) * (P.ub - P.lb)
    X[0] = P.x0
    perto = max(0, S // 2 - 1)
    if perto:
        escala = np.exp(rng.uniform(np.log(0.01), np.log(0.2), size=(perto, 1)))
        X[1:1 + perto] = X[0] + rng.normal(size=(perto, n)) * escala * (P.ub - P.lb)
    X = ajustar(X)
    E, V = avaliar_lote(X)
    Fp = np.full(S, 0.5)
    CRp = np.full(S, 0.9)
    p_melhores = max(2, int(round(0.1 * S)))
    linhas = np.arange(S)

    # Com o polimento, o evolutivo usa ate 80% do tempo maximo e deixa o
    # resto para o GRG.
    tempo_de = 0.8 * tempo_max if (tempo_max and hibrido) else tempo_max
    escala_ls = op.get("escala_objetivo", "auto")
    if escala_ls == "auto":
        escala_ls = "asinh"
    busca = {"feitas": 0, "melhoraram": 0, "iter": 10, "ger_fim": 0, "vistos": set(),
             "taxa": None, "taxa_de": 0.0, "t_fim": plan.tempo(), "ref": None, "inutil": False}
    ESPERA = 10  # geracoes da evolucao entre uma busca local e a seguinte

    def situacao():
        return (melhor["viol"], melhor["f"])

    def ganho(a, b):
        """Quanto o melhor ponto melhorou da situacao a para a b."""
        (va, fa), (vb, fb) = a, b
        if fb is None or not math.isfinite(vb):
            return 0.0
        if fa is None or not math.isfinite(va):
            return math.inf
        if vb <= tol_viol:
            if va > tol_viol:
                return math.inf
            return max(0.0, P.sinal * (fa - fb)) if P.sinal else 0.0
        return math.inf if vb < va else 0.0

    def busca_local():
        """Algumas iteracoes do GRG a partir do melhor ponto da populacao; se
        melhorar, o ponto entra no lugar do pior. Devolve True se o usuario
        pediu para parar."""
        i0 = ordem_pop(E, V)[0]
        x_ini = X[i0].copy()
        busca["vistos"].add(x_ini.tobytes())
        busca["feitas"] += 1
        antes, t0 = situacao(), plan.tempo()
        P2 = _fixar_inteiras(P, x_ini, inteiras, np)
        # Partida suave: o primeiro passo do GRG fica pequeno, para ele
        # melhorar a partir deste ponto em vez de saltar para longe.
        op2 = dict(op, max_iter=busca["iter"], escala_objetivo=escala_ls, _passo_inicial=0.3,
                   tempo_max=tempo_de or 0,
                   _texto="evolutivo, geração %d, busca local com o GRG: " % estado["ger"])
        try:
            r = resolver_slsqp(P2, plan, op2, np, scipy_opt)
        except ErroPlanilha as e:
            log("busca local: erro na planilha (%s)" % e)
            r = {"status": "erro", "x": None}
        busca["ger_fim"] = estado["ger"]
        if r["status"] == "interrompido":
            return True
        melhorou = False
        if r.get("x") is not None:
            xl = ajustar(np.array(r["x"], dtype=float).reshape(1, -1))
            el, vl = avaliar_lote(xl)
            if r["status"] == "otimo":
                busca["vistos"].add(xl[0].tobytes())
            melhorou = bool(ganha(el, vl, E[i0:i0 + 1], V[i0:i0 + 1])[0]) and \
                not (el[0] == E[i0] and vl[0] == V[i0])
            if melhorou:
                pior = ordem_pop(E, V)[-1]
                X[pior], E[pior], V[pior] = xl[0], el[0], vl[0]
                busca["melhoraram"] += 1
        taxa = ganho(antes, situacao()) / max(1e-9, plan.tempo() - t0)
        # Enquanto a busca local rende mais (por segundo) que a evolucao, ela
        # ganha mais iteracoes; senao volta a ser curta.
        if melhorou and taxa > busca["taxa_de"]:
            busca["iter"] = min(2 * busca["iter"], 160)
        else:
            busca["iter"] = 10
        log("busca local %d (%s): %s, melhor %r -> %r, %.1f s" % (
            busca["feitas"], r.get("metodo", "GRG"), r["status"], antes[1], melhor["f"], plan.tempo() - t0))
        # Sem melhora (ou o GRG ja convergiu): outra busca so depois de a
        # evolucao melhorar de forma significativa.
        busca.update(taxa=taxa, t_fim=plan.tempo(), ref=situacao(),
                     inutil=not melhorou or r["status"] == "otimo")
        return False

    def quer_buscar(t, convergiu):
        """Chama a busca local? Quando a populacao convergiu ou empacou, ou
        quando a ultima busca rendeu mais que a evolucao desde entao."""
        if not hibrido or X[ordem_pop(E, V)[0]].tobytes() in busca["vistos"]:
            return False
        if busca["inutil"] and melhor["ger"] <= busca["ger_fim"]:
            return False
        if convergiu:
            return True
        if estado["ger"] - busca["ger_fim"] < ESPERA:
            return False
        busca["taxa_de"] = ganho(busca["ref"], situacao()) / max(1e-9, t - busca["t_fim"])
        empacou = estado["ger"] - melhor["ger"] >= ESPERA
        return empacou or busca["taxa"] is None or busca["taxa"] > busca["taxa_de"]

    interrompido = False
    t_de = plan.tempo()
    busca.update(t_fim=t_de, ref=situacao())
    try:
        while True:
            estado["ger"] += 1
            # Mutacao current-to-pbest/1 com F e CR proprios de cada ponto (jDE)
            ordem = ordem_pop(E, V)
            Fn = np.where(rng.random(S) < 0.1, 0.1 + 0.9 * rng.random(S), Fp)
            CRn = np.where(rng.random(S) < 0.1, rng.random(S), CRp)
            pb = ordem[rng.integers(0, p_melhores, S)]
            r1 = (linhas + rng.integers(1, S, S)) % S
            r2 = (linhas + rng.integers(1, S, S)) % S
            for _ in range(100):
                igual = r2 == r1
                if not igual.any():
                    break
                r2[igual] = (linhas[igual] + rng.integers(1, S, int(igual.sum()))) % S
            Vt = X + Fn[:, None] * (X[pb] - X) + Fn[:, None] * (X[r1] - X[r2])
            if liga_desliga:
                # Metade das vezes fica exatamente no limite: 0 vira 0 de
                # verdade, e nao 0,0000023 (que ja cobraria um frete).
                no_limite = rng.random((S, n)) < 0.5
                Vt = np.where(Vt < P.lb, np.where(no_limite, P.lb, 0.5 * (X + P.lb)), Vt)
                Vt = np.where(Vt > P.ub, np.where(no_limite, P.ub, 0.5 * (X + P.ub)), Vt)
            else:
                Vt = np.where(Vt < P.lb, 0.5 * (X + P.lb), Vt)
                Vt = np.where(Vt > P.ub, 0.5 * (X + P.ub), Vt)
            cruza = rng.random((S, n)) < CRn[:, None]
            cruza[linhas, rng.integers(0, n, S)] = True
            U = ajustar(np.where(cruza, Vt, X))
            Eu, Vu = avaliar_lote(U)
            troca = ganha(Eu, Vu, E, V)
            X[troca], E[troca], V[troca] = U[troca], Eu[troca], Vu[troca]
            Fp[troca], CRp[troca] = Fn[troca], CRn[troca]
            if reparar is not None and conserto["pontos"] and conserto["avals"]:
                razao = (conserto["t"] / conserto["pontos"]) / (conserto["t_aval"] / conserto["avals"])
                if razao > 0.2:
                    conserto["voltas"] = max(1, conserto["voltas"] // 2)
                elif razao < 0.05:
                    conserto["voltas"] = min(30, conserto["voltas"] * 2)
                conserto.update(t=0.0, pontos=0, t_aval=0.0, avals=0)

            plan.progresso(iter=estado["ger"], f=melhor["f"], x=melhor["x"].tolist(),
                           texto="evolutivo, geração %d" % estado["ger"])
            t = plan.tempo()
            if tempo_de and t > tempo_de:
                estado["motivo"] = "tempo máximo atingido" if tempo_de == tempo_max else \
                    "80% do tempo máximo (o resto fica para o polimento)"
                break
            if estado["ger"] >= max_ger:
                estado["motivo"] = "limite de gerações"
                break
            if sem_melhora and t - melhor["t"] > sem_melhora:
                estado["motivo"] = "%.0f s sem melhora" % sem_melhora
                break
            convergiu = False
            if convergencia and (V <= tol_viol).all() and np.isfinite(E).all():
                convergiu = float(np.std(E)) <= convergencia * abs(float(np.mean(E)))
            if quer_buscar(t, convergiu):
                if busca_local():
                    interrompido = True
                    estado["motivo"] = "interrompido pelo usuário"
                    break
                continue
            if convergiu:
                estado["motivo"] = "a população convergiu"
                break
    except Parada:
        interrompido = True
        estado["motivo"] = "interrompido pelo usuário"
    log("evolutivo: %d gerações, população %d, %d buscas locais (%d melhoraram), %.1f s, "
        "melhor f=%r viol=%.3g (%s)%s" % (estado["ger"], S, busca["feitas"], busca["melhoraram"],
                                          plan.tempo() - t_de, melhor["f"], melhor["viol"], estado["motivo"],
                                          "; conserto com %d voltas" % conserto["voltas"] if reparar else ""))

    base = {"x": melhor["x"], "f": melhor["f"], "viol": melhor["viol"], "ok": False,
            "mensagem": "evolutivo: %s" % estado["motivo"], "rotulo": "Evolutivo",
            "iteracoes": estado["ger"], "interrompido": interrompido}
    polido = None
    candidato = None
    restante = tempo_max - plan.tempo() if tempo_max else 0.0
    if hibrido and not interrompido and (not tempo_max or restante > 0):
        # Termina com o GRG (SLSQP) a partir do melhor ponto, com as inteiras fixas.
        x_ini = melhor["x"] if melhor["viol"] <= tol_viol else X[ordem_pop(E, V)[0]]
        P2 = _fixar_inteiras(P, x_ini, inteiras, np)
        # Mesma escala da busca local: com "auto", o GRG tentaria de novo com o
        # objetivo cru quando o ponto ja e otimo (nao sai do lugar). Sem a
        # partida suave: com ela o GRG chegou a "convergir" sem sair do lugar
        # (8153 na carteira, onde o otimo e 8191); sem ela, do mesmo ponto,
        # foi ao otimo, com o mesmo numero de iteracoes.
        op2 = dict(op, tempo_max=tempo_max or 0, escala_objetivo=escala_ls, _passo_inicial=0.0,
                   _texto="polindo com o GRG: ")
        try:
            polido = resolver_slsqp(P2, plan, op2, np, scipy_opt)
        except ErroPlanilha as e:
            log("polimento: erro na planilha (%s)" % e)
            polido = None
        if polido is not None and polido.get("status") == "interrompido":
            interrompido = True
        if polido is not None and polido.get("x") is not None:
            xp = np.array(polido["x"], dtype=float)
            yp = plan.aval(xp)
            if all(np.isfinite(yp[k]) for k in P.y_usados):
                candidato = {"x": xp, "f": P.objetivo(yp), "viol": P.violacao(xp, yp),
                             "ok": polido["status"] == "otimo", "mensagem": polido.get("mensagem", ""),
                             "rotulo": "Evolutivo + " + polido.get("metodo", "SLSQP"),
                             "iteracoes": polido.get("iteracoes", 0), "interrompido": False}

    # O polido fica se cumprir as restricoes e nao for pior (empate: o polido,
    # que passou pelo teste de otimo do GRG). "Pior" com folga da precisao:
    # o ponto do evolutivo pode ganhar uns 1e-7 so por usar a tolerancia das
    # restricoes.
    escolhido = base
    if candidato is not None:
        if candidato["viol"] <= tol_viol:
            if base["viol"] > tol_viol or base["f"] is None or not P.sinal or \
                    P.sinal * (candidato["f"] - base["f"]) <= max(1e-9, tol_viol) * max(1.0, abs(base["f"])):
                escolhido = candidato
        elif base["viol"] > tol_viol and candidato["viol"] < base["viol"]:
            escolhido = candidato
    if escolhido is not base and escolhido["ok"]:
        status = "otimo"
    elif interrompido:
        status = "interrompido"
    elif estado["motivo"] and estado["motivo"].startswith(("tempo máximo", "80% do tempo")) or \
            (polido or {}).get("status") == "limite_tempo":
        status = "limite_tempo"
    elif estado["motivo"] == "limite de gerações":
        status = "limite_iteracoes"
    else:
        status = "parou"
    tentou = "evolutivo: %d gerações de %d pontos" % (estado["ger"], S)
    if busca["feitas"]:
        tentou += ", %d buscas locais com o GRG (%d melhoraram)" % (busca["feitas"], busca["melhoraram"])
    tentou += ", %s, melhor objetivo %s" % (estado["motivo"],
                                           "%.10g" % melhor["f"] if melhor["f"] is not None else "-")
    if melhor["viol"] > tol_viol:
        tentou += " (sem ponto que cumpra todas as restrições; violação %.3g)" % melhor["viol"]
    if polido is not None:
        tentou += "; polimento: %s" % (polido.get("tentativas") or polido.get("mensagem"))
    mensagem = escolhido["mensagem"]
    if escolhido is base and melhor["viol"] > tol_viol:
        mensagem = "o evolutivo não achou um ponto que cumpra todas as restrições (%s)" % estado["motivo"]
    return {"status": status, "x": np.asarray(escolhido["x"], dtype=float).tolist(), "mensagem": mensagem,
            "metodo": escolhido["rotulo"], "iteracoes": estado["ger"] + (polido or {}).get("iteracoes", 0),
            "geracoes": estado["ger"], "populacao": S, "buscas_locais": busca["feitas"],
            "objetivo_inicial": f0, "tentativas": tentou}


def limpar_limites(P, r, y_de, tol_viol, np, tol=1e-9):
    """Encosta nos limites as variaveis que ficaram a um fio deles (SLSQP deixa
    restos como 3e-21 onde a resposta e 0), se isso nao piorar nada."""
    x = r["x"]
    escala_lb = tol * np.maximum(1.0, np.abs(np.where(np.isfinite(P.lb), P.lb, 0.0)))
    escala_ub = tol * np.maximum(1.0, np.abs(np.where(np.isfinite(P.ub), P.ub, 0.0)))
    perto_lb = np.isfinite(P.lb) & (x != P.lb) & (np.abs(x - P.lb) <= escala_lb)
    perto_ub = np.isfinite(P.ub) & (x != P.ub) & (np.abs(x - P.ub) <= escala_ub)
    if not (perto_lb.any() or perto_ub.any()):
        return r
    x2 = x.copy()
    x2[perto_lb] = P.lb[perto_lb]
    x2[perto_ub] = P.ub[perto_ub]
    try:
        y2 = y_de(x2)
    except ErroPlanilha:
        return r
    f2, v2 = P.objetivo(y2), P.violacao(x2, y2)
    if v2 <= max(tol_viol, r["viol"]) and P.sinal * (f2 - r["f"]) <= 1e-9 * max(1.0, abs(r["f"])):
        log("limpeza: %d variaveis encostadas nos limites" % int(perto_lb.sum() + perto_ub.sum()))
        return dict(r, x=x2, f=f2, viol=v2)
    return r


# ---------------------------------------------------------------------------
# Avaliacao pela traducao das formulas (sem recalcular a planilha)
# ---------------------------------------------------------------------------

class PlanilhaTraduzida(Planilha):
    """A mesma interface, avaliando pelo NumPy. So o progresso (e com ele o
    pedido de parada e as pausas) vai ao LibreOffice."""

    def __init__(self, base, tr):
        Planilha.__init__(self, base.enviar, base.receber, base.np)
        self.tr = tr
        self.t_ini, self.t_pausa = base.t_ini, base.t_pausa
        self.n_aval, self.n_pedidos = base.n_aval, base.n_pedidos
        self.t_aval = 0.0
        self._t_prog = -1.0

    def _avaliar(self, X):
        t = time.perf_counter()
        Y = self.tr.avaliar(X)
        self.t_aval += time.perf_counter() - t
        self.n_aval += len(X)
        return Y

    def aval(self, x):
        chave = x.tobytes()
        if self._aval[0] != chave:
            self._aval = (chave, self._avaliar(x[None, :])[0])
        return self._aval[1]

    def avals(self, X):
        X = self.np.asarray(X, dtype=float)
        Y = self._avaliar(X)
        if len(X):
            self._aval = (self.np.ascontiguousarray(X[-1]).tobytes(), Y[-1])
        return list(Y)

    def grad(self, x, h):
        np = self.np
        chave = x.tobytes() + h.tobytes()
        if self._grad[0] == chave:
            return self._grad[1], self._grad[2]
        nz = np.nonzero(h)[0]
        X = np.repeat(x[None, :], 1 + len(nz), axis=0)
        X[1 + np.arange(len(nz)), nz] += h[nz]
        Y = self._avaliar(X)
        y = Y[0]
        J = np.zeros((len(y), len(x)))
        J[:, nz] = ((Y[1:] - y) / h[nz][:, None]).T
        self._aval = (x.tobytes(), y)
        self._grad = (chave, y, J)
        return y, J

    def progresso(self, **info):
        agora = time.perf_counter()
        if agora - self._t_prog < INTERVALO_PROGRESSO:
            return
        self._t_prog = agora
        Planilha.progresso(self, **info)


def _comparar(a, b):
    """Maior diferenca relativa entre dois vetores e onde (NaN com NaN conta como igual)."""
    pior, onde = 0.0, None
    for i, (u, v) in enumerate(zip(a, b)):
        u, v = float(u), float(v)
        fu, fv = math.isfinite(u), math.isfinite(v)
        if not fu and not fv:
            continue
        d = math.inf if fu != fv else abs(u - v) / max(1.0, abs(u), abs(v))
        if d > pior:
            pior, onde = d, i
    return pior, onde


def _ponto_teste(mod, np):
    """Um ponto perto do inicial, dentro dos limites, com todas as variaveis mexidas."""
    rng = np.random.default_rng(20240607)
    x0 = np.array(mod["x0"], dtype=float)
    lb, ub = np.array(mod["lb"], dtype=float), np.array(mod["ub"], dtype=float)
    u = rng.random(len(x0)) - 0.5
    finito = np.isfinite(lb) & np.isfinite(ub)
    passo = np.where(finito, 0.3 * (ub - lb), 0.2 * np.maximum(1.0, np.abs(x0)))
    x = np.clip(np.clip(x0, lb, ub) + u * passo, lb, ub)
    idx = sorted(mod.get("inteiras") or [])
    if idx:
        x[idx] = np.clip(np.round(x[idx]), np.ceil(lb[idx]), np.floor(ub[idx]))
    return x


def traduzir(d, mod, plan, np):
    """Traduz as formulas e confere com a planilha. Devolve (planilha a usar, info)."""
    info = {"modo": "planilha"}
    t0 = time.perf_counter()
    try:
        import tradutor as T
        T.usar_dialeto("libreoffice")
        nomes_y = mod.get("nomes_y") or []

        def nome(i):
            return nomes_y[i] if i is not None and i < len(nomes_y) else "y%s" % i

        tr = T.Modelo(T.Folhas(d["folhas"], d.get("definidos")), d["variaveis"], d["saidas"], d["folha"])
        info.update(traduzidas=tr.n_traduzidas, constantes=tr.n_constantes, grupos=tr.n_grupos,
                    agrupadas=tr.n_agrupadas, aviso_grupos=tr.aviso_grupos,
                    grupos_recusados=tr.grupos_recusados[:5], t_traduzir=time.perf_counter() - t0)
        x0 = np.array(mod["x0"], dtype=float)
        y = tr.avaliar(x0[None, :])[0]
        dif, i = _comparar(y, d["y0"])
        if dif > TOL_TRADUCAO:
            raise T.NaoSuportado("no ponto inicial, a tradução de %s deu %r e a planilha tem %r"
                                 % (nome(i), float(y[i]), d["y0"][i]))
        info["dif_x0"] = dif
        x1 = _ponto_teste(mod, np)
        t1 = time.perf_counter()
        y1_planilha = plan.aval(x1)
        info["t_ponto_teste"] = time.perf_counter() - t1
        y1 = tr.avaliar(x1[None, :])[0]
        dif, i = _comparar(y1, y1_planilha)
        if dif > TOL_TRADUCAO:
            raise T.NaoSuportado("no ponto de teste, a tradução de %s deu %r e a planilha %r"
                                 % (nome(i), float(y1[i]), float(y1_planilha[i])))
        info["dif_x1"] = dif
        info["modo"] = "traduzido"
        info["t_preparar"] = time.perf_counter() - t0
        return PlanilhaTraduzida(plan, tr), info
    except Parada:
        raise
    except ErroPlanilha as e:
        info["motivo"] = "a planilha deu erro no ponto de teste (%s)" % e
    except Exception as e:
        if type(e).__name__ == "NaoSuportado":
            info["motivo"] = str(e)
        else:   # erro do tradutor: avalia pela planilha
            log(traceback.format_exc())
            info["motivo"] = "erro no tradutor (%s: %s)" % (type(e).__name__, e)
    info["t_preparar"] = time.perf_counter() - t0
    log("traducao: avaliando pela planilha (%s)" % info.get("motivo"))
    return plan, info


# Laco principal
# ---------------------------------------------------------------------------

def main():
    entrada = sys.stdin.buffer
    saida = sys.stdout.buffer
    try:
        # O processo roda com -E (ignora PYTHONIOENCODING); sem isto o log
        # sai na codificacao do Windows e os acentos viram lixo.
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    def enviar(obj):
        saida.write(json.dumps(obj, separators=(",", ":")).encode("utf-8") + b"\n")
        saida.flush()

    def receber():
        linha = entrada.readline()
        if not linha:
            raise EOFError("o LibreOffice fechou o canal")
        return json.loads(linha.decode("utf-8"))

    try:
        import numpy as np
        import scipy
        import scipy.optimize as scipy_opt
    except Exception as e:
        enviar({"cmd": "ola", "ok": False, "python": sys.version.split()[0],
                "erro": "SciPy indisponível neste Python (%s: %s)" % (type(e).__name__, e)})
        return
    enviar({"cmd": "ola", "ok": True, "versao": VERSAO, "python": sys.version.split()[0],
            "executavel": sys.executable, "scipy": scipy.__version__, "numpy": np.__version__})

    while True:
        try:
            msg = receber()
        except EOFError:
            break
        cmd = msg.get("cmd")
        if cmd == "sair":
            break
        if cmd != "resolver":
            enviar({"cmd": "fim", "status": "erro", "x": None, "mensagem": "comando inesperado: %r" % cmd})
            receber()
            continue
        plan = Planilha(enviar, receber, np)
        t0 = time.perf_counter()
        info = None
        try:
            if msg.get("planilha"):
                plan, info = traduzir(msg["planilha"], msg["modelo"], plan, np)
                log("traducao:", json.dumps(info, default=str))
            res = resolver(msg["modelo"], msg.get("opcoes") or {}, plan, np, scipy_opt)
            if isinstance(plan, PlanilhaTraduzida):
                info["t_aval"] = plan.t_aval
                if res.get("x") is not None:
                    res["y"] = [float(v) for v in plan.tr.avaliar(np.array(res["x"], dtype=float)[None, :])[0]]
        except Parada:
            res = {"status": "interrompido", "x": None, "mensagem": "interrompido pelo usuário"}
        except ErroPlanilha as e:
            res = {"status": "erro", "x": None, "mensagem": "Erro na planilha: %s" % e}
        except Exception:
            log(traceback.format_exc())
            res = {"status": "erro", "x": None, "mensagem": traceback.format_exc()}
        if info is not None:
            res["traducao"] = info
        res.update({"cmd": "fim", "avaliacoes": plan.n_aval, "pedidos": plan.n_pedidos,
                    "t_externo": time.perf_counter() - t0 - plan.t_pausa})
        if plan.t_pausa:
            res["t_pausa"] = plan.t_pausa
        enviar(res)
        try:
            receber()
        except EOFError:
            break


if __name__ == "__main__":
    main()
