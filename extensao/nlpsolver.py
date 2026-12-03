# -*- coding: utf-8 -*-
"""
Solver NLP para LibreOffice - componente da extensao (Fase 2: sem janela).

Menu "Solver NLP" no Calc:
  * Resolver o modelo salvo   le o modelo do Solver gravado na planilha,
                              resolve com o Python externo (SciPy) e mostra
                              o resultado;
  * Mostrar o modelo salvo    so mostra como o modelo foi entendido.

O codigo de verdade esta em pythonpath/nlpsolver_lo (o LibreOffice poe a
pasta pythonpath no sys.path) e o programa externo em externo/.

Tambem funciona copiado para a pasta de macros Python do usuario (com as
pastas pythonpath e externo ao lado); ferramentas/rodar_headless.py usa esse
caminho para testar pela linha de comando.
"""

import json
import os
import traceback

import uno
import unohelper
from com.sun.star.beans import PropertyValue
from com.sun.star.task import XJobExecutor

NOME_IMPLEMENTACAO = "io.github.psrs2000.nlpsolver.Solver"
TITULO = "Solver NLP"


def _pv(nome, valor):
    p = PropertyValue()
    p.Name = nome
    p.Value = valor
    return p


def _nome_doc(doc):
    try:
        if doc.hasLocation():
            return uno.fileUrlToSystemPath(doc.getLocation())
        return doc.getTitle()
    except Exception:
        return "?"


def _e_planilha(doc):
    try:
        return doc is not None and doc.supportsService("com.sun.star.sheet.SpreadsheetDocument")
    except Exception:
        return False


def _mensagem(ctx, doc, titulo, texto, tipo="infobox"):
    try:
        janela = doc.getCurrentController().getFrame().getContainerWindow()
        tk = ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
        from com.sun.star.awt.MessageBoxType import INFOBOX, ERRORBOX, QUERYBOX, WARNINGBOX
        t = {"infobox": INFOBOX, "errorbox": ERRORBOX, "querybox": QUERYBOX, "warningbox": WARNINGBOX}[tipo]
        botoes = 2 if tipo == "querybox" else 1  # MessageBoxButtons: OK_CANCEL ou OK
        caixa = tk.createMessageBox(janela, t, botoes, titulo, texto)
        r = caixa.execute()
        caixa.dispose()
        return r
    except Exception:
        return 1


def _abrir_texto(ctx, caminho):
    try:
        desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
        desktop.loadComponentFromURL(uno.systemPathToFileUrl(caminho), "_blank", 0,
                                     (_pv("FilterName", "Text (encoded)"), _pv("FilterOptions", "UTF8")))
    except Exception:
        pass


class _Barra(object):
    """Barra de status do documento (se houver), para mostrar o progresso."""

    def __init__(self, doc):
        self.ind = None
        try:
            self.ind = doc.getCurrentController().getStatusIndicator()
            self.ind.start(TITULO + ": preparando", 100)
        except Exception:
            self.ind = None

    def __call__(self, msg):
        if self.ind is not None:
            texto = msg.get("texto") or ""
            if msg.get("f") is not None:
                texto = "iteracao %s, objetivo %.8g  %s" % (msg.get("iter"), msg["f"], texto)
            try:
                self.ind.setText(TITULO + ": " + texto)
                self.ind.setValue(int(msg.get("iter") or 0) % 100)
            except Exception:
                pass
        return False  # nunca pede para parar (a janela com o botao Parar vem na Fase 3)

    def fim(self):
        if self.ind is not None:
            try:
                self.ind.end()
            except Exception:
                pass


def resolver_interativo(ctx, doc):
    from nlpsolver_lo import sessao
    if not _e_planilha(doc):
        _mensagem(ctx, doc, TITULO, "Abra uma planilha do Calc com um modelo do Solver salvo.", "warningbox")
        return
    barra = _Barra(doc)
    try:
        r = sessao.resolver_documento(doc, {}, progresso=barra)
    finally:
        barra.fim()
    texto = sessao.resumo(r)
    try:
        caminho = sessao.gravar(r, _nome_doc(doc))
    except Exception:
        caminho = None
    tipo = "infobox" if r.get("status") == "otimo" and r.get("mantida") else "warningbox"
    if caminho:
        texto += "\n\nRelatorio completo: %s\n\nAbrir o relatorio completo agora?" % caminho
        if _mensagem(ctx, doc, TITULO + ": resultado", texto, "querybox") == 1:
            _abrir_texto(ctx, caminho)
    else:
        _mensagem(ctx, doc, TITULO + ": resultado", texto, tipo)


def mostrar_modelo(ctx, doc):
    from nlpsolver_lo.modelo import ErroModelo, ler_modelo
    if not _e_planilha(doc):
        _mensagem(ctx, doc, TITULO, "Abra uma planilha do Calc com um modelo do Solver salvo.", "warningbox")
        return
    try:
        m = ler_modelo(doc)
    except ErroModelo as e:
        _mensagem(ctx, doc, TITULO + ": modelo", str(e), "warningbox")
        return
    linhas = m.descrever()
    if len(linhas) > 40:
        linhas = linhas[:38] + ["  ... (%d linhas a mais)" % (len(linhas) - 38)]
    _mensagem(ctx, doc, TITULO + ": modelo salvo", "\n".join(linhas))


def automatico(url, saida, opcoes_json="{}"):
    """Linha de comando (ferramentas/rodar_headless.py): abre a planilha sem
    janela, resolve, grava o relatorio em 'saida' (.txt e .json) e, se pedido
    nas opcoes ("salvar_em"), salva a planilha resolvida em outro arquivo."""
    return _automatico(XSCRIPTCONTEXT.getComponentContext(), url, saida, opcoes_json)  # noqa: F821


def _automatico(ctx, url, saida, opcoes_json="{}"):
    from nlpsolver_lo import sessao
    opcoes = json.loads(opcoes_json or "{}")
    salvar_em = opcoes.pop("salvar_em", None)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    doc = desktop.loadComponentFromURL(url, "_blank", 0, (_pv("Hidden", True),))
    try:
        try:
            r = sessao.resolver_documento(doc, opcoes)
        except Exception:
            r = {"status": "erro", "mensagem": "erro inesperado", "traceback": traceback.format_exc()}
        sessao.gravar(r, uno.fileUrlToSystemPath(url), saida)
        if salvar_em:
            doc.storeToURL(uno.systemPathToFileUrl(os.path.abspath(salvar_em)), ())
    finally:
        doc.close(True)
    return saida


class Solver(unohelper.Base, XJobExecutor):
    """Componente chamado pelo menu da extensao (Addons.xcu)."""

    def __init__(self, ctx):
        self.ctx = ctx

    def trigger(self, arg):
        doc = None
        if arg.startswith("auto|"):
            # Uso automatizado (testes da extensao instalada): auto|<url>|<saida>|<opcoes json>
            _, url, saida, opcoes_json = arg.split("|", 3)
            _automatico(self.ctx, url, saida, opcoes_json)
            return
        try:
            desktop = self.ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", self.ctx)
            doc = desktop.getCurrentComponent()
            if arg == "modelo":
                mostrar_modelo(self.ctx, doc)
            else:
                resolver_interativo(self.ctx, doc)
        except Exception:
            _mensagem(self.ctx, doc, TITULO + ": erro", traceback.format_exc(), "errorbox")


# Pontos de entrada como macro (arquivo copiado para user/Scripts/python)
def resolver(*args):
    resolver_interativo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument())  # noqa: F821


def modelo(*args):
    mostrar_modelo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument())  # noqa: F821


g_exportedScripts = (resolver, modelo)

g_ImplementationHelper = unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(Solver, NOME_IMPLEMENTACAO, ("com.sun.star.task.Job",))
