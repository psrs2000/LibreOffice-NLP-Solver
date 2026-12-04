# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Janela do solve: progresso durante o solve, botao Parar (que PAUSA: a
planilha mostra o ultimo ponto e o usuario escolhe entre Continuar e
Encerrar) e, no fim, a escolha entre manter a solucao, restaurar os valores
originais ou, se o solve nao terminou, continuar a partir do ponto achado.

A janela e um dialogo modal e o solve roda DENTRO dele: um AsyncCallback
dispara o trabalho assim que o dialogo entra no seu laco de eventos, e o
solve devolve o controle a interface umas 10 vezes por segundo (pulso), para
a janela se redesenhar e o botao Parar funcionar. Assim tudo acontece na
thread principal do LibreOffice, como a Fase 1 mediu.

Para testes automaticos (ferramentas/testar_janela.py), a variavel de
ambiente NLPSOLVER_TESTE_JANELA pode trazer um JSON como
{"parar_apos": 5, "pausa_esperar": 2, "pausa_escolha": "continuar",
 "esperar": 3, "escolha": "restaurar"}: clica em Parar depois de 5 s, fica
2 s na pausa e clica em Continuar (ou "parar" = Encerrar, o padrao), espera
3 s na tela de resultado e clica no botao escolhido. Cada valor pode ser uma
lista, um por rodada (depois de "continuar" na tela de resultado).
"""

import json
import os
import time
import traceback

import unohelper
from com.sun.star.awt import XActionListener, XCallback

from .sessao import STATUS, _milhar, _num, resumo

NEGRITO = 150.0  # com.sun.star.awt.FontWeight.BOLD

# A janela so pode gastar uma fracao pequena do tempo do solve atualizando a
# tela: depois de cada atualizacao que levou d segundos, a proxima so vem
# depois de max(INTERVALO_MIN, d / FRACAO_JANELA). Numa planilha leve isso da
# ~10 atualizacoes por segundo; se a atualizacao ficar cara, ela fica rara.
# (Graficos que dependem das variaveis eram o caso classico: o LibreOffice
# os redesenhava a cada atualizacao, ~0,3-0,4 s cada. Agora o Avaliador
# trava os graficos durante o solve.)
INTERVALO_MIN = 0.1
FRACAO_JANELA = 0.05
LARGURA = 300
ALTURA = 196

CONTROLES_PROGRESSO = ("titulo", "r_etapa", "v_etapa", "r_ini", "v_ini", "r_iter", "v_iter", "r_obj", "v_obj",
                       "r_aval", "v_aval", "r_tempo", "v_tempo", "dica", "parar", "seguir")
CONTROLES_RESULTADO = ("status", "resumo", "relatorio", "manter", "restaurar", "continuar", "fechar")
CODIGOS = {"fechar": 0, "manter": 1, "restaurar": 2, "continuar": 3}

DICA = ("Parar pausa o solve e mostra na planilha o último ponto encontrado; aí você escolhe "
        "entre continuar de onde parou e encerrar. No fim você escolhe se mantém a solução ou "
        "volta aos valores originais.")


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


class _Chamada(unohelper.Base, XCallback):
    def __init__(self, fn):
        self.fn = fn

    def notify(self, dados):
        self.fn()


def _relogio(s):
    s = int(s)
    return "%d:%02d" % (s // 60, s % 60)


def _ler_teste(rodada=0):
    """Opcoes de teste desta rodada (um valor em lista vale por rodada)."""
    texto = os.environ.get("NLPSOLVER_TESTE_JANELA")
    if not texto:
        return None
    try:
        teste = json.loads(texto)
    except ValueError:
        return None
    for k, v in list(teste.items()):
        if isinstance(v, list):
            if not v:
                del teste[k]
            else:
                teste[k] = v[min(rodada, len(v) - 1)]
        if teste.get(k) is None:
            teste.pop(k, None)
    return teste


class JanelaSolve(object):
    """Acompanha um sessao.Solve (implementa a interface sessao.Observador)."""

    def __init__(self, ctx, doc, nome_planilha="", rodada=0):
        self.ctx = ctx
        self.doc = doc
        self.nome = nome_planilha
        self.toolkit = ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
        self.parar = False
        self._pausa = False        # Parar clicado: pausar no proximo pulso
        self._pausado = False      # dentro da pausa, esperando a decisao
        self._decisao = None
        self._t_pausa = 0.0        # tempo pausado (fora do relogio)
        self.escolha = None
        self.abrir_relatorio = False
        self.erro = None
        self.solve = None
        self.t_inicio = None  # quando a janela comecou a trabalhar (perf_counter)
        # Sem Python com SciPy e com instalacao automatica possivel, a janela
        # fecha sem a tela de resultado: quem chamou oferece a instalacao.
        self.fechar_sem_python = False
        self._t0 = time.perf_counter()
        self._iter = None
        self._f = None
        self._textos = {}
        self._metodo_eventos = None
        self._proximo_eventos = 0.0
        self._est = {"chamadas": 0, "t_total": 0.0, "t_max": 0.0}
        self._botoes = ()
        self._teste = _ler_teste(rodada)
        self._teste_pausou = False
        self._criar()

    # -- construcao ------------------------------------------------------------------
    def _modelo(self, tipo, nome, x, y, w, h, **props):
        m = self.dm.createInstance("com.sun.star.awt.UnoControl%sModel" % tipo)
        m.Name = nome
        m.PositionX, m.PositionY, m.Width, m.Height = x, y, w, h
        for k, v in props.items():
            setattr(m, k, v)
        self.dm.insertByName(nome, m)
        return m

    def _rotulo(self, nome, x, y, w, h, texto, negrito=False, multi=False):
        m = self._modelo("FixedText", nome, x, y, w, h, Label=texto, MultiLine=multi)
        if negrito:
            m.FontWeight = NEGRITO
        return m

    def _criar(self):
        smgr = self.ctx.ServiceManager
        dm = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialogModel", self.ctx)
        dm.Width, dm.Height = LARGURA, ALTURA
        dm.Title = "Solver NLP"
        dm.Moveable = True
        try:
            dm.Closeable = False  # sem o X: o fim e sempre por um botao
        except Exception:
            pass
        self.dm = dm
        L, A = LARGURA, ALTURA

        # Tela de progresso
        self._rotulo("titulo", 8, 8, L - 16, 10, "Resolvendo %s" % (self.nome or "a planilha"), negrito=True)
        y = 26
        for nome, texto in (("etapa", "Etapa:"), ("ini", "Objetivo inicial:"), ("iter", "Iteração:"),
                            ("obj", "Objetivo:"), ("aval", "Avaliações da planilha:"), ("tempo", "Tempo:")):
            self._rotulo("r_" + nome, 8, y, 92, 10, texto)
            self._rotulo("v_" + nome, 102, y, L - 110, 10, "-")
            y += 13
        self._rotulo("dica", 8, y + 6, L - 16, 40, DICA, multi=True)
        self._modelo("Button", "parar", L - 8 - 70, A - 8 - 15, 70, 15, Label="Parar")
        self._modelo("Button", "seguir", L - 8 - 70 - 6 - 70, A - 8 - 15, 70, 15, Label="Continuar")

        # Tela de resultado (escondida ate o fim)
        self._rotulo("status", 8, 8, L - 16, 10, "", negrito=True)
        self._rotulo("resumo", 8, 24, L - 16, A - 24 - 46, "", multi=True)
        self._modelo("CheckBox", "relatorio", 8, A - 8 - 15 - 16, L - 16, 10,
                     Label="Abrir o relatório completo depois de fechar", State=0)
        self._modelo("Button", "manter", L - 8 - 84, A - 8 - 15, 84, 15, Label="Manter a solução")
        self._modelo("Button", "restaurar", L - 8 - 84 - 6 - 120, A - 8 - 15, 120, 15,
                     Label="Restaurar os valores originais")
        self._modelo("Button", "continuar", 8, A - 8 - 15, 60, 15, Label="Continuar",
                     HelpText="Resolve de novo a partir do ponto encontrado "
                              "(Restaurar continua voltando aos valores de antes do primeiro solve)")
        self._modelo("Button", "fechar", L - 8 - 70, A - 8 - 15, 70, 15, Label="Fechar")

        dlg = smgr.createInstanceWithContext("com.sun.star.awt.UnoControlDialog", self.ctx)
        dlg.setModel(dm)
        dlg.getControl("parar").addActionListener(_Acao(self._clicou_parar))
        dlg.getControl("seguir").addActionListener(_Acao(lambda: self._decidir("continuar")))
        for nome in ("manter", "restaurar", "continuar", "fechar"):
            dlg.getControl(nome).addActionListener(_Acao(lambda nome=nome: self._escolher(nome)))
        pai = None
        try:
            pai = self.doc.getCurrentController().getFrame().getContainerWindow()
        except Exception:
            pass
        dlg.createPeer(self.toolkit, pai)
        for nome in CONTROLES_RESULTADO + ("seguir",):
            dlg.getControl(nome).setVisible(False)
        self.dlg = dlg

    # -- execucao ----------------------------------------------------------------------
    def executar(self, solve):
        """Mostra a janela, roda o solve dentro dela e devolve a escolha do
        usuario: "manter", "restaurar", "continuar" ou "fechar"."""
        self.solve = solve
        chamada = self.ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.AsyncCallback", self.ctx)
        chamada.addCallback(_Chamada(self._trabalhar), None)
        self.dlg.execute()
        try:
            self.abrir_relatorio = self.dm.getByName("relatorio").State == 1
        except Exception:
            pass
        self.dlg.dispose()
        return self.escolha

    def _trabalhar(self):
        self._t0 = self.t_inicio = time.perf_counter()
        self._eventos(forcar=True)
        try:
            self.solve.executar(self)
        except Exception:
            self.erro = traceback.format_exc()
        if self.fechar_sem_python and not self.erro and self.solve.r.get("status") == "sem_python":
            self.dlg.endDialog(0)
            return
        try:
            est = dict(self._est, metodo=self._metodo_eventos)
            self.solve.r["janela"] = est
        except Exception:
            pass
        try:
            self._mostrar_resultado()
        except Exception:
            self.erro = (self.erro or "") + traceback.format_exc()
            self.dlg.endDialog(0)
            return
        self._teste_escolher()

    # -- interface sessao.Observador --------------------------------------------------
    def etapa(self, texto):
        self._texto("v_etapa", texto)
        self._eventos(forcar=True)

    def progresso(self, msg):
        if msg.get("iter") is not None:
            self._iter = msg["iter"]
        if msg.get("f") is not None:
            self._f = msg["f"]
        if msg.get("texto") and not (self.parar or self._pausa):
            self._texto("v_etapa", "resolvendo: %s" % msg["texto"])
        return False

    def pulso(self, n_aval):
        if self.solve is not None:
            self._texto("v_ini", _num(self.solve.r.get("objetivo_inicial")))
        self._texto("v_iter", "-" if self._iter is None else str(self._iter))
        self._texto("v_obj", _num(self._f))
        self._texto("v_aval", _milhar(n_aval))
        self._texto("v_tempo", _relogio(time.perf_counter() - self._t0 - self._t_pausa))
        if self._teste and not (self.parar or self._pausa or self._teste_pausou) and \
                "parar_apos" in self._teste and \
                time.perf_counter() - self._t0 - self._t_pausa > float(self._teste["parar_apos"]):
            self._teste_pausou = True
            self._clicou_parar()
        self._eventos()

    def deve_parar(self):
        return self.parar

    def pausa_pedida(self):
        return self._pausa

    def esperar_decisao(self, info):
        """O solve esta pausado (o Python externo espera a resposta) e a
        planilha mostra o ultimo ponto. Espera Continuar ou Encerrar."""
        t = time.perf_counter()
        self._pausado = True
        self._decisao = None
        f = info.get("f") if info else None
        if f is not None:
            self._f = f
        if info and info.get("mostrando"):
            onde = "A planilha mostra o último ponto encontrado"
            if f is not None:
                onde += " (objetivo %s)" % _num(f)
        else:
            onde = "A planilha mostra o ponto que estava sendo avaliado"
        self._texto("v_etapa", "pausado")
        self._texto("v_obj", _num(self._f))
        self._texto("dica", onde + ". Continuar segue de onde parou, sem perder nada do que o "
                    "método já fez; Encerrar termina o solve com o último ponto.")
        m = self.dm.getByName("parar")
        m.Label = "Encerrar"
        m.Enabled = True
        self.dlg.getControl("seguir").setVisible(True)
        self.dm.getByName("seguir").DefaultButton = True
        try:
            self.dlg.getControl("seguir").setFocus()
        except Exception:
            pass
        self.dm.Title = "Solver NLP: pausado"
        self._eventos(forcar=True)
        fim_teste = None
        if self._teste and "parar_apos" in self._teste:
            fim_teste = t + float(self._teste.get("pausa_esperar", 1))
        while self._decisao is None:
            self._processar()
            time.sleep(0.03)
            if fim_teste is not None and time.perf_counter() > fim_teste:
                self._decidir(self._teste.get("pausa_escolha", "parar"))
        decisao = self._decisao
        self._pausado = False
        self._pausa = False
        self.dlg.getControl("seguir").setVisible(False)
        self.dm.Title = "Solver NLP"
        self._texto("dica", DICA)
        m = self.dm.getByName("parar")
        if decisao == "continuar":
            m.Label = "Parar"
            m.Enabled = True
            self._texto("v_etapa", "resolvendo (continuando)")
        else:
            self.parar = True
            m.Label = "Parando..."
            m.Enabled = False
            self._texto("v_etapa", "encerrando (terminando o passo atual)")
        self._eventos(forcar=True)
        self._t_pausa += time.perf_counter() - t
        return decisao

    # -- detalhes ------------------------------------------------------------------------
    def _texto(self, nome, texto):
        if self._textos.get(nome) != texto:
            self._textos[nome] = texto
            self.dm.getByName(nome).Label = texto

    def _eventos(self, forcar=False):
        """Deixa a interface processar o que estiver pendente (desenhar, cliques).

        processEventsToIdle redesenha a janela; reschedule (o "DoEvents" do
        Basic) so trata a fila e nao redesenha no Linux, por isso fica de
        reserva. O tempo gasto aqui e medido e limitado (FRACAO_JANELA)."""
        t = time.perf_counter()
        if not forcar and t < self._proximo_eventos:
            return
        self._processar()
        fim = time.perf_counter()
        d = fim - t
        est = self._est
        est["chamadas"] += 1
        est["t_total"] += d
        est["t_max"] = max(est["t_max"], d)
        if len(est.setdefault("primeiras_ms", [])) < 20:
            est["primeiras_ms"].append(round(1000 * d, 1))
        self._proximo_eventos = fim + max(INTERVALO_MIN, d / FRACAO_JANELA)

    def _processar(self):
        tk = self.toolkit
        if self._metodo_eventos is None:
            self._metodo_eventos = ""
            for nome in ("processEventsToIdle", "reschedule"):
                try:
                    getattr(tk, nome)()
                    self._metodo_eventos = nome
                    return
                except Exception:
                    pass
        elif self._metodo_eventos:
            getattr(tk, self._metodo_eventos)()

    def _clicou_parar(self):
        if self._pausado:
            self._decidir("parar")  # o botao virou "Encerrar"
            return
        if self.parar or self._pausa:
            return
        m = self.dm.getByName("parar")
        if self.solve is not None and getattr(self.solve, "pode_pausar", False):
            self._pausa = True
            m.Label = "Pausando..."
            self._texto("v_etapa", "pausando (terminando a avaliação atual)")
        else:
            self.parar = True
            m.Label = "Parando..."
            self._texto("v_etapa", "parando (terminando o passo atual)")
        m.Enabled = False

    def _decidir(self, decisao):
        if self._pausado:
            self._decisao = decisao

    def _escolher(self, escolha):
        self.escolha = escolha
        self.dlg.endDialog(CODIGOS.get(escolha, 0))

    def _mostrar_resultado(self):
        r = self.solve.r if self.solve is not None else {}
        for nome in CONTROLES_PROGRESSO:
            self.dlg.getControl(nome).setVisible(False)
        if self.erro:
            status = "Erro inesperado no Solver NLP."
            texto = "Os valores originais foram restaurados.\n\n" + self.erro[-1500:]
        else:
            status = STATUS.get(r.get("status"), r.get("status") or "")
            linhas = resumo(r).split("\n")[1:]
            while linhas and not linhas[0].strip():
                linhas.pop(0)
            texto = "\n".join(linhas)
        self.dm.getByName("status").Label = status
        self.dm.getByName("resumo").Label = texto
        escolher = (not self.erro and r.get("x") is not None and r.get("mantida")
                    and self.solve.manter == "perguntar")
        if escolher:
            padrao = r.get("recomendado", "restaurar")
            self.dm.getByName(padrao).DefaultButton = True
            botoes = ("manter", "restaurar")
            if self.solve.pode_continuar():
                botoes += ("continuar",)
        else:
            padrao = "fechar"
            self.dm.getByName("fechar").DefaultButton = True
            botoes = ("fechar",)
        self._botoes = botoes
        for nome in ("status", "resumo", "relatorio") + botoes:
            self.dlg.getControl(nome).setVisible(True)
        self.dm.Title = "Solver NLP: resultado"
        try:
            self.dlg.getControl(padrao).setFocus()
        except Exception:
            pass
        self._eventos(forcar=True)

    def _teste_escolher(self):
        """So em testes automaticos: espera um pouco e clica no botao pedido."""
        if not self._teste or "escolha" not in self._teste:
            return
        fim = time.perf_counter() + float(self._teste.get("esperar", 2))
        while time.perf_counter() < fim:
            self._eventos(forcar=True)
            time.sleep(0.05)
        escolha = self._teste["escolha"]
        if escolha not in self._botoes:
            escolha = self._botoes[0]
        self._escolher(escolha)
