# -*- coding: utf-8 -*-
"""
Solver NLP para LibreOffice - programa externo (roda no Python do usuario,
o que tem NumPy e SciPy).

A extensao abre este programa e conversa com ele por stdin/stdout, uma
mensagem JSON por linha:

  programa -> LO   {"cmd":"ola","ok":true,"scipy":...}          (ao iniciar)
  LO -> programa   {"cmd":"resolver","modelo":{...},"opcoes":{...}}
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

Logs vao para stderr (a extensao grava num arquivo).
"""

import copy
import json
import math
import sys
import time
import traceback

VERSAO = "0.5.2"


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
            res = resolver_slsqp(P, plan, op, np, scipy_opt)
            res["aviso"] = aviso
        return res
    if metodo == "slsqp":
        return resolver_slsqp(P, plan, op, np, scipy_opt)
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
        x = np.clip(np.array(res.x, dtype=float), P.lb, P.ub)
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

        def f(x):
            return s * float(T(P.objetivo(y_de(x)))) if s else 0.0

        def df(x):
            if not s:
                return np.zeros(P.n)
            y, J = yJ(x)
            return s * dT(float(y[P.obj])) * J[P.obj]

        cons = []
        if len(P.Ri):
            cons.append({"type": "ineq", "fun": lambda x: P.residuos(x, y_de(x))[0],
                         "jac": lambda x: P.jac_residuos(yJ(x)[1])[0]})
        if len(P.Re):
            cons.append({"type": "eq", "fun": lambda x: P.residuos(x, y_de(x))[1],
                         "jac": lambda x: P.jac_residuos(yJ(x)[1])[1]})
        estado = {"k": 0, "x": x_ini.copy()}

        def callback(xk):
            estado["k"] += 1
            estado["x"] = np.array(xk, dtype=float)
            fk = P.objetivo(y_de(estado["x"]))
            plan.progresso(iter=estado["k"], f=fk, texto=texto_extra + rotulo, x=estado["x"].tolist())
            if tempo_max and plan.tempo() > tempo_max:
                estado["motivo"] = "tempo máximo atingido"
                raise Parada()

        interrompido = False
        try:
            res = scipy_opt.minimize(f, x_ini, jac=df, method="SLSQP",
                                     bounds=scipy_opt.Bounds(P.lb, P.ub), constraints=cons,
                                     callback=callback, options={"maxiter": max_iter, "ftol": ftol})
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
        y = y_de(x)
        log("%s: ok=%s nit=%d f=%r msg=%s" % (rotulo, ok, nit, P.objetivo(y), msg))
        return {"x": x, "ok": ok, "mensagem": msg, "iteracoes": nit, "f": P.objetivo(y),
                "viol": P.violacao(x, y), "rotulo": rotulo, "interrompido": interrompido,
                "limite": estado.get("limite")}

    x0 = P.x0
    f0 = P.objetivo(y_de(x0))
    if escala == "auto":
        tentativas = [("asinh", "SLSQP (objetivo em asinh)"), ("nenhuma", "SLSQP")]
    elif escala == "asinh":
        tentativas = [("asinh", "SLSQP (objetivo em asinh)")]
    else:
        tentativas = [("nenhuma", "SLSQP")]

    resultados = []
    for transf, rotulo in tentativas:
        r = rodar(x0, transf, rotulo)
        resultados.append(r)
        if r["interrompido"] or r["limite"] == "limite_tempo":
            break
        moveu = not np.allclose(r["x"], x0, rtol=0, atol=1e-10)
        if r["ok"] and r["viol"] <= tol_viol and (moveu or P.sinal == 0.0):
            break

    def chave(r):  # viaveis primeiro (pelo melhor objetivo), depois a menor violacao
        if r["viol"] <= tol_viol:
            return (0, P.sinal * r["f"])
        return (1, r["viol"])

    melhor = limpar_limites(P, min(resultados, key=chave), y_de, tol_viol, np)
    status = "otimo" if melhor["ok"] else ("interrompido" if melhor["interrompido"] else (melhor["limite"] or "parou"))
    tentou = "; ".join("%s: %s (%d iter., objetivo %.10g)" % (r["rotulo"], "convergiu" if r["ok"] else r["mensagem"],
                                                             r["iteracoes"], r["f"]) for r in resultados)
    return {"status": status, "x": melhor["x"].tolist(), "mensagem": melhor["mensagem"],
            "metodo": melhor["rotulo"], "iteracoes": sum(r["iteracoes"] for r in resultados),
            "objetivo_inicial": f0, "tentativas": tentou}


# ---------------------------------------------------------------------------
# Evolutivo: evolucao diferencial (scipy.optimize.differential_evolution)
# ---------------------------------------------------------------------------

def _hipercubo(rng, S, n, np):
    """Amostra em hipercubo latino em [0, 1)^n (S pontos), sem depender da
    versao do SciPy."""
    u = (rng.random((S, n)) + np.argsort(rng.random((S, n)), axis=0)) / S
    return u


def resolver_evolutivo(P, plan, op, np, scipy_opt):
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
    # Igualdades: o evolutivo quase nunca cai exatamente nelas; ele trabalha
    # com uma folga e o polimento com o GRG (se houver) aperta no fim.
    folga_igual = float(op.get("folga_igualdade", 1e-4)) if polir else tol_viol
    inteiras = np.zeros(n, dtype=bool)
    if P.inteiras:
        inteiras[P.inteiras] = True
    rng = np.random.default_rng(semente if semente else None)

    melhor = {"x": P.x0.copy(), "f": None, "viol": math.inf, "t": plan.tempo(),
              "f_ref": None, "viol_ref": math.inf}
    # "Melhora" para o tempo sem melhora: so conta uma melhora relativa maior
    # que a convergencia (o Excel fala em melhora "significativa"); senao o
    # evolutivo segue por migalhas ate o tempo maximo.
    tol_melhora = convergencia if convergencia > 0 else 1e-4
    memoria = {}

    def _guardar(x, y):
        ok = all(np.isfinite(y[k]) for k in P.y_usados)
        if ok:
            f = P.objetivo(y)
            v = P.violacao(x, y)
            ri, re_ = P.residuos(x, y)
        else:
            f, v = math.nan, math.inf
            ri = np.full(len(P.Ri), -1e30)
            re_ = np.full(len(P.Re), 1e30)
        memoria[x.tobytes()] = (f, v, ri, re_)
        _anotar(x, f, v)

    def avaliar_lote(X):
        """X: pontos nas linhas (S, n). Os que ainda nao foram avaliados vao
        a planilha num pedido so (uma geracao inteira de uma vez: o vai e vem
        do canal custa mais que a planilha leve)."""
        X = np.ascontiguousarray(X, dtype=float)
        faltam = [i for i in range(len(X)) if X[i].tobytes() not in memoria]
        if faltam:
            if len(memoria) + len(faltam) > 4 * S:
                memoria.clear()
                faltam = list(range(len(X)))
            for i, y in zip(faltam, plan.avals(X[faltam])):
                _guardar(X[i].copy(), y)
        return [memoria[X[i].tobytes()] for i in range(len(X))]

    def avaliar(x):
        return avaliar_lote(np.asarray(x, dtype=float).reshape(1, -1))[0]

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
                    melhor.update(t=plan.tempo(), f_ref=f, viol_ref=v)

    # O SciPy chama as funcoes "vetorizadas": X com um ponto por coluna (n, S).
    def _colunas(X):
        X = np.asarray(X, dtype=float)
        return X.reshape(-1, 1) if X.ndim == 1 else X

    def energia(X):
        un = np.ndim(X) == 1
        e = np.array([(P.sinal * f if P.sinal else 0.0) if math.isfinite(f) else math.inf
                      for f, _, _, _ in avaliar_lote(_colunas(X).T)])
        return e[0] if un else e

    restricoes = []
    if len(P.Ri) or len(P.Re):
        def g(X):
            un = np.ndim(X) == 1
            G = np.array([np.concatenate([ri, re_]) for _, _, ri, re_ in avaliar_lote(_colunas(X).T)]).T
            return G[:, 0] if un else G
        lb_g = np.concatenate([np.zeros(len(P.Ri)), np.full(len(P.Re), -folga_igual)])
        ub_g = np.concatenate([np.full(len(P.Ri), np.inf), np.full(len(P.Re), folga_igual)])
        restricoes = [scipy_opt.NonlinearConstraint(g, lb_g, ub_g)]

    # Populacao inicial: hipercubo latino nos limites, com o ponto atual da
    # planilha como primeiro membro.
    pop = P.lb + _hipercubo(rng, S, n, np) * (P.ub - P.lb)
    pop[0] = np.clip(P.x0, P.lb, P.ub)
    if inteiras.any():
        pop[:, inteiras] = np.clip(np.round(pop[:, inteiras]), P.lb[inteiras], P.ub[inteiras])

    estado = {"ger": 0, "motivo": None}
    avaliar(pop[0].copy())
    f0 = melhor["f"]

    # Com o polimento, o evolutivo usa ate 80% do tempo maximo e deixa o
    # resto para o GRG.
    tempo_de = 0.8 * tempo_max if (tempo_max and polir and not inteiras.all()) else tempo_max

    def callback(xk, convergence=0.0):
        estado["ger"] += 1
        plan.progresso(iter=estado["ger"], f=melhor["f"], x=melhor["x"].tolist(),
                       texto="evolutivo, geração %d" % estado["ger"])
        t = plan.tempo()
        if tempo_de and t > tempo_de:
            estado["motivo"] = "tempo máximo atingido" if tempo_de == tempo_max else \
                "80% do tempo máximo (o resto fica para o polimento)"
            return True
        if sem_melhora and t - melhor["t"] > sem_melhora:
            estado["motivo"] = "%.0f s sem melhora" % sem_melhora
            return True
        return False

    kw = dict(bounds=list(zip(P.lb.tolist(), P.ub.tolist())), maxiter=max_ger, init=pop,
              tol=convergencia, polish=False, updating="deferred", vectorized=True,
              callback=callback, constraints=restricoes)
    if inteiras.any():
        kw["integrality"] = inteiras
    try:
        import inspect
        params = inspect.signature(scipy_opt.differential_evolution).parameters
        if semente:
            kw["rng" if "rng" in params else "seed"] = semente
    except Exception:
        pass

    interrompido = False
    t_de = plan.tempo()
    try:
        res = scipy_opt.differential_evolution(energia, **kw)
        if estado["motivo"] is None:
            estado["motivo"] = ("a população convergiu" if res.success
                                else "limite de gerações" if estado["ger"] >= max_ger else str(res.message))
    except Parada:
        interrompido = True
        estado["motivo"] = "interrompido pelo usuário"
    log("evolutivo: %d gerações, população %d, %.1f s, melhor f=%r viol=%.3g (%s)"
        % (estado["ger"], S, plan.tempo() - t_de, melhor["f"], melhor["viol"], estado["motivo"]))

    base = {"x": melhor["x"], "f": melhor["f"], "viol": melhor["viol"], "ok": False,
            "mensagem": "evolutivo: %s" % estado["motivo"], "rotulo": "Evolutivo",
            "iteracoes": estado["ger"], "interrompido": interrompido}
    candidatos = [base]
    polido = None
    restante = tempo_max - plan.tempo() if tempo_max else 0.0
    if polir and not interrompido and (not tempo_max or restante > 0) and not inteiras.all():
        # Termina com o GRG (SLSQP) a partir do melhor ponto, com as inteiras fixas.
        P2 = copy.copy(P)
        P2.lb, P2.ub = P.lb.copy(), P.ub.copy()
        xi = melhor["x"].copy()
        if inteiras.any():
            xi[inteiras] = np.round(xi[inteiras])
            P2.lb[inteiras] = xi[inteiras]
            P2.ub[inteiras] = xi[inteiras]
        P2.inteiras = []
        P2.x0 = np.clip(xi, P2.lb, P2.ub)
        op2 = dict(op, tempo_max=(plan.tempo() + restante) if tempo_max else 0,
                   _texto="polindo com o GRG: ")
        try:
            polido = resolver_slsqp(P2, plan, op2, np, scipy_opt)
        except Parada:
            polido = None
            interrompido = True
        if polido is not None and polido.get("x") is not None:
            xp = np.array(polido["x"], dtype=float)
            yp = plan.aval(xp)
            if all(np.isfinite(yp[k]) for k in P.y_usados):
                candidatos.append({"x": xp, "f": P.objetivo(yp), "viol": P.violacao(xp, yp),
                                   "ok": polido["status"] == "otimo", "mensagem": polido.get("mensagem", ""),
                                   "rotulo": "Evolutivo + " + polido.get("metodo", "SLSQP"),
                                   "iteracoes": polido.get("iteracoes", 0), "interrompido": False})

    def chave(r):
        if r["viol"] <= tol_viol:
            return (0, P.sinal * r["f"] if P.sinal else 0.0)
        return (1, r["viol"])

    escolhido = min(candidatos, key=chave)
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
    tentou = "evolutivo: %d gerações de %d pontos, %s, melhor objetivo %s" % (
        estado["ger"], S, estado["motivo"], "%.10g" % melhor["f"] if melhor["f"] is not None else "-")
    if melhor["viol"] > tol_viol:
        tentou += " (sem ponto que cumpra todas as restrições; violação %.3g)" % melhor["viol"]
    if polido is not None:
        tentou += "; polimento: %s" % (polido.get("tentativas") or polido.get("mensagem"))
    mensagem = escolhido["mensagem"]
    if escolhido is base and melhor["viol"] > tol_viol:
        mensagem = "o evolutivo não achou um ponto que cumpra todas as restrições (%s)" % estado["motivo"]
    return {"status": status, "x": np.asarray(escolhido["x"], dtype=float).tolist(), "mensagem": mensagem,
            "metodo": escolhido["rotulo"], "iteracoes": estado["ger"] + (polido or {}).get("iteracoes", 0),
            "geracoes": estado["ger"], "populacao": S, "objetivo_inicial": f0, "tentativas": tentou}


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
        try:
            res = resolver(msg["modelo"], msg.get("opcoes") or {}, plan, np, scipy_opt)
        except Parada:
            res = {"status": "interrompido", "x": None, "mensagem": "interrompido pelo usuário"}
        except ErroPlanilha as e:
            res = {"status": "erro", "x": None, "mensagem": "Erro na planilha: %s" % e}
        except Exception:
            log(traceback.format_exc())
            res = {"status": "erro", "x": None, "mensagem": traceback.format_exc()}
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
