# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Roda a medicao da Fase 1 sem abrir a janela do LibreOffice (para testes).

Sobe um LibreOffice invisivel com um perfil temporario, copia
extensao/medicao_fase1.py para a pasta de macros Python desse perfil e executa
a medicao DENTRO do LibreOffice (o mesmo codigo do menu da extensao). Com
--remoto, a medicao roda neste processo e fala com o LibreOffice pela ponte
UNO, so para comparar o custo da ponte.

Precisa de um Python que tenha o modulo "uno":
  Windows: "C:\\Program Files\\LibreOffice\\program\\python.exe" fase1\\rodar_headless.py planilha.ods
  Linux:   python3 fase1/rodar_headless.py planilha.ods

Os relatorios sao gravados ao lado de cada planilha (ou em --saida).
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import uno
from com.sun.star.beans import PropertyValue

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "extensao"))

MACRO = "vnd.sun.star.script:medicao_fase1.py$automatico?language=Python&location=user"


def pv(nome, valor):
    p = PropertyValue()
    p.Name = nome
    p.Value = valor
    return p


def achar_soffice(indicado):
    if indicado:
        return indicado
    pasta_uno = os.path.dirname(os.path.abspath(uno.__file__))
    for nome in ("soffice.exe", "soffice.bin", "soffice"):
        p = os.path.join(pasta_uno, nome)
        if os.path.isfile(p) and not nome.endswith(".bin"):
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("planilhas", nargs="+")
    ap.add_argument("--acao", choices=("tudo", "medir", "canal"), default="tudo")
    ap.add_argument("--remoto", action="store_true", help="medir pela ponte UNO, fora do LibreOffice")
    ap.add_argument("--soffice", help="caminho do soffice")
    ap.add_argument("--saida", help="pasta para os relatorios (padrao: ao lado da planilha)")
    ap.add_argument("--orcamento", type=float, default=6.0, help="segundos por modo de medicao (padrao 6)")
    args = ap.parse_args()

    soffice = achar_soffice(args.soffice)
    perfil = tempfile.mkdtemp(prefix="nlpsolver_perfil_")
    url_perfil = uno.systemPathToFileUrl(perfil)
    env_perfil = "-env:UserInstallation=" + url_perfil
    pasta_macros = os.path.join(perfil, "user", "Scripts", "python")
    os.makedirs(pasta_macros)
    shutil.copy(os.path.join(AQUI, "extensao", "medicao_fase1.py"), pasta_macros)

    porta = porta_livre()
    proc = subprocess.Popen([soffice, "--headless", "--invisible", "--norestore", "--nologo",
                             "--nodefault", env_perfil,
                             "--accept=socket,host=127.0.0.1,port=%d;urp;" % porta])
    try:
        ctx = conectar(porta)
        smgr = ctx.ServiceManager
        for planilha in args.planilhas:
            caminho = os.path.abspath(planilha)
            url = uno.systemPathToFileUrl(caminho)
            pasta = args.saida or os.path.dirname(caminho)
            os.makedirs(pasta, exist_ok=True)
            base = os.path.splitext(os.path.basename(caminho))[0]
            sufixo = "_remoto" if args.remoto else ""
            saida = os.path.join(pasta, base + sufixo + "_fase1_medicao.txt")
            t0 = time.time()
            if args.remoto:
                import medicao_fase1
                desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
                doc = desktop.loadComponentFromURL(url, "_blank", 0, (pv("Hidden", True),))
                try:
                    texto, _, _ = medicao_fase1.executar(ctx, doc, args.acao, saida=saida,
                                                        orcamento_s=args.orcamento,
                                                        modo_execucao="remoto (ponte UNO)")
                finally:
                    doc.close(True)
            else:
                fabrica = smgr.createInstanceWithContext(
                    "com.sun.star.script.provider.MasterScriptProviderFactory", ctx)
                macro = fabrica.createScriptProvider("").getScript(MACRO)
                macro.invoke((args.acao, url, saida, str(args.orcamento)), (), ())
                with open(saida, encoding="utf-8") as fh:
                    texto = fh.read()
            print(texto)
            print("(%.1f s; relatorio: %s)\n" % (time.time() - t0, saida))
    finally:
        try:
            desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
            desktop.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()
        shutil.rmtree(perfil, ignore_errors=True)


if __name__ == "__main__":
    main()
