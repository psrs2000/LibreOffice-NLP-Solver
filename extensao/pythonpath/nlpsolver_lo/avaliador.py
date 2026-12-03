# -*- coding: utf-8 -*-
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


class Avaliador(object):
    def __init__(self, doc, modelo):
        self.doc = doc
        self.m = modelo
        self.n_aval = 0
        self.t_planilha = 0.0
        self._x = None
        self._ativo = False
        # Chamado durante gradientes longos para manter a janela viva; se
        # devolver True, o gradiente e abandonado (Interrompido).
        self.pulso = None

    # -- ciclo de vida ----------------------------------------------------------
    def iniciar(self):
        doc = self.doc
        self._auto_original = doc.isAutomaticCalculationEnabled()
        self._modificado_original = doc.isModified()
        self._x_original = list(self.m.x0)
        doc.enableAutomaticCalculation(True)
        doc.lockControllers()
        doc.addActionLock()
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
            try:
                doc.removeActionLock()
                doc.unlockControllers()
            except Exception:
                pass
            self._ativo = False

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
        for k in self.m.vazias:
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
        for j, hj in enumerate(h):
            if pulso is not None and pulso():
                self.t_planilha += time.perf_counter() - t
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
        self.t_planilha += time.perf_counter() - t
        return y0, dy
