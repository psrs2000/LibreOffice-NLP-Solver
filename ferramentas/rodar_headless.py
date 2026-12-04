# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Resolve o modelo salvo de uma ou mais planilhas sem abrir a janela do
LibreOffice (para testes). Usa o mesmo codigo da extensao.

Sobe um LibreOffice invisivel com um perfil temporario, copia
extensao/nlpsolver.py, extensao/pythonpath e extensao/externo para a pasta de
macros Python desse perfil e chama a macro nlpsolver.automatico, que abre a
planilha escondida, resolve e grava o relatorio. A planilha original NAO e
alterada (use --salvar-em para guardar uma copia resolvida).

Precisa de um Python que tenha o modulo "uno":
  Windows: "C:\\Program Files\\LibreOffice\\program\\python.exe" ferramentas\\rodar_headless.py planilha.ods
  Linux:   python3 ferramentas/rodar_headless.py planilha.ods

Opcoes do solver: --metodo, --escala, --passo, --max-iter, --tempo-max.
O relatorio vai para <planilha>_solve.txt (e .json) ao lado da planilha, ou
para a pasta --saida.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import uno

AQUI = os.path.dirname(os.path.abspath(__file__))
EXTENSAO = os.path.join(os.path.dirname(AQUI), "extensao")
MACRO = "vnd.sun.star.script:nlpsolver.py$automatico?language=Python&location=user"


def achar_soffice(indicado):
    if indicado:
        return indicado
    pasta_uno = os.path.dirname(os.path.abspath(uno.__file__))
    for nome in ("soffice.exe", "soffice"):
        p = os.path.join(pasta_uno, nome)
        if os.path.isfile(p):
            return p
    for p in (shutil.which("soffice"), "/usr/lib/libreoffice/program/soffice",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice",
              r"C:\Program Files\LibreOffice\program\soffice.exe"):
        if p and os.path.isfile(p):
            return p
    sys.exit("Nao achei o soffice; use --soffice CAMINHO")


def porta_livre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    s.close()
    return porta


def conectar(porta, timeout=60):
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    fim = time.time() + timeout
    while True:
        try:
            return resolver.resolve("uno:socket,host=127.0.0.1,port=%d;urp;StarOffice.ComponentContext" % porta)
        except Exception:
            if time.time() > fim:
                raise
            time.sleep(0.5)


def copiar_extensao(pasta_macros):
    shutil.copy(os.path.join(EXTENSAO, "nlpsolver.py"), pasta_macros)
    for sub in ("pythonpath", "externo"):
        shutil.copytree(os.path.join(EXTENSAO, sub), os.path.join(pasta_macros, sub),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("planilhas", nargs="+")
    ap.add_argument("--metodo", choices=("auto", "lp", "slsqp", "evolutivo"), default="auto")
    ap.add_argument("--escala", choices=("auto", "asinh", "nenhuma"), help="escala do objetivo (SLSQP)")
    ap.add_argument("--passo", type=float, help="passo relativo da diferenca finita (padrao 1e-6)")
    ap.add_argument("--max-iter", type=int)
    ap.add_argument("--tempo-max", type=float, help="segundos")
    ap.add_argument("--manter", choices=("auto", "nunca", "sempre"), default="auto",
                    help="auto: mantem a solucao se cumpre as restricoes e nao piora o objetivo; "
                         "nunca: restaura os valores originais; sempre: escreve o ponto final")
    ap.add_argument("--salvar-em", help="pasta onde salvar uma copia da planilha depois do solve")
    ap.add_argument("--soffice", help="caminho do soffice")
    ap.add_argument("--saida", help="pasta para os relatorios (padrao: ao lado da planilha)")
    ap.add_argument("--opcoes", metavar="JSON",
                    help='outras opcoes do solve, ex.: \'{"populacao": 50, "semente": 7, "polir": false}\'')
    args = ap.parse_args()

    opcoes = {"metodo": args.metodo, "manter": args.manter}
    for chave, valor in (("escala_objetivo", args.escala), ("passo", args.passo),
                         ("max_iter", args.max_iter), ("tempo_max", args.tempo_max)):
        if valor is not None:
            opcoes[chave] = valor
    if args.opcoes:
        opcoes.update(json.loads(args.opcoes))

    soffice = achar_soffice(args.soffice)
    perfil = tempfile.mkdtemp(prefix="nlpsolver_perfil_")
    env_perfil = "-env:UserInstallation=" + uno.systemPathToFileUrl(perfil)
    pasta_macros = os.path.join(perfil, "user", "Scripts", "python")
    os.makedirs(pasta_macros)
    copiar_extensao(pasta_macros)

    porta = porta_livre()
    proc = subprocess.Popen([soffice, "--headless", "--invisible", "--norestore", "--nologo",
                             "--nodefault", env_perfil,
                             "--accept=socket,host=127.0.0.1,port=%d;urp;" % porta])
    codigo = 0
    ctx = None
    try:
        ctx = conectar(porta)
        fabrica = ctx.ServiceManager.createInstanceWithContext(
            "com.sun.star.script.provider.MasterScriptProviderFactory", ctx)
        macro = fabrica.createScriptProvider("").getScript(MACRO)
        for planilha in args.planilhas:
            caminho = os.path.abspath(planilha)
            pasta = args.saida or os.path.dirname(caminho)
            os.makedirs(pasta, exist_ok=True)
            base = os.path.splitext(os.path.basename(caminho))[0]
            saida = os.path.join(pasta, base + "_solve.txt")
            op = dict(opcoes)
            if args.salvar_em:
                os.makedirs(args.salvar_em, exist_ok=True)
                op["salvar_em"] = os.path.join(args.salvar_em, base + "_resolvida" + os.path.splitext(caminho)[1])
            t0 = time.time()
            macro.invoke((uno.systemPathToFileUrl(caminho), saida, json.dumps(op)), (), ())
            with open(saida, encoding="utf-8") as fh:
                print(fh.read())
            with open(os.path.splitext(saida)[0] + ".json", encoding="utf-8") as fh:
                r = json.load(fh)
            if not (r.get("status") == "otimo" and r.get("viavel")):
                codigo = 1
            print("(%.1f s; relatorio: %s)\n" % (time.time() - t0, saida))
    finally:
        try:
            if ctx is not None:
                ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx).terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()
        shutil.rmtree(perfil, ignore_errors=True)
    return codigo


if __name__ == "__main__":
    sys.exit(main())
