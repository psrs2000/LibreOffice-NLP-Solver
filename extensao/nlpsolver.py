# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Solver NLP para LibreOffice - componente da extensao.

No Calc, Ferramentas > Solver NLP... (Addons.xcu) chama trigger("definir"):
a janela para definir objetivo, variaveis, restricoes e metodo (como a do
Solver do Excel); grava o modelo na planilha e, se pedido, resolve com o
Python externo (SciPy) numa janela com progresso e botao Parar.

Sem item de menu, mas ainda aceitos pelo trigger (testes e macros):
  * "resolver"   le o modelo gravado e resolve direto (janela do solve);
  * "modelo"     so mostra como o modelo foi entendido.

O codigo de verdade esta em pythonpath/nlpsolver_lo (o LibreOffice poe a
pasta pythonpath no sys.path) e o programa externo em externo/.

Tambem funciona copiado para a pasta de macros Python do usuario (com as
pastas pythonpath e externo ao lado); ferramentas/rodar_headless.py usa esse
caminho para testar pela linha de comando.
"""

import json
import os
import time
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


def resolver_interativo(ctx, doc, extra=None):
    """Menu "Resolver o modelo salvo": janela com progresso, Parar (pausa,
    com Continuar) e a escolha final entre manter a solucao, restaurar os
    valores originais ou continuar a partir do ponto encontrado."""
    from nlpsolver_lo import instalador, sessao
    from nlpsolver_lo.canal import preparar_canal
    from nlpsolver_lo.janela import JanelaSolve
    if not _e_planilha(doc):
        _mensagem(ctx, doc, TITULO, "Abra uma planilha do Calc com um modelo do Solver salvo.", "warningbox")
        return
    t0 = time.perf_counter()
    preparar_canal()  # o Python externo abre enquanto a janela se monta
    nome = _nome_doc(doc)
    original = None
    rodada = 0
    ofereceu = False
    while True:
        solve = sessao.Solve(doc, {"manter": "perguntar"}, original=original)
        janela = JanelaSolve(ctx, doc, os.path.basename(nome), rodada=rodada)
        janela.fechar_sem_python = not ofereceu and instalador.disponivel()
        escolha = janela.executar(solve)
        r = solve.r
        if rodada:
            r["rodada"] = rodada + 1
        elif janela.t_inicio is not None:
            r["t_ate_janela"] = janela.t_inicio - t0
        r.update(extra or {})
        if r.get("status") == "sem_python" and janela.fechar_sem_python:
            # Sem Python com SciPy: oferece a instalacao automatica e, se der
            # certo, resolve de novo (uma vez so).
            from nlpsolver_lo.janela_instalador import oferecer_e_instalar
            ofereceu = True
            if oferecer_e_instalar(ctx, doc):
                extra = dict(extra or {}, python_instalado=True)
                preparar_canal()
                t0 = time.perf_counter()
                continue
        if escolha == "continuar" and r.get("mantida") and solve.av is not None and not janela.erro:
            # Fica com o ponto na planilha e resolve de novo a partir dele;
            # Restaurar, depois, ainda volta aos valores de antes do primeiro.
            original = solve.av.original()
            rodada += 1
            continue
        break
    if r.get("mantida"):
        # So "Manter a solucao" fica com o ponto; qualquer outro fim restaura.
        solve.decidir(escolha == "manter")
    if janela.erro:
        r.setdefault("traceback", janela.erro)
    try:
        caminho = sessao.gravar(r, nome)
    except Exception:
        caminho = None
    if caminho and janela.abrir_relatorio:
        _abrir_texto(ctx, caminho)


def definir_interativo(ctx, doc):
    """Menu "Definir o modelo...": janela do modelo; o botao Resolver grava
    o modelo e abre a janela do solve."""
    from nlpsolver_lo.editor import JanelaModelo
    if not _e_planilha(doc):
        _mensagem(ctx, doc, TITULO, "Abra uma planilha do Calc.", "warningbox")
        return
    janela = JanelaModelo(ctx, doc, ao_resolver=lambda: resolver_interativo(
        ctx, doc, extra={"t_gravar": janela.t_gravar, "nomes_gravados": janela.n_gravados}))
    janela.abrir()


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
            elif arg == "definir":
                definir_interativo(self.ctx, doc)
            else:
                resolver_interativo(self.ctx, doc)
        except Exception:
            _mensagem(self.ctx, doc, TITULO + ": erro", traceback.format_exc(), "errorbox")


# Pontos de entrada como macro (arquivo copiado para user/Scripts/python)
def resolver(*args):
    resolver_interativo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument())  # noqa: F821


def modelo(*args):
    mostrar_modelo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument())  # noqa: F821


def definir(*args):
    definir_interativo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument())  # noqa: F821


g_exportedScripts = (definir, resolver, modelo)

g_ImplementationHelper = unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(Solver, NOME_IMPLEMENTACAO, ("com.sun.star.task.Job",))
