# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Experimento da Fase 1 (so para dimensionar o solver, NAO e a arquitetura final).

Resolve o modelo do Solver salvo na planilha com SciPy, avaliando objetivo e
restricoes pelo recalculo do proprio LibreOffice, e conta quantas avaliacoes
foram necessarias. Fala com o LibreOffice pela ponte UNO, entao precisa de um
Python que tenha "uno" E "scipy" ao mesmo tempo -- isso existe no Linux
(python3-uno + pip install scipy), mas nao no Windows, onde a arquitetura
prevista e a extensao conversando por texto com um Python externo.

Uso:
  python3 fase1/experimentos/scipy_pela_ponte.py racao_poedeiras.ods --metodo lp
  python3 fase1/experimentos/scipy_pela_ponte.py racao_poedeiras.ods --metodo slsqp
  python3 fase1/experimentos/scipy_pela_ponte.py Arquivo_Inicial.xlsx --fixar B1=-1 --asinh --passo 1e-6

O gradiente e calculado por diferenca finita para frente escrevendo UMA celula
por vez (o modo mais barato medido na Fase 1). A planilha nao e salva.
"""
import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time

import numpy as np
import uno
from com.sun.star.beans import PropertyValue
from scipy.optimize import linprog, minimize

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "..", "extensao"))
import medicao_fase1 as M  # noqa: E402  (leitura do modelo salvo)


def pv(nome, valor):
    p = PropertyValue()
    p.Name = nome
    p.Value = valor
    return p


class Avaliador(object):
    def __init__(self, doc):
        self.doc = doc
        self.m = M.ler_modelo(doc)
        self.x_original = np.array(self.m.variaveis.ler())
        self.n_aval = 0
        self.t_planilha = 0.0
        self._x_escrito = None
        doc.lockControllers()
        doc.addActionLock()

    def _saidas(self):
        out = []
        for c in self.m.saidas:
            out.extend(c.ler())
        return np.array(out)

    def avaliar(self, x):
        t = time.perf_counter()
        self.m.variaveis.escrever([float(v) for v in x])
        y = self._saidas()
        self.n_aval += 1
        self.t_planilha += time.perf_counter() - t
        self._x_escrito = np.array(x, dtype=float)
        return y

    def jacobiana(self, x, y0, passo_rel):
        t = time.perf_counter()
        x = np.array(x, dtype=float)
        if self._x_escrito is None or not np.array_equal(self._x_escrito, x):
            self.m.variaveis.escrever([float(v) for v in x])
        J = np.zeros((len(y0), len(x)))
        for j in range(len(x)):
            h = passo_rel * max(1.0, abs(x[j]))
            c = self.m.variaveis.celula(j)
            c.setValue(x[j] + h)
            J[:, j] = (self._saidas() - y0) / h
            c.setValue(x[j])
            self.n_aval += 1
        self._x_escrito = x
        self.t_planilha += time.perf_counter() - t
        return J

    def restaurar(self):
        self.m.variaveis.escrever(list(self.x_original))
        self.doc.calculateAll()
        self.doc.removeActionLock()
        self.doc.unlockControllers()


def montar(av, fixar):
    """Limites, restricoes (sobre o vetor de saidas) e sinal do objetivo."""
    m = av.m
    lb, ub = np.array(m.limites_inf), np.array(m.limites_sup)
    coords = m.variaveis.coordenadas()
    for k, v in fixar.items():
        lb[k] = ub[k] = v
    pos, k = {}, 0
    for c in m.saidas:
        pos[c.nome] = (k, c.n)
        k += c.n
    desig, iguais = [], []  # (indices em y, sinal, rhs): sinal*(y - rhs) >= 0  ou  y - rhs == 0
    for r in m.restricoes:
        if r.e_limite or r.rel not in (1, 2, 3):
            continue
        a, b = pos[r.lhs.nome]
        if r.rhs_celulas is not None:
            rhs = np.array(r.rhs_celulas.ler())
        else:
            rhs = np.full(b, r.rhs_const)
        if len(rhs) == 1:
            rhs = np.full(b, rhs[0])
        idx = np.arange(a, a + b)
        if r.rel == 1:
            desig.append((idx, -1.0, rhs))
        elif r.rel == 3:
            desig.append((idx, 1.0, rhs))
        else:
            iguais.append((idx, rhs))
    sinal = -1.0 if m.sentido == 1 else 1.0  # SciPy minimiza
    if m.sentido == 3:
        raise SystemExit("'atingir valor' nao e tratado neste experimento")
    return lb, ub, desig, iguais, sinal, coords


def resolver_lp(av, fixar):
    lb, ub, desig, iguais, s, _ = montar(av, fixar)
    t0 = time.perf_counter()
    x0 = np.clip(av.x_original, lb, ub)
    y0 = av.avaliar(x0)
    J = av.jacobiana(x0, y0, passo_rel=1.0)  # passo 1: exato se o modelo for linear
    c0 = y0 - J @ x0
    sup = np.where(np.isfinite(ub), ub, lb + 100.0)
    xr = lb + np.random.default_rng(1).random(len(lb)) * (sup - lb)
    yr = av.avaliar(xr)
    erro_lin = float(np.max(np.abs(yr - (c0 + J @ xr)) / np.maximum(1.0, np.abs(yr))))
    A_ub = [-sg * J[idx] for idx, sg, rhs in desig]
    b_ub = [sg * (c0[idx] - rhs) for idx, sg, rhs in desig]
    A_eq = [J[idx] for idx, rhs in iguais]
    b_eq = [rhs - c0[idx] for idx, rhs in iguais]
    r = linprog(s * J[0],
                A_ub=np.vstack(A_ub) if A_ub else None, b_ub=np.concatenate(b_ub) if b_ub else None,
                A_eq=np.vstack(A_eq) if A_eq else None, b_eq=np.concatenate(b_eq) if b_eq else None,
                bounds=list(zip(lb, ub)), method="highs")
    yf = av.avaliar(r.x) if r.x is not None else None
    print("LP: %s" % r.message)
    print("  avaliacoes: %d   tempo: %.3f s   erro de linearidade: %.2g" % (av.n_aval, time.perf_counter() - t0, erro_lin))
    if yf is not None:
        print("  objetivo (recalculado na planilha): %.10g" % yf[0])
        print("  x = %s" % np.array2string(r.x, precision=6, max_line_width=110))


def resolver_slsqp(av, fixar, passo, asinh, maxiter):
    lb, ub, desig, iguais, s, _ = montar(av, fixar)
    x0 = np.clip(av.x_original, lb, ub)
    memo_y, memo_J = {}, {}

    def y_de(x):
        k = x.tobytes()
        if k not in memo_y:
            memo_y.clear()
            memo_y[k] = av.avaliar(x)
        return memo_y[k]

    def J_de(x):
        k = x.tobytes()
        if k not in memo_J:
            memo_J.clear()
            memo_J[k] = av.jacobiana(x, y_de(x), passo)
        return memo_J[k]

    if asinh:  # mesma solucao (asinh e crescente), escala moderada
        f = lambda x: s * np.arcsinh(y_de(x)[0])
        g = lambda x: s * J_de(x)[0] / np.sqrt(1.0 + y_de(x)[0] ** 2)
    else:
        f = lambda x: s * y_de(x)[0]
        g = lambda x: s * J_de(x)[0]
    cons = []
    for idx, sg, rhs in desig:
        cons.append({"type": "ineq",
                     "fun": (lambda x, idx=idx, sg=sg, rhs=rhs: sg * (y_de(x)[idx] - rhs)),
                     "jac": (lambda x, idx=idx, sg=sg: sg * J_de(x)[idx])})
    for idx, rhs in iguais:
        cons.append({"type": "eq",
                     "fun": (lambda x, idx=idx, rhs=rhs: y_de(x)[idx] - rhs),
                     "jac": (lambda x, idx=idx: J_de(x)[idx])})
    y_ini = av.avaliar(x0)
    t0 = time.perf_counter()
    r = minimize(f, x0, jac=g, constraints=cons, bounds=list(zip(lb, ub)), method="SLSQP",
                 options={"maxiter": maxiter, "ftol": 1e-9})
    dt = time.perf_counter() - t0
    yf = av.avaliar(r.x)
    print("SLSQP: status %d (%s)" % (r.status, r.message))
    print("  iteracoes: %d   avaliacoes: %d   tempo: %.1f s   (%.2f ms por avaliacao na planilha)"
          % (r.nit, av.n_aval, dt, 1000 * av.t_planilha / max(1, av.n_aval)))
    print("  objetivo: %.6g (ponto inicial dentro dos limites) -> %.6g" % (y_ini[0], yf[0]))
    print("  demais saidas no fim: %s" % np.array2string(yf[1:], precision=6, max_line_width=110))
    print("  variaveis com valor > 1e-6: %d" % int((np.abs(r.x) > 1e-6).sum()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("planilha")
    ap.add_argument("--metodo", choices=("lp", "slsqp"), default="slsqp")
    ap.add_argument("--asinh", action="store_true", help="otimizar asinh(objetivo) (bom para razoes muito ingremes)")
    ap.add_argument("--passo", type=float, default=1e-6, help="passo relativo da diferenca finita (padrao 1e-6)")
    ap.add_argument("--maxiter", type=int, default=200)
    ap.add_argument("--fixar", action="append", default=[], metavar="CELULA=VALOR",
                    help="fixa uma celula variavel (ex.: B1=-1); pode repetir")
    args = ap.parse_args()

    perfil = tempfile.mkdtemp(prefix="nlpsolver_exp_")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    s.close()
    proc = subprocess.Popen(["soffice", "--headless", "--invisible", "--norestore", "--nodefault",
                             "-env:UserInstallation=" + uno.systemPathToFileUrl(perfil),
                             "--accept=socket,host=127.0.0.1,port=%d;urp;" % porta],
                            stderr=subprocess.DEVNULL)
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    for _ in range(120):
        try:
            ctx = resolver.resolve("uno:socket,host=127.0.0.1,port=%d;urp;StarOffice.ComponentContext" % porta)
            break
        except Exception:
            time.sleep(0.5)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    try:
        doc = desktop.loadComponentFromURL(uno.systemPathToFileUrl(os.path.abspath(args.planilha)),
                                           "_blank", 0, (pv("Hidden", True),))
        av = Avaliador(doc)
        folha = doc.Sheets.getByName(av.m.folha)
        coords = av.m.variaveis.coordenadas()
        fixar = {}
        for item in args.fixar:
            cel, val = item.split("=")
            a = folha.getCellRangeByName(cel).getCellAddress()
            fixar[coords.index((a.Sheet, a.Column, a.Row))] = float(val)
        print("\n".join(M.descrever_modelo(av.m)))
        print()
        try:
            if args.metodo == "lp":
                resolver_lp(av, fixar)
            else:
                resolver_slsqp(av, fixar, args.passo, args.asinh, args.maxiter)
        finally:
            av.restaurar()
            doc.close(True)
    finally:
        desktop.terminate()
        proc.wait(30)


if __name__ == "__main__":
    main()
