# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
A planilha como funcao y = F(x).

Aplica o que a Fase 1 mediu:
  * tela bloqueada durante o solve (lockControllers + addActionLock);
  * calculo automatico ligado, sem calculate(): ler a celula ja recalcula
    so o necessario;
  * escrever so as celulas que mudaram (o custo esta em marcar as formulas
    dependentes, nao na chamada da API);
  * gradiente por diferenca finita do lado do LibreOffice, mudando uma
    variavel por vez.
"""

import math
import time

CLEAR_VALOR_TEXTO = 1 | 2 | 4  # CellFlags VALUE | DATETIME | STRING


class Interrompido(Exception):
    """O usuario pediu para parar."""


def travar_graficos(doc):
    """Trava (lockControllers) o modelo de cada grafico da planilha, para o
    LibreOffice nao redesenha-los a cada mudanca durante o solve. Devolve a
    lista do que foi travado."""
    travados = []
    try:
        folhas = doc.Sheets
        for i in range(folhas.getCount()):
            graficos = folhas.getByIndex(i).getCharts()
            for nome in graficos.getElementNames():
                try:
                    modelo = graficos.getByName(nome).getEmbeddedObject()
                    if modelo is not None:
                        modelo.lockControllers()
                        travados.append(modelo)
                except Exception:
                    pass
    except Exception:
        pass
    return travados


def destravar_graficos(travados):
    for modelo in travados:
        try:
            modelo.unlockControllers()
        except Exception:
            pass


class Avaliador(object):
    def __init__(self, doc, modelo):
        self.doc = doc
        self.m = modelo
        self.n_aval = 0
        self.t_planilha = 0.0
        self.t_pulso = 0.0  # tempo da janela durante gradientes (fora de t_planilha)
        self._x = None
        self._ativo = False
        # Chamado durante gradientes longos para manter a janela viva; se
        # devolver True, o gradiente e abandonado (Interrompido).
        self.pulso = None

    # -- ciclo de vida ----------------------------------------------------------
    def iniciar(self, original=None):
        """original: (valores, modificado) de um solve anterior, quando este
        continua aquele (Restaurar volta ao comeco do primeiro)."""
        doc = self.doc
        self._auto_original = doc.isAutomaticCalculationEnabled()
        self._modificado_original = doc.isModified()
        self._x_original = list(self.m.x0)
        self._vazias = list(self.m.vazias)
        if original is not None and len(original[0]) == len(self._x_original):
            self._x_original = list(original[0])
            self._modificado_original = original[1]
            self._vazias = list(original[2])
        doc.enableAutomaticCalculation(True)
        # Um .xlsx abre com os valores que o Excel salvou; o LibreOffice so
        # recalcula a celula quando algo muda, e algumas funcoes (DURATION)
        # dao um pouco diferente aqui. Recalcular tudo uma vez (centesimos de
        # segundo) deixa o ponto de partida igual ao que o solve vai ver.
        try:
            doc.calculateAll()
        except Exception:
            pass
        doc.lockControllers()
        doc.addActionLock()
        self._graficos = travar_graficos(doc)
        self._ativo = True
        self._x = list(self.m.variaveis.ler())
        self._x = [0.0 if math.isnan(v) else v for v in self._x]

    def finalizar(self, x_final=None):
        """Escreve a solucao (ou restaura os valores originais) e libera a tela."""
        if not self._ativo:
            return
        doc = self.doc
        try:
            if x_final is not None:
                self._escrever(x_final)
            else:
                self.restaurar()
        finally:
            try:
                doc.enableAutomaticCalculation(self._auto_original)
            except Exception:
                pass
            destravar_graficos(getattr(self, "_graficos", []))
            self._graficos = []
            try:
                doc.removeActionLock()
                doc.unlockControllers()
            except Exception:
                pass
            self._ativo = False

    def pausar(self, x_mostrar=None):
        """Pausa (o usuario clicou em Parar e pode continuar depois): escreve
        x_mostrar (o melhor ponto ate agora) e libera a tela e os graficos.
        Devolve o estado das celulas para retomar()."""
        salvo = list(self._x) if self._x is not None else None
        doc = self.doc
        if x_mostrar is not None and len(x_mostrar) == self.m.n:
            self._escrever(x_mostrar)
        destravar_graficos(getattr(self, "_graficos", []))
        self._graficos = []
        try:
            doc.removeActionLock()
            doc.unlockControllers()
        except Exception:
            pass
        return salvo

    def retomar(self, salvo):
        """Volta do pausar(): trava de novo e deixa as celulas exatamente como
        estavam (o solve pode estar no meio de um gradiente)."""
        doc = self.doc
        doc.lockControllers()
        doc.addActionLock()
        self._graficos = travar_graficos(doc)
        if salvo is not None:
            self._escrever(salvo)

    def original(self):
        """Valores originais e o estado 'modificado', para um solve seguinte
        (Continuar) poder restaurar ate o comeco."""
        return list(self._x_original), self._modificado_original, list(self._vazias)

    def restaurar_depois(self):
        """Volta aos valores originais depois de finalizar (o usuario escolheu restaurar)."""
        doc = self.doc
        doc.lockControllers()
        try:
            self.restaurar()
        finally:
            doc.unlockControllers()

    def restaurar(self):
        self._escrever(self._x_original)
        for k in getattr(self, "_vazias", self.m.vazias):
            try:
                self.m.variaveis.celula(k).clearContents(CLEAR_VALOR_TEXTO)
            except Exception:
                pass
        try:
            if not self._modificado_original:
                self.doc.setModified(False)
        except Exception:
            pass

    # -- avaliacoes ---------------------------------------------------------------
    def _escrever(self, x):
        x = [float(v) for v in x]
        atual = self._x
        mudou = [j for j in range(len(x)) if atual is None or x[j] != atual[j]]
        if not mudou:
            return
        if len(mudou) > len(x) // 4:
            self.m.variaveis.escrever(x)
        else:
            for j in mudou:
                self.m.variaveis.celula(j).setValue(x[j])
        self._x = x

    def _ler(self):
        out = []
        for c in self.m.saidas:
            out.extend(c.ler())
        return out

    def aval(self, x):
        t = time.perf_counter()
        self._escrever(x)
        y = self._ler()
        self.n_aval += 1
        self.t_planilha += time.perf_counter() - t
        return y

    def avals(self, xs):
        """Varios pontos (uma geracao do evolutivo); entre um e outro deixa a
        janela respirar (pulso), como no gradiente."""
        pulso = self.pulso
        ys = []
        for x in xs:
            if pulso is not None and ys:
                tp = time.perf_counter()
                parar = pulso()
                self.t_pulso += time.perf_counter() - tp
                if parar:
                    raise Interrompido()
            ys.append(self.aval(x))
        return ys

    def grad(self, x, h):
        """y em x e as derivadas dy/dx_j = (y(x + h_j e_j) - y(x)) / h_j."""
        t = time.perf_counter()
        self._escrever(x)
        y0 = self._ler()
        self.n_aval += 1
        x = self._x
        dy = []
        variaveis = self.m.variaveis
        pulso = self.pulso
        t_pulso = 0.0
        for j, hj in enumerate(h):
            if pulso is not None:
                tp = time.perf_counter()
                parar = pulso()
                t_pulso += time.perf_counter() - tp
                if parar:
                    self.t_pulso += t_pulso
                    self.t_planilha += time.perf_counter() - t - t_pulso
                    raise Interrompido()
            if not hj:
                dy.append([0.0] * len(y0))
                continue
            cel = variaveis.celula(j)
            cel.setValue(x[j] + hj)
            yj = self._ler()
            cel.setValue(x[j])
            dy.append([(a - b) / hj for a, b in zip(yj, y0)])
            self.n_aval += 1
        self.t_pulso += t_pulso
        self.t_planilha += time.perf_counter() - t - t_pulso
        return y0, dy
