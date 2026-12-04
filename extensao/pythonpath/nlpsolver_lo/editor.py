# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Janela do modelo: objetivo, celulas variaveis, restricoes, metodo e opcoes
(botao Opcoes...), como a janela de parametros do Solver do Excel. Grava
nos nomes ocultos da folha (modelo.gravar_texto), no formato que o Solver do
Excel e o do LibreOffice tambem leem.

E um dialogo modal. Os botoes "..." deixam escolher as celulas com o mouse
(XRangeSelection do Calc). Como um dialogo modal nao deixa mexer na
planilha, o botao fecha o dialogo (endExecute), o Calc mostra a selecao, e o
dialogo volta, com tudo como estava, quando o usuario solta o mouse.

Para testes automaticos (ferramentas/testar_janela.py), a variavel de
ambiente NLPSOLVER_TESTE_EDITOR pode trazer um JSON com uma lista de passos,
por exemplo {"passos": [["campo", "e_obj", "B28"], ["botao", "gravar"]]}, e
"marca": um arquivo criado quando a janela termina (a selecao com o mouse
fecha e reabre o dialogo, entao o fim do menu nao e o fim da janela).
"""

import json
import os
import time
import traceback

import unohelper
from com.sun.star.awt import XActionListener, XCallback, XItemListener
from com.sun.star.beans import PropertyValue
from com.sun.star.sheet import XRangeSelectionListener

from . import modelo as M

LARGURA = 300
ALTURA = 262

RELACOES = ("<=", "=", ">=", "inteiro", "binário", "todos diferentes")  # 1..6
METODOS = ("GRG Não Linear (SciPy SLSQP)", "LP Simplex (SciPy HiGHS)",
           "Evolutivo (SciPy evolução diferencial)")  # 1..3

# Janela de opcoes: (chave, rotulo, dica); None = titulo de grupo
CAMPOS_OPCOES = (
    (None, "Todos os métodos", None),
    ("tempo_max", "Tempo máximo (segundos):", "Vazio: sem limite. A pausa (Parar) não conta."),
    ("max_iter", "Iterações máximas:", "Vazio: sem limite. No Evolutivo, conta as gerações."),
    ("tol_restricoes", "Precisão das restrições:",
     "Quanto uma restrição pode passar do limite (relativo) e ainda contar como cumprida."),
    (None, "GRG Não Linear", None),
    ("partida_suave", "Partida suave (passos pequenos no começo)",
     "O GRG começa com passos de no máximo 30% da largura dos limites, para melhorar a partir do "
     "ponto atual em vez de saltar para longe: o objetivo sobe ao longo do solve. Na carteira de "
     "exemplo custou ~15% mais iterações partindo dos valores iniciais e empatou partindo de pontos bons."),
    ("multistart", "Multistart (o GRG parte de vários pontos; fica o melhor)",
     "Para modelos com mais de um ótimo local. O GRG roda primeiro do ponto atual e depois de pontos "
     "sorteados entre os limites (o melhor de cada região de uma amostra do tamanho da população). "
     "Precisa de limites nas variáveis (os de restrições lineares como soma = 1 valem). Usa a semente "
     "aleatória do grupo Evolutivo."),
    ("partidas", "Partidas do Multistart:",
     "Quantas vezes, no máximo, o GRG roda (a primeira do ponto atual). O tempo máximo vale para todas juntas."),
    (None, "Evolutivo", None),
    ("populacao", "Tamanho da população:", "Pontos testados por geração (5 a 100.000)."),
    ("semente", "Semente aleatória:", "0: um sorteio diferente a cada solve; outro número repete o solve."),
    ("tempo_sem_melhora", "Tempo máximo sem melhora (s):",
     "Para quando o melhor ponto não melhora por esse tempo. 0: não usa."),
    ("convergencia", "Convergência:", "Para quando a população fica parecida (0 a 1)."),
    ("polir", "Refinar com o GRG durante e no fim (inteiras fixas)",
     "Quando a evolução empaca, roda uma busca local curta com o GRG a partir do melhor ponto, e no "
     "fim refina o melhor ponto. Desmarque para modelos sem derivada (SE, PROCV, ARRED...)."),
    ("liga_desliga", "Modelo de liga/desliga (custo fixo, faixas)",
     "Variáveis podem parar exatamente no limite (zero de verdade) e o conserto das restrições "
     "lineares não religa as que estão no limite. Ajuda com custo fixo (SE) e faixas (PROCV); "
     "num modelo contínuo pode deixar o evolutivo mais lento."),
)
# Opcoes que sao caixas de marcar (as outras sao campos de texto)
CAIXAS = {"polir": "c_polir", "partida_suave": "c_suave", "liga_desliga": "c_liga",
          "multistart": "c_multi"}

TITULOS_SELECAO = {
    "e_obj": "Selecione a célula do objetivo",
    "e_var": "Selecione as células variáveis",
    "e_lhs": "Selecione as células da restrição",
    "e_rhs": "Selecione o lado direito da restrição",
}

# Mantem as janelas vivas enquanto o usuario seleciona celulas (entre um
# execute() e outro nada mais guarda referencia a elas).
_ABERTAS = set()


def _pv(nome, valor):
    p = PropertyValue()
    p.Name = nome
    p.Value = valor
    return p


class _Acao(unohelper.Base, XActionListener):
    def __init__(self, fn):
        self.fn = fn

    def actionPerformed(self, evento):
        try:
            self.fn()
        except Exception:
            traceback.print_exc()

    def disposing(self, evento):
        pass


class _Item(unohelper.Base, XItemListener):
    def __init__(self, fn):
        self.fn = fn

    def itemStateChanged(self, evento):
        try:
            self.fn()
        except Exception:
            traceback.print_exc()

    def disposing(self, evento):
        pass


class _Chamada(unohelper.Base, XCallback):
    def __init__(self, fn):
        self.fn = fn

    def notify(self, dados):
        self.fn()


class _OuvinteSelecao(unohelper.Base, XRangeSelectionListener):
    def __init__(self, fn):
        self.fn = fn

    def done(self, evento):
        self.fn(evento.RangeDescriptor)

    def aborted(self, evento):
        self.fn(None)

    def disposing(self, evento):
        pass


def _ler_teste():
    texto = os.environ.get("NLPSOLVER_TESTE_EDITOR")
    if not texto:
        return None
    try:
        return json.loads(texto)
    except ValueError:
        return None


class JanelaModelo(object):
    """Janela para definir o modelo. abrir() mostra a janela; no fim, se o
    usuario clicou em Resolver, chama ao_resolver() (o modelo ja foi gravado)."""

    def __init__(self, ctx, doc, ao_resolver=None):
        self.ctx = ctx
        self.doc = doc
        self.ao_resolver = ao_resolver
        self.toolkit = ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
        self.mt = M.ler_texto(doc)
        self.restricoes = list(self.mt.restricoes)
        self.opcoes = dict(self.mt.opcoes)
        self.resultado = None  # "resolver", "gravar" ou "cancelar"
        self.t_gravar = None
        self.n_gravados = None
        self._acao = None
        self._foco = None
        self._ouvinte = None
        self._teste = _ler_teste()
        self._criar()
        self._preencher()

    # -- construcao ------------------------------------------------------------------
    def _modelo(self, tipo, nome, x, y, w, h, **props):
        m = self.dm.createInstance("com.sun.star.awt.UnoControl%sModel" % tipo)
        m.Name = nome
        m.PositionX, m.PositionY, m.Width, m.Height = x, y, w, h
        for k, v in props.items():
            setattr(m, k, v)
        self.dm.insertByName(nome, m)
        return m

    def _rotulo(self, nome, x, y, w, texto):
        return self._modelo("FixedText", nome, x, y, w, 10, Label=texto)

    def _criar(self):
        smgr = self.ctx.ServiceManager
        dm = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialogModel", self.ctx)
        dm.Width, dm.Height = LARGURA, ALTURA
        dm.Title = "Solver NLP: modelo da folha %s" % self.mt.folha
        dm.Moveable = True
        self.dm = dm
        L = LARGURA
        xc = 82            # inicio dos campos
        wb = 18            # botao "..."
        wc = L - 8 - wb - 4 - xc

        y = 8
        self._rotulo("r_obj", 8, y + 2, 72, "Objetivo:")
        self._modelo("Edit", "e_obj", xc, y, wc, 13)
        self._modelo("Button", "s_obj", L - 8 - wb, y, wb, 13, Label="...",
                     HelpText="Escolher a célula com o mouse")
        y += 18
        self._rotulo("r_para", 8, y + 1, 72, "Para:")
        self._modelo("RadioButton", "o_max", xc, y, 50, 11, Label="Máximo")
        self._modelo("RadioButton", "o_min", xc + 52, y, 50, 11, Label="Mínimo")
        self._modelo("RadioButton", "o_val", xc + 104, y, 44, 11, Label="Valor de:")
        self._modelo("Edit", "e_val", xc + 150, y - 1, L - 8 - xc - 150, 13)
        y += 18
        self._rotulo("r_var", 8, y + 2, 72, "Células variáveis:")
        self._modelo("Edit", "e_var", xc, y, wc, 13)
        self._modelo("Button", "s_var", L - 8 - wb, y, wb, 13, Label="...",
                     HelpText="Escolher as células com o mouse")
        y += 22

        self._rotulo("r_restr", 8, y, 150, "Restrições:")
        y += 11
        self._modelo("ListBox", "l_restr", 8, y, L - 16, 66, Dropdown=False, MultiSelection=False)
        y += 70
        wl, wr = 112, 54
        self._rotulo("r_lhs", 8, y, wl, "Células")
        self._rotulo("r_rel", 8 + wl + wb + 6, y, wr, "Relação")
        x_rhs = 8 + wl + wb + 6 + wr + 4
        self._rotulo("r_rhs", x_rhs, y, L - 8 - x_rhs, "Valor (número ou células)")
        y += 10
        self._modelo("Edit", "e_lhs", 8, y, wl, 13)
        self._modelo("Button", "s_lhs", 8 + wl + 2, y, wb, 13, Label="...",
                     HelpText="Escolher as células com o mouse")
        self._modelo("ListBox", "l_rel", 8 + wl + wb + 6, y, wr, 13, Dropdown=True,
                     StringItemList=RELACOES, LineCount=6)
        self._modelo("Edit", "e_rhs", x_rhs, y, L - 8 - wb - 2 - x_rhs, 13)
        self._modelo("Button", "s_rhs", L - 8 - wb, y, wb, 13, Label="...",
                     HelpText="Escolher as células com o mouse")
        y += 17
        self._modelo("Button", "b_add", 8, y, 60, 14, Label="Adicionar")
        self._modelo("Button", "b_alt", 72, y, 60, 14, Label="Alterar")
        self._modelo("Button", "b_exc", 136, y, 60, 14, Label="Excluir")
        y += 22

        self._modelo("CheckBox", "c_neg", 8, y, L - 16, 10,
                     Label="Tornar não negativas as variáveis sem limite inferior")
        y += 16
        self._rotulo("r_met", 8, y + 2, 72, "Método:")
        self._modelo("ListBox", "l_met", xc, y, L - 8 - 50 - 4 - xc, 13, Dropdown=True,
                     StringItemList=METODOS, LineCount=3)
        self._modelo("Button", "b_opc", L - 8 - 50, y, 50, 13, Label="Opções...",
                     HelpText="Tempo máximo, iterações, precisão e opções do Evolutivo")
        y += 20
        self._modelo("FixedLine", "linha", 8, y, L - 16, 6)
        y += 9
        self._modelo("Button", "b_res", L - 8 - 54 - 4 - 64 - 4 - 50, y, 50, 15, Label="Resolver",
                     DefaultButton=True)
        self._modelo("Button", "b_grv", L - 8 - 54 - 4 - 64, y, 64, 15, Label="Gravar e fechar")
        self._modelo("Button", "b_can", L - 8 - 54, y, 54, 15, Label="Cancelar")

        dlg = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialog", self.ctx)
        dlg.setModel(dm)
        for campo in ("e_obj", "e_var", "e_lhs", "e_rhs"):
            dlg.getControl("s" + campo[1:]).addActionListener(_Acao(lambda c=campo: self._selecionar(c)))
        dlg.getControl("b_add").addActionListener(_Acao(self._adicionar))
        dlg.getControl("b_alt").addActionListener(_Acao(self._alterar))
        dlg.getControl("b_exc").addActionListener(_Acao(self._excluir))
        dlg.getControl("b_res").addActionListener(_Acao(lambda: self._concluir("resolver")))
        dlg.getControl("b_grv").addActionListener(_Acao(lambda: self._concluir("gravar")))
        dlg.getControl("b_can").addActionListener(_Acao(self._cancelar))
        dlg.getControl("b_opc").addActionListener(_Acao(self._abrir_opcoes))
        dlg.getControl("l_restr").addItemListener(_Item(self._escolheu_restricao))
        dlg.getControl("l_rel").addItemListener(_Item(self._atualizar))
        for nome in ("o_max", "o_min", "o_val"):
            dlg.getControl(nome).addItemListener(_Item(self._atualizar))
        pai = None
        try:
            pai = self.doc.getCurrentController().getFrame().getContainerWindow()
        except Exception:
            pass
        dlg.createPeer(self.toolkit, pai)
        self.dlg = dlg

    # -- valores dos controles ---------------------------------------------------------
    def _texto(self, nome):
        return self.dm.getByName(nome).Text.strip()

    def _por_texto(self, nome, texto):
        self.dm.getByName(nome).Text = texto

    def _sentido(self):
        if self.dm.getByName("o_val").State == 1:
            return 3
        if self.dm.getByName("o_min").State == 1:
            return 2
        return 1

    def _rel(self):
        sel = self.dlg.getControl("l_rel").getSelectedItemPos()
        return sel + 1 if sel >= 0 else 1

    def _selecionada(self):
        return self.dlg.getControl("l_restr").getSelectedItemPos()

    def _preencher(self):
        mt = self.mt
        self._por_texto("e_obj", mt.objetivo)
        self._por_texto("e_var", mt.variaveis)
        self._por_texto("e_val", mt.valor)
        self.dm.getByName({1: "o_max", 2: "o_min", 3: "o_val"}[mt.sentido]).State = 1
        self.dm.getByName("c_neg").State = 1 if mt.nao_negativo else 0
        self.dlg.getControl("l_met").selectItemPos(mt.motor - 1, True)
        self.dlg.getControl("l_rel").selectItemPos(0, True)
        self._lista()
        self._atualizar()

    def _lista(self, selecionar=-1):
        itens = tuple(M.descrever_restricao(*r) for r in self.restricoes)
        self.dm.getByName("l_restr").StringItemList = itens
        if 0 <= selecionar < len(itens):
            self.dlg.getControl("l_restr").selectItemPos(selecionar, True)

    def _ativar(self, nome, sim):
        self.dlg.getControl(nome).setEnable(bool(sim))

    def _atualizar(self):
        self._ativar("e_val", self._sentido() == 3)
        com_rhs = self._rel() in (1, 2, 3)
        self._ativar("e_rhs", com_rhs)
        self._ativar("s_rhs", com_rhs)
        sel = self._selecionada() >= 0
        self._ativar("b_alt", sel)
        self._ativar("b_exc", sel)

    def _coletar(self):
        mt = self.mt.copia()
        mt.objetivo = self._texto("e_obj")
        mt.sentido = self._sentido()
        mt.valor = self._texto("e_val")
        mt.variaveis = self._texto("e_var")
        mt.nao_negativo = self.dm.getByName("c_neg").State == 1
        pos = self.dlg.getControl("l_met").getSelectedItemPos()
        mt.motor = pos + 1 if pos >= 0 else 1
        mt.restricoes = list(self.restricoes)
        mt.opcoes = dict(self.opcoes)
        return mt

    def _aviso(self, texto, titulo="Solver NLP: modelo"):
        try:
            from com.sun.star.awt.MessageBoxType import WARNINGBOX
            caixa = self.toolkit.createMessageBox(self.dlg.getPeer(), WARNINGBOX, 1, titulo, texto)
            caixa.execute()
            caixa.dispose()
        except Exception:
            traceback.print_exc()

    # -- restricoes --------------------------------------------------------------------
    def _restricao_dos_campos(self):
        """Le e confere a restricao dos campos; devolve (lhs, rel, rhs) ou None."""
        lhs, rel, rhs = self._texto("e_lhs"), self._rel(), self._texto("e_rhs")
        if not lhs:
            self._aviso("Escolha as células da restrição.")
            return None
        if rel in (4, 5, 6):
            rhs = ""
        elif not rhs:
            self._aviso("Digite o valor da restrição: um número ou células.")
            return None
        teste = self._coletar()
        teste.restricoes = [(lhs, rel, rhs)]
        teste.objetivo, teste.sentido = "", 1
        novo, erros = M.conferir_texto(self.doc, teste)
        erros = [e.replace("Restrição 1", "Restrição") for e in erros if e.startswith("Restrição 1")]
        if erros:
            self._aviso("\n".join(erros))
            return None
        return novo.restricoes[0]

    def _limpar_campos(self):
        self._por_texto("e_lhs", "")
        self._por_texto("e_rhs", "")

    def _adicionar(self):
        r = self._restricao_dos_campos()
        if r is None:
            return
        self.restricoes.append(r)
        self._lista()
        self._limpar_campos()
        self._atualizar()

    def _alterar(self):
        k = self._selecionada()
        if k < 0:
            return
        r = self._restricao_dos_campos()
        if r is None:
            return
        self.restricoes[k] = r
        self._lista(k)
        self._atualizar()

    def _excluir(self):
        k = self._selecionada()
        if k < 0:
            return
        del self.restricoes[k]
        self._lista(min(k, len(self.restricoes) - 1))
        if not self.restricoes:
            self._limpar_campos()
        self._escolheu_restricao()

    def _escolheu_restricao(self):
        k = self._selecionada()
        if 0 <= k < len(self.restricoes):
            lhs, rel, rhs = self.restricoes[k]
            self._por_texto("e_lhs", lhs)
            self._por_texto("e_rhs", rhs)
            self.dlg.getControl("l_rel").selectItemPos(rel - 1, True)
        self._atualizar()

    # -- fim ---------------------------------------------------------------------------
    def _concluir(self, como):
        novo, erros = M.conferir_texto(self.doc, self._coletar())
        if erros:
            self._aviso("O modelo tem problemas:\n\n" + "\n".join(erros))
            return
        if self._pendente() and not self._avisar_pendente():
            return
        t = time.perf_counter()
        self.n_gravados = M.gravar_texto(self.doc, novo)
        self.t_gravar = time.perf_counter() - t
        self.mt = novo
        self._acao = como
        self.dlg.endExecute()

    def _pendente(self):
        """Ha nos campos uma restricao que nao esta na lista (digitada e nao
        adicionada, ou alterada sem clicar em Alterar)?"""
        lhs = self._texto("e_lhs")
        if not lhs:
            return False
        rel = self._rel()
        rhs = "" if rel in (4, 5, 6) else self._texto("e_rhs")
        return (lhs, rel, rhs) not in [(a, r, "" if r in (4, 5, 6) else b) for a, r, b in self.restricoes]

    def _avisar_pendente(self):
        """Ha uma restricao digitada que nao foi adicionada: pergunta."""
        try:
            from com.sun.star.awt.MessageBoxType import QUERYBOX
            caixa = self.toolkit.createMessageBox(
                self.dlg.getPeer(), QUERYBOX, 2, "Solver NLP: modelo",
                "Há uma restrição digitada que não foi adicionada à lista (%s).\n\n"
                "OK: continuar sem ela.  Cancelar: voltar à janela." % self._texto("e_lhs"))
            r = caixa.execute()
            caixa.dispose()
            return r == 1
        except Exception:
            return True

    def _cancelar(self):
        self._acao = "cancelar"
        self.dlg.endExecute()

    def _abrir_opcoes(self, teste=None):
        novas = JanelaOpcoes(self.ctx, self.toolkit, self.dlg.getPeer(), self.opcoes).executar(teste)
        if novas is not None:
            self.opcoes = novas

    # -- execucao ----------------------------------------------------------------------
    def abrir(self):
        _ABERTAS.add(self)
        try:
            # O Python externo vai abrindo enquanto o usuario define o modelo:
            # quando ele clicar em Resolver, ja esta pronto.
            from .canal import preparar_canal
            preparar_canal()
        except Exception:
            traceback.print_exc()
        self._ciclo()

    def _ciclo(self):
        try:
            self._acao = None
            if self._teste:
                self._agendar(self._rodar_teste)
            if self._foco:
                try:
                    self.dlg.getControl(self._foco).setFocus()
                except Exception:
                    pass
            self.dlg.execute()
            acao = self._acao
            if isinstance(acao, tuple) and acao[0] == "selecionar":
                self._iniciar_selecao(acao[1])
                return
            self._terminar(acao or "cancelar")
        except Exception:
            self._terminar("erro")
            raise

    def _terminar(self, como):
        self.resultado = como
        _ABERTAS.discard(self)
        try:
            self.dlg.dispose()
        except Exception:
            pass
        try:
            if como == "resolver" and self.ao_resolver is not None:
                self.ao_resolver()
        finally:
            if self._teste and self._teste.get("marca"):
                with open(self._teste["marca"], "w") as fh:
                    fh.write(como)

    def _agendar(self, fn):
        chamada = self.ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.AsyncCallback", self.ctx)
        chamada.addCallback(_Chamada(fn), None)

    # -- selecao de celulas com o mouse ------------------------------------------------
    def _selecionar(self, campo):
        self._acao = ("selecionar", campo)
        self.dlg.endExecute()

    def _iniciar_selecao(self, campo):
        ctrl = self.doc.getCurrentController()

        def terminou(descritor):
            self._agendar(lambda: self._voltar(ctrl, campo, descritor))

        self._ouvinte = _OuvinteSelecao(terminou)
        ctrl.addRangeSelectionListener(self._ouvinte)
        ctrl.startRangeSelection((
            _pv("Title", TITULOS_SELECAO[campo]),
            _pv("InitialValue", self._texto(campo)),
            _pv("CloseOnMouseRelease", True),
            _pv("SingleCellMode", campo == "e_obj"),
        ))

    def _voltar(self, ctrl, campo, descritor):
        try:
            ctrl.removeRangeSelectionListener(self._ouvinte)
        except Exception:
            pass
        self._ouvinte = None
        if descritor:
            self._por_texto(campo, descritor)
        self._foco = campo
        self._atualizar()
        try:
            self._ciclo()
        except Exception:
            traceback.print_exc()

    # -- testes automaticos ------------------------------------------------------------
    def _rodar_teste(self):
        """Executa os passos de NLPSOLVER_TESTE_EDITOR (so em testes)."""
        passos = self._teste.get("passos", [])
        while passos:
            passo = passos.pop(0)
            tipo = passo[0]
            if tipo == "campo":
                self._por_texto(passo[1], passo[2])
            elif tipo == "sentido":
                self.dm.getByName({1: "o_max", 2: "o_min", 3: "o_val"}[passo[1]]).State = 1
            elif tipo == "relacao":
                self.dlg.getControl("l_rel").selectItemPos(passo[1] - 1, True)
            elif tipo == "metodo":
                self.dlg.getControl("l_met").selectItemPos(passo[1] - 1, True)
            elif tipo == "restricao":
                self.dlg.getControl("l_restr").selectItemPos(passo[1], True)
                self._escolheu_restricao()
            elif tipo == "botao":
                {"add": self._adicionar, "alt": self._alterar, "exc": self._excluir,
                 "resolver": lambda: self._concluir("resolver"), "gravar": lambda: self._concluir("gravar"),
                 "cancelar": self._cancelar}[passo[1]]()
            elif tipo == "selecionar":
                self._selecionar(passo[1])
                return
            elif tipo == "opcoes":
                # ["opcoes", {"tempo_max": "20", ...}, "ok" | "cancelar" | "padroes"]
                self._abrir_opcoes(passo[1:])
            elif tipo == "pausa":
                return  # o resto continua na proxima vez que a janela abrir
            self._atualizar()


class JanelaOpcoes(object):
    """Opcoes do solve (as do Solver do Excel). executar() devolve as opcoes
    (chave -> texto, ou bool para as caixas de marcar) ou None se cancelou."""

    LARGURA = 250

    def __init__(self, ctx, toolkit, pai, opcoes):
        self.ctx = ctx
        self.toolkit = toolkit
        self.pai = pai
        self.opcoes = dict(opcoes)
        self.resultado = None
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
        self.dm = dm
        L = self.LARGURA
        dm.Title = "Solver NLP: opções"
        dm.Moveable = True
        y = 6
        for chave, rotulo, dica in CAMPOS_OPCOES:
            if chave is None:
                self._modelo("FixedLine", "g_%d" % y, 6, y, L - 12, 10, Label=rotulo)
                y += 13
                continue
            if chave in CAIXAS:
                self._modelo("CheckBox", CAIXAS[chave], 14, y + 1, L - 22, 10, Label=rotulo, HelpText=dica,
                             State=1 if self.opcoes.get(chave, True) else 0)
                y += 16
                continue
            self._modelo("FixedText", "r_" + chave, 14, y + 2, 140, 10, Label=rotulo, HelpText=dica)
            self._modelo("Edit", "e_" + chave, 156, y, L - 8 - 156, 13, HelpText=dica,
                         Text=str(self.opcoes.get(chave, "")))
            y += 16
        self._modelo("FixedText", "nota", 8, y, L - 16, 20, MultiLine=True,
                     Label="Tempo e iterações vazios: sem limite. Passe o mouse sobre cada opção "
                           "para ver o que ela faz.")
        y += 24
        self._modelo("FixedLine", "linha", 6, y, L - 12, 6)
        y += 9
        self._modelo("Button", "b_pad", 8, y, 54, 15, Label="Padrões")
        self._modelo("Button", "b_ok", L - 8 - 54 - 4 - 44, y, 44, 15, Label="OK", DefaultButton=True)
        self._modelo("Button", "b_can", L - 8 - 54, y, 54, 15, Label="Cancelar")
        dm.Width, dm.Height = L, y + 15 + 8
        dlg = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialog", self.ctx)
        dlg.setModel(dm)
        dlg.getControl("b_pad").addActionListener(_Acao(self._padroes))
        dlg.getControl("b_ok").addActionListener(_Acao(self._ok))
        dlg.getControl("b_can").addActionListener(_Acao(self._cancelar))
        dlg.createPeer(self.toolkit, self.pai)
        self.dlg = dlg

    def _coletar(self):
        op = dict(self.opcoes)
        for chave, _, _ in CAMPOS_OPCOES:
            if chave in CAIXAS:
                op[chave] = self.dm.getByName(CAIXAS[chave]).State == 1
            elif chave is not None:
                op[chave] = self.dm.getByName("e_" + chave).Text.strip()
        return op

    def _padroes(self):
        for chave, valor in M.opcoes_padrao().items():
            if chave in CAIXAS:
                self.dm.getByName(CAIXAS[chave]).State = 1 if valor else 0
            else:
                self.dm.getByName("e_" + chave).Text = valor

    def _ok(self):
        op = self._coletar()
        _, erros = M.conferir_opcoes(op)
        if erros:
            try:
                from com.sun.star.awt.MessageBoxType import WARNINGBOX
                caixa = self.toolkit.createMessageBox(self.dlg.getPeer(), WARNINGBOX, 1,
                                                      "Solver NLP: opções", "\n".join(erros))
                caixa.execute()
                caixa.dispose()
            except Exception:
                traceback.print_exc()
            return
        self.resultado = op
        self.dlg.endExecute()

    def _cancelar(self):
        self.resultado = None
        self.dlg.endExecute()

    def executar(self, teste=None):
        if teste:
            # Testes: preenche os campos e "clica" sem mostrar a janela.
            valores = teste[0] if teste else {}
            for chave, valor in (valores or {}).items():
                if chave in CAIXAS:
                    self.dm.getByName(CAIXAS[chave]).State = 1 if valor else 0
                else:
                    self.dm.getByName("e_" + chave).Text = str(valor)
            botao = teste[1] if len(teste) > 1 else "ok"
            if botao == "padroes":
                self._padroes()
                botao = "ok"
            if botao == "ok":
                op = self._coletar()
                self.resultado = op if not M.conferir_opcoes(op)[1] else None
        else:
            self.dlg.execute()
        try:
            self.dlg.dispose()
        except Exception:
            pass
        return self.resultado
