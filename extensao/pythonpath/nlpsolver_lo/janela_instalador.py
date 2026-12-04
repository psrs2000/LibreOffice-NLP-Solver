# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Janelas da instalacao automatica do Python (ver instalador.py): a pergunta
("Posso baixar e instalar?") e o progresso, com Cancelar.

A instalacao roda numa thread (baixar nao pode travar o LibreOffice); a
janela e um dialogo modal que, como a do solve, recebe o controle por um
AsyncCallback e se atualiza umas 10 vezes por segundo ate a thread acabar.
"""

import time
import traceback

import unohelper
from com.sun.star.awt import XActionListener, XCallback

from . import instalador

NEGRITO = 150.0
LARGURA = 270
ALTURA = 92
ESCALA_BARRA = 1000


class _Acao(unohelper.Base, XActionListener):
    def __init__(self, fn):
        self.fn = fn

    def actionPerformed(self, evento):
        self.fn()

    def disposing(self, evento):
        pass


class _Chamada(unohelper.Base, XCallback):
    def __init__(self, fn):
        self.fn = fn

    def notify(self, dados):
        self.fn()


def _janela_pai(doc):
    try:
        return doc.getCurrentController().getFrame().getContainerWindow()
    except Exception:
        return None


def _caixa(ctx, doc, tipo, titulo, texto, sim_nao=False):
    """Caixa de mensagem; devolve True se a resposta foi Sim (ou OK)."""
    from com.sun.star.awt.MessageBoxType import ERRORBOX, INFOBOX, QUERYBOX, WARNINGBOX
    tk = ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
    t = {"info": INFOBOX, "erro": ERRORBOX, "pergunta": QUERYBOX, "aviso": WARNINGBOX}[tipo]
    botoes = (3 | 0x40000) if sim_nao else 1  # BUTTONS_YES_NO | DEFAULT_BUTTON_YES, ou BUTTONS_OK
    caixa = tk.createMessageBox(_janela_pai(doc), t, botoes, titulo, texto)
    r = caixa.execute()
    caixa.dispose()
    return r == 2 if sim_nao else r == 1  # MessageBoxResults.YES = 2, OK = 1


def texto_oferta():
    lista = instalador.pacotes()
    pasta = instalador.pasta_base()
    return (
        "O Solver NLP resolve os modelos com um Python que tenha o SciPy, e não encontrei "
        "nenhum que funcione neste computador.\n\n"
        "Posso baixar e instalar um, só para o Solver NLP?\n\n"
        "  •  Python %s (python.org), NumPy %s e SciPy %s (pypi.org): %s de download, uma vez só.\n"
        "  •  Vai para a pasta %s (ocupa uns 160 MB), sem precisar de administrador e sem mexer "
        "no resto do computador. Para desinstalar, basta apagar essa pasta.\n"
        "  •  Cada arquivo é conferido pela assinatura (SHA-256) antes de ser usado.\n"
        "  •  Leva de 1 a 3 minutos, conforme a internet. Depois o solve começa sozinho.\n\n"
        "Se preferir usar o seu próprio Python, responda Não. %s"
        % (instalador.PYTHON, instalador.NUMPY, instalador.SCIPY,
           instalador.mb(instalador.tamanho_total(lista)), pasta, instalador.instrucoes_manuais()))


def oferecer_e_instalar(ctx, doc):
    """Pergunta se pode instalar e, se puder, instala com a janela de
    progresso. Devolve True se o Python ficou instalado."""
    teste = instalador._teste()
    if "resposta" in teste:
        sim = teste["resposta"] == "sim"
    else:
        sim = _caixa(ctx, doc, "pergunta", "Solver NLP: instalar o Python?", texto_oferta(), sim_nao=True)
    if not sim:
        return False
    janela = JanelaInstalacao(ctx, doc)
    p = janela.executar()
    if p.resultado and not p.erro:
        return True
    if p.cancelado:
        _caixa(ctx, doc, "info", "Solver NLP", "Instalação cancelada; nada foi instalado.\n\n"
               + instalador.instrucoes_manuais())
    else:
        _caixa(ctx, doc, "erro", "Solver NLP: a instalação falhou",
               "Não consegui instalar o Python com SciPy:\n\n%s\n\nNada ficou instalado pela metade. "
               "Confira a conexão com a internet e tente de novo (clique em Resolver), ou instale "
               "a mão. %s" % (p.erro or "erro desconhecido", instalador.instrucoes_manuais()))
    return False


class JanelaInstalacao(object):
    def __init__(self, ctx, doc):
        self.ctx = ctx
        self.doc = doc
        self.toolkit = ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
        self.progresso = instalador.Progresso()
        self._visto = (None, None)
        self._criar()

    def _modelo(self, tipo, nome, x, y, w, h, **props):
        m = self.dm.createInstance("com.sun.star.awt.UnoControl%sModel" % tipo)
        m.Name = nome
        m.PositionX, m.PositionY, m.Width, m.Height = x, y, w, h
        for k, v in props.items():
            setattr(m, k, v)
        self.dm.insertByName(nome, m)
        return m

    def _criar(self):
        smgr = self.ctx.ServiceManager
        dm = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialogModel", self.ctx)
        dm.Width, dm.Height = LARGURA, ALTURA
        dm.Title = "Solver NLP: instalando o Python"
        dm.Moveable = True
        try:
            dm.Closeable = False
        except Exception:
            pass
        self.dm = dm
        L, A = LARGURA, ALTURA
        t = self._modelo("FixedText", "titulo", 8, 8, L - 16, 10,
                         Label="Instalando o Python %s com NumPy e SciPy" % instalador.PYTHON)
        t.FontWeight = NEGRITO
        self._modelo("FixedText", "etapa", 8, 22, L - 16, 10, Label="começando")
        self._modelo("ProgressBar", "barra", 8, 36, L - 16, 10,
                     ProgressValueMin=0, ProgressValueMax=ESCALA_BARRA, ProgressValue=0)
        self._modelo("FixedText", "pasta", 8, 50, L - 16, 18, MultiLine=True,
                     Label="Pasta: %s" % (instalador.pasta_python() or "?"))
        self._modelo("Button", "cancelar", L - 8 - 70, A - 8 - 15, 70, 15, Label="Cancelar")
        dlg = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialog", self.ctx)
        dlg.setModel(dm)
        dlg.getControl("cancelar").addActionListener(_Acao(self._cancelar))
        dlg.createPeer(self.toolkit, _janela_pai(self.doc))
        self.dlg = dlg

    def executar(self):
        chamada = self.ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.AsyncCallback", self.ctx)
        chamada.addCallback(_Chamada(self._trabalhar), None)
        self.dlg.execute()
        self.dlg.dispose()
        return self.progresso

    def _cancelar(self):
        if not self.progresso.cancelar:
            self.progresso.cancelar = True
            m = self.dm.getByName("cancelar")
            m.Label = "Cancelando..."
            m.Enabled = False

    def _eventos(self):
        try:
            self.toolkit.processEventsToIdle()
        except Exception:
            try:
                self.toolkit.reschedule()
            except Exception:
                pass

    def _mostrar(self):
        etapa, fracao = self.progresso.ler()
        barra = int(round(ESCALA_BARRA * fracao))
        if (etapa, barra) != self._visto:
            self._visto = (etapa, barra)
            self.dm.getByName("etapa").Label = etapa
            self.dm.getByName("barra").ProgressValue = barra

    def _trabalhar(self):
        p = self.progresso
        try:
            instalador.instalar_em_thread(p)
            while not p.fim:
                self._mostrar()
                self._eventos()
                time.sleep(0.05)
            self._mostrar()
            self._eventos()
        except Exception:
            p.erro = p.erro or traceback.format_exc()
            p.cancelar = True
        self.dlg.endDialog(0)
