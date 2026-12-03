# -*- coding: utf-8 -*-
"""
Teste da janela do solve num LibreOffice VISIVEL, numa tela virtual (Xvfb).
So para Linux; serve para conferir a janela sem ninguem clicar.

Abre uma copia da planilha, dispara "Resolver o modelo salvo" na thread
principal do LibreOffice (como o menu faz), tira fotos da tela durante o
solve e escolhe o botao final sozinho (variavel NLPSOLVER_TESTE_JANELA, ver
extensao/pythonpath/nlpsolver_lo/janela.py). No fim confere o objetivo na
planilha e mostra o relatorio.

Uso:
  python3 ferramentas/testar_janela.py planilha.ods --escolha manter
  python3 ferramentas/testar_janela.py planilha.xlsx --parar-apos 8 --escolha restaurar --fotos /tmp/fotos

Com --clique SEGUNDOS:X,Y (repetivel) o teste clica DE VERDADE com o mouse
(xdotool) na posicao X,Y da tela depois de tantos segundos, em vez de usar
os atalhos internos. Sem gerenciador de janelas, o dialogo fica no canto
superior esquerdo da tela.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import uno
import unohelper
from com.sun.star.awt import XCallback
from com.sun.star.beans import PropertyValue

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
from rodar_headless import achar_soffice, conectar, copiar_extensao, porta_livre  # noqa: E402

MACRO = "vnd.sun.star.script:nlpsolver.py$resolver?language=Python&location=user"
SERVICO = "service:io.github.psrs2000.nlpsolver.Solver?resolver"
CONFIG = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="ShowTipOfTheDay" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="FirstRun" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


def pv(nome, valor):
    p = PropertyValue()
    p.Name = nome
    p.Value = valor
    return p


class Disparo(unohelper.Base, XCallback):
    """Roda fn na thread principal do LibreOffice (via AsyncCallback)."""

    def __init__(self, fn):
        self.fn = fn
        self.feito = threading.Event()
        self.erro = None

    def notify(self, dados):
        try:
            self.fn()
        except Exception:
            self.erro = traceback.format_exc()
        finally:
            self.feito.set()


def ler_objetivo(doc, r):
    """Le a celula do objetivo (nome tirado da descricao do modelo no relatorio)."""
    for linha in r.get("modelo") or []:
        if linha.startswith("Objetivo:"):
            nome = linha.split()[2]  # ex.: $Racao.$B$28
            folha, celula = nome.rsplit(".", 1)
            folha = folha.lstrip("$").strip("'")
            return doc.Sheets.getByName(folha).getCellRangeByName(celula.replace("$", "")).getValue()
    return None


def fotografar(display, pasta, parar, intervalo):
    k = 0
    while not parar.is_set():
        caminho = os.path.join(pasta, "tela_%03d.png" % k)
        subprocess.run(["import", "-window", "root", "-display", display, caminho],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        k += 1
        parar.wait(intervalo)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("planilha")
    ap.add_argument("--escolha", choices=("manter", "restaurar", "fechar"),
                    help="botao final escolhido pelo atalho interno (sem --clique, padrao: manter)")
    ap.add_argument("--clique", action="append", default=[], metavar="SEGUNDOS:X,Y",
                    help="clique real do mouse (xdotool) na posicao X,Y depois de SEGUNDOS")
    ap.add_argument("--parar-apos", type=float, help="clicar em Parar depois de N segundos")
    ap.add_argument("--esperar", type=float, default=2.0, help="segundos na tela de resultado")
    ap.add_argument("--fotos", help="pasta para as fotos da tela")
    ap.add_argument("--intervalo", type=float, default=1.0, help="segundos entre fotos")
    ap.add_argument("--servico", action="store_true",
                    help="usar o menu da extensao JA INSTALADA (service:...) em vez da macro copiada")
    ap.add_argument("--ver", metavar="CELULA",
                    help="selecionar esta celula antes (ex.: HE10, para deixar graficos visiveis)")
    ap.add_argument("--display", default=":97")
    ap.add_argument("--soffice")
    args = ap.parse_args()

    teste = {"esperar": args.esperar}
    if args.escolha or not args.clique:
        teste["escolha"] = args.escolha or "manter"
    if args.parar_apos is not None:
        teste["parar_apos"] = args.parar_apos
    cliques = []
    for c in args.clique:
        seg, xy = c.split(":")
        x, y = xy.split(",")
        cliques.append((float(seg), int(x), int(y)))

    trabalho = tempfile.mkdtemp(prefix="nlpsolver_janela_")
    perfil = os.path.join(trabalho, "perfil")
    pasta_macros = os.path.join(perfil, "user", "Scripts", "python")
    os.makedirs(pasta_macros)
    with open(os.path.join(perfil, "user", "registrymodifications.xcu"), "w") as fh:
        fh.write(CONFIG)
    copiar_extensao(pasta_macros)
    copia = os.path.join(trabalho, os.path.basename(args.planilha))
    shutil.copy(args.planilha, copia)
    tmp = os.path.join(trabalho, "tmp")
    os.makedirs(tmp)

    xvfb = subprocess.Popen(["Xvfb", args.display, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    env = dict(os.environ, DISPLAY=args.display, SAL_USE_VCLPLUGIN="gen", TMPDIR=tmp,
               NLPSOLVER_TESTE_JANELA=json.dumps(teste))
    porta = porta_livre()
    proc = subprocess.Popen([achar_soffice(args.soffice), "--norestore", "--nologo", "--nodefault",
                             "-env:UserInstallation=" + uno.systemPathToFileUrl(perfil),
                             "--accept=socket,host=127.0.0.1,port=%d;urp;" % porta], env=env)
    parar_fotos = threading.Event()
    ctx = None
    try:
        ctx = conectar(porta)
        smgr = ctx.ServiceManager
        desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
        doc = desktop.loadComponentFromURL(uno.systemPathToFileUrl(copia), "_blank", 0, ())
        frame = doc.getCurrentController().getFrame()
        frame.getContainerWindow().setPosSize(0, 0, 1280, 800, 15)
        if args.ver:
            folha = doc.getCurrentController().getActiveSheet()
            doc.getCurrentController().select(folha.getCellRangeByName(args.ver))
        time.sleep(2.0)

        if args.fotos:
            os.makedirs(args.fotos, exist_ok=True)
            threading.Thread(target=fotografar, args=(args.display, args.fotos, parar_fotos, args.intervalo),
                             daemon=True).start()

        def clicar():
            t = time.time()
            for seg, x, y in sorted(cliques):
                time.sleep(max(0.0, t + seg - time.time()))
                subprocess.run(["xdotool", "mousemove", str(x), str(y), "click", "1"],
                               env=dict(os.environ, DISPLAY=args.display))
                print("clique em %d,%d aos %.1f s" % (x, y, time.time() - t))
        if cliques:
            threading.Thread(target=clicar, daemon=True).start()

        helper = smgr.createInstanceWithContext("com.sun.star.frame.DispatchHelper", ctx)
        url = SERVICO if args.servico else MACRO
        disparo = Disparo(lambda: helper.executeDispatch(frame, url, "", 0, ()))
        t0 = time.time()
        smgr.createInstanceWithContext("com.sun.star.awt.AsyncCallback", ctx).addCallback(disparo, None)
        if not disparo.feito.wait(1800):
            sys.exit("a janela nao terminou em 30 min")
        dt = time.time() - t0
        parar_fotos.set()
        if disparo.erro:
            print(disparo.erro)

        base = os.path.splitext(os.path.basename(copia))[0]
        rel = os.path.join(tmp, "nlpsolver", "solve_%s" % base)
        with open(rel + ".json", encoding="utf-8") as fh:
            r = json.load(fh)
        with open(rel + ".txt", encoding="utf-8") as fh:
            texto = fh.read()
        print(texto.split("\nPonto final")[0])
        print("Tempo da janela (do clique ate fechar): %.1f s" % dt)
        celula = ler_objetivo(doc, r)
        if celula is not None:
            print("Objetivo na planilha depois de fechar: %.10g  (decisao registrada: %s)"
                  % (celula, r.get("decisao")))
    finally:
        parar_fotos.set()
        try:
            if ctx is not None:
                d = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
                for c in list(d.getComponents()):
                    try:
                        c.close(True)
                    except Exception:
                        pass
                d.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()
        xvfb.terminate()
        shutil.rmtree(trabalho, ignore_errors=True)


if __name__ == "__main__":
    main()
