# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Solver NLP para LibreOffice - Fase 1: medicao do tempo de recalculo.

Este arquivo roda DENTRO do LibreOffice (no Python que vem com ele), do mesmo
jeito que a extensao final vai rodar. Ele:

  1. le o modelo do Solver salvo na planilha (nomes ocultos solver_adj,
     solver_opt, solver_lhsN/relN/rhsN...; o mesmo formato do Excel e do
     LibreOffice);
  2. mede quanto custa uma "avaliacao": escrever as variaveis, recalcular e
     ler a funcao objetivo e as restricoes, em varios modos de recalculo;
  3. confere se os modos mais baratos dao o mesmo resultado que o recalculo
     completo;
  4. mede o canal de texto (stdin/stdout) com um Python externo que tenha
     SciPy, que e a arquitetura prevista para o solver;
  5. grava um relatorio .txt (e os dados brutos em .json) ao lado da planilha.

Pode ser usado de tres jeitos:
  * instalado como extensao (.oxt): menu "Solver (Fase 1)" no Calc;
  * copiado para a pasta de macros Python do usuario: Ferramentas > Macros >
    Executar macro > Minhas macros > medicao_fase1;
  * por linha de comando, com fase1/rodar_headless.py (para testes).

Escrito para Python 3.8+ (o Python embutido no LibreOffice), so biblioteca
padrao: nada de NumPy/SciPy aqui dentro.
"""

import datetime
import json
import math
import os
import platform
import queue
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import uno
import unohelper
from com.sun.star.beans import PropertyValue
from com.sun.star.task import XJobExecutor

VERSAO = "0.1.0"
NOME_IMPLEMENTACAO = "io.github.psrs2000.nlpsolver.Fase1Medicao"

# Codigos usados pelo Solver do Excel e do LibreOffice nos nomes solver_*
RELACOES = {1: "<=", 2: "=", 3: ">=", 4: "inteiro", 5: "binario", 6: "todos diferentes"}
MOTORES = {1: "GRG Nao Linear", 2: "LP Simplex", 3: "Evolutivo"}
SENTIDOS = {1: "maximizar", 2: "minimizar", 3: "atingir valor"}

FLAG_FORMULA = 16  # com.sun.star.sheet.CellFlags.FORMULA

agora = time.perf_counter


def _pv(nome, valor):
    p = PropertyValue()
    p.Name = nome
    p.Value = valor
    return p


# ---------------------------------------------------------------------------
# Conjuntos de celulas
# ---------------------------------------------------------------------------

class Celulas(object):
    """Uma ou mais areas retangulares, tratadas como um vetor (linha a linha)."""

    def __init__(self, areas):
        self.areas = list(areas)
        self.formas = []
        for a in self.areas:
            ra = a.getRangeAddress()
            self.formas.append((ra.EndRow - ra.StartRow + 1, ra.EndColumn - ra.StartColumn + 1))
        self.n = sum(r * c for r, c in self.formas)
        self._celulas = None

    @property
    def nome(self):
        return ";".join(a.AbsoluteName for a in self.areas)

    def ler(self):
        """Valores numericos; texto, vazio ou erro viram NaN."""
        saida = []
        for a in self.areas:
            for linha in a.getDataArray():
                for v in linha:
                    saida.append(v if isinstance(v, float) else float("nan"))
        return saida

    def escrever(self, valores):
        i = 0
        for a, (nl, nc) in zip(self.areas, self.formas):
            bloco = []
            for _ in range(nl):
                bloco.append(tuple(float(v) for v in valores[i:i + nc]))
                i += nc
            a.setDataArray(tuple(bloco))

    def celula(self, k):
        """k-esima celula (XCell), para escrever uma so."""
        if self._celulas is None:
            self._celulas = []
            for a, (nl, nc) in zip(self.areas, self.formas):
                for r in range(nl):
                    for c in range(nc):
                        self._celulas.append(a.getCellByPosition(c, r))
        return self._celulas[k]

    def coordenadas(self):
        out = []
        for a in self.areas:
            ra = a.getRangeAddress()
            for r in range(ra.StartRow, ra.EndRow + 1):
                for c in range(ra.StartColumn, ra.EndColumn + 1):
                    out.append((ra.Sheet, c, r))
        return out

    def tem_formula(self):
        for a in self.areas:
            try:
                q = a.queryContentCells(FLAG_FORMULA)
                if len(q.getRangeAddresses()) > 0:
                    return True
            except Exception:
                return True  # na duvida, trata como formula (sera relido)
        return False


def _separar_referencias(texto):
    partes, atual, aspas = [], "", False
    for ch in texto:
        if ch == "'":
            aspas = not aspas
        if not aspas and ch in ";,~":
            partes.append(atual)
            atual = ""
        else:
            atual += ch
    partes.append(atual)
    return [p.strip() for p in partes if p.strip()]


_RE_FOLHA = re.compile(r"^\$?(?:'((?:[^']|'')+)'|([^'.!:$][^.!:]*))[.!](.+)$")
_RE_FOLHA_FIM = re.compile(r":\$?(?:'(?:[^']|'')+'|[^'.!:$][^.!:]*)[.!]")


def _area_por_texto(doc, texto, folha_padrao):
    s = texto.strip()
    if s.startswith("="):
        s = s[1:]
    folha = folha_padrao
    m = _RE_FOLHA.match(s)
    if m:
        nome = (m.group(1) or "").replace("''", "'") if m.group(1) else m.group(2)
        if not doc.Sheets.hasByName(nome):
            return None
        folha = doc.Sheets.getByName(nome)
        s = m.group(3)
    s = _RE_FOLHA_FIM.sub(":", s).replace("$", "")
    if not re.match(r"^[A-Za-z]{1,3}\d+(:[A-Za-z]{1,3}\d+)?$", s):
        return None
    try:
        return folha.getCellRangeByName(s)
    except Exception:
        return None


def _resolver_celulas(doc, nomeado, folha_padrao):
    if nomeado is None:
        return None
    try:
        r = nomeado.getReferredCells()
        if r is not None:
            return Celulas([r])
    except Exception:
        pass
    areas = []
    for parte in _separar_referencias(nomeado.getContent()):
        a = _area_por_texto(doc, parte, folha_padrao)
        if a is None:
            return None
        areas.append(a)
    return Celulas(areas) if areas else None


def _numero(texto):
    if texto is None:
        return None
    t = texto.strip().lstrip("=").strip()
    try:
        return float(t)
    except ValueError:
        try:
            return float(t.replace(",", "."))
        except ValueError:
            return None


# ---------------------------------------------------------------------------
# Modelo do Solver salvo na planilha
# ---------------------------------------------------------------------------

class Restricao(object):
    def __init__(self, indice, lhs, rel, rhs_celulas, rhs_const, rhs_texto):
        self.indice = indice
        self.lhs = lhs
        self.rel = rel
        self.rhs_celulas = rhs_celulas
        self.rhs_const = rhs_const
        self.rhs_texto = rhs_texto
        self.e_limite = False      # restricao so sobre variaveis, com lado direito constante
        self.lhs_dinamico = False  # precisa ser relido a cada avaliacao
        self.rhs_dinamico = False

    def descricao(self):
        rhs = ""
        if self.rel in (1, 2, 3):
            if self.rhs_celulas is not None:
                rhs = self.rhs_celulas.nome
            elif self.rhs_const is not None:
                rhs = repr(self.rhs_const)
            else:
                rhs = "?? (%s)" % self.rhs_texto
        tipo = "limite de variavel" if self.e_limite else ("restricao" if self.rel in (1, 2, 3) else "tipo de variavel")
        return "%s %s %s   [%s]" % (self.lhs.nome, RELACOES.get(self.rel, "?%s" % self.rel), rhs, tipo)


class Modelo(object):
    pass


class ErroModelo(Exception):
    pass


def ler_modelo(doc):
    folhas = []
    for i in range(doc.Sheets.getCount()):
        f = doc.Sheets.getByIndex(i)
        if f.NamedRanges.hasByName("solver_adj"):
            folhas.append(f)
    folha = None
    try:
        ativa = doc.getCurrentController().getActiveSheet()
        for f in folhas:
            if f.Name == ativa.Name:
                folha = f
    except Exception:
        pass
    if folha is None and folhas:
        folha = folhas[0]
    globais = doc.NamedRanges
    if folha is None and not globais.hasByName("solver_adj"):
        raise ErroModelo("Nenhum modelo do Solver encontrado nesta planilha "
                         "(nao existe o nome oculto 'solver_adj'). Abra o Solver, "
                         "defina o modelo e salve o arquivo antes de medir.")
    if folha is None:
        folha = doc.getCurrentController().getActiveSheet()

    def obter(nome):
        if folha.NamedRanges.hasByName(nome):
            return folha.NamedRanges.getByName(nome)
        if globais.hasByName(nome):
            return globais.getByName(nome)
        return None

    def texto(nome):
        x = obter(nome)
        return x.getContent() if x is not None else None

    def inteiro(nome, padrao):
        v = _numero(texto(nome))
        return int(v) if v is not None else padrao

    m = Modelo()
    m.folha = folha.Name
    m.outras_folhas_com_modelo = [f.Name for f in folhas if f.Name != folha.Name]
    m.variaveis = _resolver_celulas(doc, obter("solver_adj"), folha)
    if m.variaveis is None:
        raise ErroModelo("Nao consegui interpretar as celulas variaveis: %r" % texto("solver_adj"))
    m.objetivo = _resolver_celulas(doc, obter("solver_opt"), folha)
    m.sentido = inteiro("solver_typ", 1)
    m.valor_alvo = _numero(texto("solver_val"))
    m.motor = inteiro("solver_eng", 1)
    m.motor_lo = texto("solver_lo_eng")
    m.nao_negativo = inteiro("solver_neg", 1) == 1
    m.linear = inteiro("solver_lin", 2) == 1
    num = inteiro("solver_num", 0)
    m.restricoes = []
    m.avisos = []
    for i in range(1, num + 1):
        lhs = _resolver_celulas(doc, obter("solver_lhs%d" % i), folha)
        rel = inteiro("solver_rel%d" % i, 0)
        if lhs is None:
            m.avisos.append("restricao %d: lado esquerdo ilegivel (%r)" % (i, texto("solver_lhs%d" % i)))
            continue
        rhs_nome = obter("solver_rhs%d" % i)
        rhs_cel, rhs_const, rhs_txt = None, None, None
        if rel in (1, 2, 3):
            rhs_txt = rhs_nome.getContent() if rhs_nome is not None else None
            rhs_cel = _resolver_celulas(doc, rhs_nome, folha)
            if rhs_cel is None:
                rhs_const = _numero(rhs_txt)
                if rhs_const is None:
                    m.avisos.append("restricao %d: lado direito nao suportado nesta fase (%r)" % (i, rhs_txt))
        m.restricoes.append(Restricao(i, lhs, rel, rhs_cel, rhs_const, rhs_txt))

    # Classifica: o que e limite de variavel e o que precisa ser relido.
    coords_x = set(m.variaveis.coordenadas())
    for r in m.restricoes:
        so_variaveis = set(r.lhs.coordenadas()) <= coords_x
        if r.rhs_celulas is not None:
            r.rhs_dinamico = r.rhs_celulas.tem_formula()
        if r.rel in (4, 5, 6):
            r.e_limite = so_variaveis
            r.lhs_dinamico = not so_variaveis
        else:
            r.e_limite = so_variaveis and not r.rhs_dinamico
            r.lhs_dinamico = not so_variaveis

    # O que e lido a cada avaliacao (sem repetir areas iguais).
    m.saidas = []
    vistos = set()
    def incluir(c):
        if c.nome not in vistos:
            vistos.add(c.nome)
            m.saidas.append(c)
    if m.objetivo is not None:
        incluir(m.objetivo)
    for r in m.restricoes:
        if r.lhs_dinamico:
            incluir(r.lhs)
        if r.rhs_dinamico:
            incluir(r.rhs_celulas)
    m.n = m.variaveis.n
    m.m = sum(c.n for c in m.saidas)
    m.limites_inf, m.limites_sup = _limites(m)
    return m


def _limites(m):
    n = m.n
    inf = [0.0 if m.nao_negativo else -math.inf] * n
    sup = [math.inf] * n
    explicito_inf = [False] * n
    pos = {c: k for k, c in enumerate(m.variaveis.coordenadas())}
    for r in m.restricoes:
        if not r.e_limite or r.rel not in (1, 2, 3):
            continue
        idx = [pos[c] for c in r.lhs.coordenadas()]
        if r.rhs_celulas is not None:
            vals = r.rhs_celulas.ler()
            if len(vals) == 1:
                vals = vals * len(idx)
            if len(vals) != len(idx):
                continue
        elif r.rhs_const is not None:
            vals = [r.rhs_const] * len(idx)
        else:
            continue
        for k, v in zip(idx, vals):
            if math.isnan(v):
                continue
            if r.rel in (1, 2):
                sup[k] = min(sup[k], v)
            if r.rel in (3, 2):
                if not explicito_inf[k]:
                    inf[k] = v
                    explicito_inf[k] = True
                else:
                    inf[k] = max(inf[k], v)
    return inf, sup


def descrever_modelo(m):
    linhas = []
    linhas.append("Folha do modelo: %s" % m.folha)
    if m.outras_folhas_com_modelo:
        linhas.append("  (outras folhas tambem tem modelo: %s)" % ", ".join(m.outras_folhas_com_modelo))
    obj = m.objetivo.nome if m.objetivo is not None else "(nenhuma)"
    alvo = " = %r" % m.valor_alvo if m.sentido == 3 else ""
    linhas.append("Objetivo: %s %s%s" % (SENTIDOS.get(m.sentido, "?"), obj, alvo))
    linhas.append("Variaveis: %s  (n = %d)" % (m.variaveis.nome, m.n))
    linhas.append("Metodo salvo: %s%s; nao negativas: %s; supor linear: %s"
                  % (MOTORES.get(m.motor, "?%s" % m.motor),
                     (" (%s)" % m.motor_lo) if m.motor_lo else "",
                     "sim" if m.nao_negativo else "nao", "sim" if m.linear else "nao"))
    linhas.append("Restricoes (%d):" % len(m.restricoes))
    for r in m.restricoes:
        linhas.append("  %2d) %s" % (r.indice, r.descricao()))
    linhas.append("Celulas lidas a cada avaliacao: %d (objetivo + restricoes que dependem das variaveis)" % m.m)
    for a in m.avisos:
        linhas.append("AVISO: " + a)
    return linhas


def checar_ponto(m, x, valores_saida):
    """Violacao maxima das restricoes no ponto x (para o relatorio)."""
    pior, onde = 0.0, None
    pos_saida = {}
    k = 0
    for c in m.saidas:
        pos_saida[c.nome] = (k, c.n)
        k += c.n
    idx = {c: i for i, c in enumerate(m.variaveis.coordenadas())}
    for r in m.restricoes:
        if r.rel not in (1, 2, 3):
            continue
        if r.lhs_dinamico:
            a, b = pos_saida[r.lhs.nome]
            lhs = valores_saida[a:a + b]
        else:
            lhs = [x[idx[c]] for c in r.lhs.coordenadas()]
        if r.rhs_celulas is not None:
            if r.rhs_dinamico:
                a, b = pos_saida[r.rhs_celulas.nome]
                rhs = valores_saida[a:a + b]
            else:
                rhs = r.rhs_celulas.ler()
        elif r.rhs_const is not None:
            rhs = [r.rhs_const]
        else:
            continue
        if len(rhs) == 1:
            rhs = rhs * len(lhs)
        for k2, (e, d) in enumerate(zip(lhs, rhs)):
            if r.rel == 1:
                v = e - d
            elif r.rel == 3:
                v = d - e
            else:
                v = abs(e - d)
            if v > pior:
                pior, onde = v, "restricao %d, elemento %d (%r %s %r)" % (r.indice, k2 + 1, e, RELACOES[r.rel], d)
    return pior, onde


# ---------------------------------------------------------------------------
# Medicao do recalculo
# ---------------------------------------------------------------------------

def _estat(valores):
    v = sorted(valores)
    if not v:
        return None
    def q(p):
        i = min(len(v) - 1, max(0, int(round(p * (len(v) - 1)))))
        return v[i]
    return {"n": len(v), "min": v[0], "p10": q(0.10), "mediana": statistics.median(v),
            "media": statistics.fmean(v) if hasattr(statistics, "fmean") else statistics.mean(v),
            "p90": q(0.90), "max": v[-1]}


def _ms(s):
    if s is None:
        return "-"
    ms = s * 1000.0
    if ms >= 100:
        return "%.0f ms" % ms
    if ms >= 10:
        return "%.1f ms" % ms
    if ms >= 1:
        return "%.2f ms" % ms
    return "%.3f ms" % ms


def _duracao(s):
    if s < 1:
        return "%.0f ms" % (s * 1000)
    if s < 120:
        return "%.1f s" % s
    if s < 7200:
        return "%.1f min" % (s / 60)
    return "%.1f h" % (s / 3600)


def _cronometrar(funcao, max_rep, max_seg, min_rep=5, aquecimento=2):
    for k in range(aquecimento):
        funcao(-1 - k)
    tempos = []
    t_ini = agora()
    i = 0
    while i < max_rep and (i < min_rep or agora() - t_ini < max_seg):
        tempos.append(funcao(i))
        i += 1
    return tempos


def _pontos_aleatorios(m, x0, quantos, semente=12345):
    rnd = random.Random(semente)
    pts = []
    for _ in range(quantos):
        p = []
        for k in range(m.n):
            lo, hi, v = m.limites_inf[k], m.limites_sup[k], x0[k]
            if math.isnan(v):
                v = 0.0
            if math.isfinite(lo) and math.isfinite(hi) and hi >= lo:
                alvo = lo + rnd.random() * (hi - lo)
            else:
                esc = max(abs(v), 1.0)
                alvo = v + (rnd.random() * 2 - 1) * 0.1 * esc
                if math.isfinite(lo):
                    alvo = max(alvo, lo)
                if math.isfinite(hi):
                    alvo = min(alvo, hi)
            p.append(v + 0.2 * (alvo - v))
        pts.append(p)
    return pts


class Medidor(object):
    """Executa as medicoes num documento, sem deixar rastro (restaura tudo no fim)."""

    def __init__(self, ctx, doc, orcamento_s=6.0, max_rep=300, progresso=None):
        self.ctx = ctx
        self.doc = doc
        self.orcamento_s = orcamento_s
        self.max_rep = max_rep
        self.progresso = progresso or (lambda texto: None)

    # -- leitura das saidas -------------------------------------------------
    def _ler_saidas(self):
        out = []
        for c in self.m.saidas:
            out.extend(c.ler())
        return out

    def executar(self):
        doc, m = self.doc, None
        res = {"inicio": datetime.datetime.now().isoformat(timespec="seconds")}
        t_modelo = agora()
        m = ler_modelo(doc)
        self.m = m
        res["t_ler_modelo_s"] = agora() - t_modelo
        res["modelo"] = descrever_modelo(m)
        res["n"], res["m"] = m.n, m.m
        res["celulas_formula"] = _contar_formulas(doc)

        x0 = m.variaveis.ler()
        if any(math.isnan(v) for v in x0):
            raise ErroModelo("Ha celulas variaveis vazias ou com texto; preencha com numeros antes de medir.")
        auto_original = doc.isAutomaticCalculationEnabled()
        modificado_original = doc.isModified()
        res["autocalc_original"] = auto_original
        janela_visivel = _janela_visivel(doc)
        res["janela_visivel"] = janela_visivel

        pts = _pontos_aleatorios(m, x0, self.max_rep + 10)
        h = [1e-6 * max(abs(v), 1.0) for v in x0]
        modos = []
        res["modos"] = modos
        bloqueado = False
        y0 = None
        try:
            doc.enableAutomaticCalculation(True)
            # Valor de referencia no ponto atual (recalculo completo).
            t = agora()
            doc.calculateAll()
            res["t_calculateAll_inicial_s"] = agora() - t
            y0 = self._ler_saidas()
            res["saidas_x0"] = y0[:50]
            res["violacao_x0"] = checar_ponto(m, x0, y0)

            if janela_visivel:
                self.progresso("Medindo com a tela atualizando...")
                modos.append(self._modo("auto_sem_bloqueio", "Automatico, sem bloquear a tela",
                                        self._f_auto(pts), max_seg=min(3.0, self.orcamento_s)))

            doc.lockControllers()
            doc.addActionLock()
            bloqueado = True

            self.progresso("Medindo recalculo automatico...")
            modos.append(self._modo("auto", "Automatico (so o necessario e recalculado na leitura)",
                                    self._f_auto(pts)))
            self.progresso("Medindo diferencas finitas...")
            modos.append(self._modo("dif_finita", "Automatico, muda 1 variavel por vez (diferenca finita)",
                                    self._f_dif_finita(x0, h)))
            self.progresso("Medindo escrita celula a celula...")
            modos.append(self._modo("celula_a_celula", "Automatico, escrevendo celula a celula",
                                    self._f_celula_a_celula(pts), max_seg=min(3.0, self.orcamento_s)))
            doc.enableAutomaticCalculation(False)
            self.progresso("Medindo calculate()...")
            modos.append(self._modo("calculate", "Manual + calculate() (recalcula tudo que ficou sujo)",
                                    self._f_calculate(pts)))
            self.progresso("Medindo calculateAll()...")
            modos.append(self._modo("calculateAll", "Manual + calculateAll() (recalculo completo forcado)",
                                    self._f_calculate_all(pts), max_seg=min(4.0, self.orcamento_s)))
            doc.enableAutomaticCalculation(True)

            self.progresso("Conferindo resultados...")
            res["conferencia"] = self._conferir(pts)
        finally:
            # Restaura o estado original.
            try:
                doc.enableAutomaticCalculation(True)
                m.variaveis.escrever(x0)
                doc.calculateAll()
            except Exception:
                res["erro_restauracao"] = traceback.format_exc()
            try:
                doc.enableAutomaticCalculation(auto_original)
            except Exception:
                pass
            if bloqueado:
                try:
                    doc.removeActionLock()
                    doc.unlockControllers()
                except Exception:
                    pass
            try:
                if not modificado_original:
                    doc.setModified(False)
            except Exception:
                pass
        x_rest = m.variaveis.ler()
        y_rest = self._ler_saidas()
        res["restaurado_igual"] = (x_rest == x0) and y0 is not None and _max_dif(y_rest, y0) <= 1e-9
        res["fim"] = datetime.datetime.now().isoformat(timespec="seconds")
        return res

    def _modo(self, chave, titulo, funcao, max_seg=None):
        tempos = _cronometrar(funcao, self.max_rep, max_seg or self.orcamento_s)
        partes = list(zip(*tempos))
        return {
            "chave": chave, "titulo": titulo, "repeticoes": len(tempos),
            "escrita": _estat(partes[0]), "recalculo": _estat(partes[1]),
            "leitura": _estat(partes[2]), "total": _estat(partes[3]),
            "brutos_total_ms": [round(t * 1000, 4) for t in partes[3]],
        }

    # -- funcoes de uma avaliacao ---------------------------------------------
    def _f_auto(self, pts):
        m, ler = self.m, self._ler_saidas
        def f(i):
            x = pts[i % len(pts)]
            t0 = agora()
            m.variaveis.escrever(x)
            t1 = agora()
            ler()
            t2 = agora()
            return (t1 - t0, 0.0, t2 - t1, t2 - t0)
        return f

    def _f_calculate(self, pts):
        m, ler, doc = self.m, self._ler_saidas, self.doc
        def f(i):
            x = pts[i % len(pts)]
            t0 = agora()
            m.variaveis.escrever(x)
            t1 = agora()
            doc.calculate()
            t2 = agora()
            ler()
            t3 = agora()
            return (t1 - t0, t2 - t1, t3 - t2, t3 - t0)
        return f

    def _f_calculate_all(self, pts):
        m, ler, doc = self.m, self._ler_saidas, self.doc
        def f(i):
            x = pts[i % len(pts)]
            t0 = agora()
            m.variaveis.escrever(x)
            t1 = agora()
            doc.calculateAll()
            t2 = agora()
            ler()
            t3 = agora()
            return (t1 - t0, t2 - t1, t3 - t2, t3 - t0)
        return f

    def _f_celula_a_celula(self, pts):
        m, ler = self.m, self._ler_saidas
        def f(i):
            x = pts[i % len(pts)]
            t0 = agora()
            for k in range(m.n):
                m.variaveis.celula(k).setValue(x[k])
            t1 = agora()
            ler()
            t2 = agora()
            return (t1 - t0, 0.0, t2 - t1, t2 - t0)
        return f

    def _f_dif_finita(self, x0, h):
        m, ler = self.m, self._ler_saidas
        m.variaveis.escrever(x0)
        estado = {"ultimo": None}
        def f(i):
            j = i % m.n
            t0 = agora()
            u = estado["ultimo"]
            if u is not None:
                m.variaveis.celula(u).setValue(x0[u])
            m.variaveis.celula(j).setValue(x0[j] + h[j])
            estado["ultimo"] = j
            t1 = agora()
            ler()
            t2 = agora()
            return (t1 - t0, 0.0, t2 - t1, t2 - t0)
        return f

    # -- conferencia ------------------------------------------------------------
    def _conferir(self, pts, quantos=4):
        """Compara cada modo barato com o recalculo completo, nos mesmos pontos."""
        m, doc = self.m, self.doc
        out = {}
        for chave in ("auto", "calculate"):
            pior = 0.0
            nan_dif = 0
            for i in range(quantos):
                x = pts[-1 - i]
                if chave == "auto":
                    doc.enableAutomaticCalculation(True)
                    m.variaveis.escrever(x)
                    y = self._ler_saidas()
                else:
                    doc.enableAutomaticCalculation(False)
                    m.variaveis.escrever(x)
                    doc.calculate()
                    y = self._ler_saidas()
                doc.calculateAll()
                y_ref = self._ler_saidas()
                pior = max(pior, _max_dif(y, y_ref))
                nan_dif += sum(1 for a, b in zip(y, y_ref) if math.isnan(a) != math.isnan(b))
            doc.enableAutomaticCalculation(True)
            out[chave] = {"pontos": quantos, "dif_relativa_max": pior, "nan_divergentes": nan_dif,
                          "ok": pior <= 1e-9 and nan_dif == 0}
        # Diferenca finita: valor obtido escrevendo 1 celula vs recalculo completo
        x0 = m.variaveis.ler()
        pior = 0.0
        for j in range(min(3, m.n)):
            m.variaveis.escrever(x0)
            self._ler_saidas()
            c = m.variaveis.celula(j)
            c.setValue(x0[j] + 1e-3 * max(abs(x0[j]), 1.0))
            y = self._ler_saidas()
            doc.calculateAll()
            pior = max(pior, _max_dif(y, self._ler_saidas()))
            c.setValue(x0[j])
        out["dif_finita"] = {"pontos": min(3, m.n), "dif_relativa_max": pior, "ok": pior <= 1e-9}
        return out


def _max_dif(a, b):
    pior = 0.0
    for u, v in zip(a, b):
        if math.isnan(u) or math.isnan(v):
            continue
        d = abs(u - v) / max(1.0, abs(v))
        pior = max(pior, d)
    return pior


def _contar_formulas(doc):
    total = 0
    try:
        for i in range(doc.Sheets.getCount()):
            q = doc.Sheets.getByIndex(i).queryContentCells(FLAG_FORMULA)
            for a in q.getRangeAddresses():
                total += (a.EndColumn - a.StartColumn + 1) * (a.EndRow - a.StartRow + 1)
    except Exception:
        return None
    return total


def _janela_visivel(doc):
    try:
        return bool(doc.getCurrentController().getFrame().getContainerWindow().isVisible())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Canal de texto com um Python externo (arquitetura prevista)
# ---------------------------------------------------------------------------

# Programa que roda no Python externo durante o teste. Ele faz o papel do
# solver: recebe resultados e devolve o proximo ponto, tudo em texto.
PROGRAMA_ECO = r'''
import sys, time
t0 = time.perf_counter()
try:
    import numpy, scipy, scipy.optimize
    info = "scipy=%s numpy=%s" % (scipy.__version__, numpy.__version__)
except Exception as e:
    info = "scipy=AUSENTE (%s: %s)" % (type(e).__name__, e)
t_imp = time.perf_counter() - t0
inp, out = sys.stdin.buffer, sys.stdout.buffer
out.write(("OLA %s|%s|%.6f|%s\n" % (sys.version.split()[0], sys.executable, t_imp, info)).encode("utf-8"))
out.flush()
ponto = None
while True:
    linha = inp.readline()
    if not linha:
        break
    cmd, _, resto = linha.strip().partition(b" ")
    if cmd == b"FIM":
        break
    elif cmd == b"PING":
        out.write(b"PONG\n")
    elif cmd == b"N":                      # N <n>: tamanho do vetor x
        n = int(resto)
        ponto = " ".join(repr(0.1 + k * 1e-7) for k in range(n)).encode("ascii")
        out.write(b"OK\n")
    elif cmd == b"R":                      # R <f g1 g2 ...>: resultado -> proximo x
        vals = [float(t) for t in resto.split()]
        out.write(b"X " + ponto + b"\n")
    elif cmd == b"LOTE":                   # LOTE <k>: k pontos de uma vez, separados por '|'
        k = int(resto)
        out.write(b"XL " + b"|".join([ponto] * k) + b"\n")
    elif cmd == b"RL":                     # RL <resultados de k pontos separados por '|'>
        blocos = [[float(t) for t in b.split()] for b in resto.split(b"|")]
        out.write(("OK %d\n" % len(blocos)).encode("ascii"))
    else:
        out.write(b"ERRO comando desconhecido\n")
    out.flush()
'''


def _ambiente_limpo():
    """Ambiente para o Python externo sem as variaveis do Python do LibreOffice."""
    env = dict(os.environ)
    for k in list(env):
        if k.upper() in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE",
                         "PYTHONNOUSERSITE", "PYTHONSAFEPATH", "PYTHONPLATLIBDIR"):
            del env[k]
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _flags_processo():
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def candidatos_python():
    """Lista de comandos candidatos para o Python externo, em ordem de preferencia."""
    cands = []

    def add(cmd):
        if cmd and cmd not in cands:
            cands.append(cmd)

    var = os.environ.get("NLPSOLVER_PYTHON")
    if var:
        add([var])
    if os.name == "nt":
        py = shutil.which("py")
        if py:
            add([py, "-3"])
        for nome in ("python", "python3"):
            p = shutil.which(nome)
            if p and "windowsapps" not in p.lower():
                add([p])
        import glob
        locais = []
        for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"),
                     os.environ.get("ProgramFiles(x86)")):
            if base:
                locais += sorted(glob.glob(os.path.join(base, "Programs", "Python", "Python3*", "python.exe")), reverse=True)
                locais += sorted(glob.glob(os.path.join(base, "Python3*", "python.exe")), reverse=True)
                locais += sorted(glob.glob(os.path.join(base, "Python", "Python3*", "python.exe")), reverse=True)
        perfil = os.environ.get("USERPROFILE", "")
        dados = os.environ.get("ProgramData", "")
        for base in (perfil, dados, os.environ.get("LOCALAPPDATA", "")):
            for nome in ("anaconda3", "miniconda3", "Anaconda3", "Miniconda3", "miniforge3", "mambaforge"):
                if base:
                    locais.append(os.path.join(base, nome, "python.exe"))
        for p in locais:
            if os.path.isfile(p):
                add([p])
        for nome in ("python", "python3"):
            p = shutil.which(nome)
            if p:
                add([p])  # por ultimo, inclusive o atalho da Microsoft Store
    else:
        for nome in ("python3", "python"):
            p = shutil.which(nome)
            if p:
                add([p])
        for p in ("/usr/bin/python3", "/usr/local/bin/python3", "/opt/homebrew/bin/python3"):
            if os.path.isfile(p):
                add([p])
    return cands


class CanalTexto(object):
    """Processo externo conversando por linhas de texto em stdin/stdout."""

    def __init__(self, comando, arquivo_programa, timeout=60.0):
        self.erros = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            list(comando) + ["-E", "-u", arquivo_programa],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.erros,
            env=_ambiente_limpo(), creationflags=_flags_processo(), bufsize=-1)  # com buffer: readline rapido
        self.fila = queue.Queue()
        self.timeout = timeout
        self.leitor = threading.Thread(target=self._ler, daemon=True)
        self.leitor.start()

    def _ler(self):
        try:
            for linha in iter(self.proc.stdout.readline, b""):
                self.fila.put(linha)
        finally:
            self.fila.put(None)

    def enviar(self, dados):
        self.proc.stdin.write(dados + b"\n")
        self.proc.stdin.flush()

    def receber(self, timeout=None):
        try:
            linha = self.fila.get(timeout=timeout or self.timeout)
        except queue.Empty:
            raise RuntimeError("o Python externo nao respondeu em %.0f s" % (timeout or self.timeout))
        if linha is None:
            raise RuntimeError("o Python externo terminou: %s" % self.stderr())
        return linha.rstrip(b"\r\n")

    def stderr(self):
        try:
            self.erros.seek(0)
            return self.erros.read().decode("utf-8", "replace")[-2000:]
        except Exception:
            return ""

    def fechar(self):
        try:
            self.enviar(b"FIM")
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            self.erros.close()
        except Exception:
            pass


def _testar_candidato(cmd):
    try:
        p = subprocess.run(list(cmd) + ["-E", "-c", "import sys; print(sys.version.split()[0])"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=_ambiente_limpo(), creationflags=_flags_processo(), timeout=30)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.decode("utf-8", "replace").strip()
    except Exception:
        pass
    return None


def medir_canal(n=200, m=20, orcamento_s=4.0, max_rep=2000):
    res = {"n": n, "m": m, "candidatos": []}
    pasta = tempfile.mkdtemp(prefix="nlpsolver_")
    arq = os.path.join(pasta, "eco_fase1.py")
    with open(arq, "w", encoding="utf-8") as fh:
        fh.write(PROGRAMA_ECO)
    escolhido = None
    try:
        for cmd in candidatos_python():
            versao = _testar_candidato(cmd)
            item = {"comando": " ".join(cmd), "versao": versao}
            res["candidatos"].append(item)
            if versao is None:
                continue
            t0 = agora()
            canal = CanalTexto(cmd, arq)
            try:
                ola = canal.receber(timeout=120).decode("utf-8", "replace")
            except Exception as e:
                item["erro"] = str(e)
                canal.fechar()
                continue
            item["t_partida_s"] = agora() - t0
            partes = ola.split("|")
            item["executavel"] = partes[1] if len(partes) > 1 else "?"
            item["t_import_scipy_s"] = float(partes[2]) if len(partes) > 2 else None
            item["scipy"] = partes[3] if len(partes) > 3 else "?"
            if "AUSENTE" in item["scipy"]:
                canal.fechar()
                continue
            escolhido = (cmd, canal, item)
            break
        if escolhido is None:
            res["erro"] = ("Nenhum Python externo com SciPy foi encontrado. Instale o Python "
                           "(python.org) e depois 'py -m pip install scipy', ou defina a variavel "
                           "de ambiente NLPSOLVER_PYTHON com o caminho do python.exe.")
            return res
        cmd, canal, item = escolhido
        res["escolhido"] = item
        try:
            # 1) ping-pong vazio
            def ping(i):
                t0 = agora()
                canal.enviar(b"PING")
                canal.receber()
                return (agora() - t0,)
            res["ping"] = _estat([t[0] for t in _cronometrar(ping, max_rep, orcamento_s / 3)])
            # 2) ciclo real: manda resultado (m valores), recebe proximo x (n valores) e converte
            canal.enviar(("N %d" % n).encode("ascii"))
            canal.receber()
            resultado = " ".join(repr(1.0 / (k + 3)) for k in range(m)).encode("ascii")
            def ciclo(i):
                t0 = agora()
                canal.enviar(b"R " + resultado)
                linha = canal.receber()
                x = [float(t) for t in linha[2:].split()]
                if len(x) != n:
                    raise RuntimeError("tamanho errado")
                return (agora() - t0,)
            res["ciclo"] = _estat([t[0] for t in _cronometrar(ciclo, max_rep, orcamento_s / 3)])
            # 3) lote: n+1 pontos de uma vez (gradiente por diferencas finitas)
            k = n + 1
            bloco_res = b"|".join([resultado] * k)
            def lote(i):
                t0 = agora()
                canal.enviar(("LOTE %d" % k).encode("ascii"))
                linha = canal.receber()
                xs = [[float(t) for t in b.split()] for b in linha[3:].split(b"|")]
                canal.enviar(b"RL " + bloco_res)
                canal.receber()
                return (agora() - t0, len(xs))
            res["lote"] = _estat([t[0] for t in _cronometrar(lote, 200, orcamento_s / 3, min_rep=3, aquecimento=1)])
            res["lote_k"] = k
        finally:
            canal.fechar()
    finally:
        try:
            shutil.rmtree(pasta, ignore_errors=True)
        except Exception:
            pass
    return res


# ---------------------------------------------------------------------------
# Relatorio
# ---------------------------------------------------------------------------

def info_ambiente(ctx):
    info = {"python": sys.version.split()[0], "so": platform.platform(),
            "processador": platform.processor() or platform.machine(), "cpus": os.cpu_count()}
    try:
        cp = ctx.ServiceManager.createInstanceWithContext("com.sun.star.configuration.ConfigurationProvider", ctx)
        def ler(caminho, chave):
            try:
                no = cp.createInstanceWithArguments("com.sun.star.configuration.ConfigurationAccess",
                                                    (_pv("nodepath", caminho),))
                return no.getByName(chave)
            except Exception:
                return None
        info["libreoffice"] = "%s %s" % (ler("/org.openoffice.Setup/Product", "ooName") or "LibreOffice",
                                         ler("/org.openoffice.Setup/Product", "ooSetupVersionAboutBox")
                                         or ler("/org.openoffice.Setup/Product", "ooSetupVersion") or "?")
        info["calculo_em_threads"] = ler("/org.openoffice.Office.Calc/Formula/Calculation",
                                         "UseThreadedCalculationForFormulaGroups")
        info["opencl"] = ler("/org.openoffice.Office.Common/Misc", "UseOpenCL")
    except Exception:
        pass
    return info


def _linha_estat(nome, e):
    if not e:
        return "  %-28s -" % nome
    return "  %-28s mediana %-10s min %-10s p90 %-10s" % (nome, _ms(e["mediana"]), _ms(e["min"]), _ms(e["p90"]))


def montar_relatorio(nome_doc, amb, med, canal, modo_execucao):
    L = []
    R = []  # resumo curto para a caixa de mensagem
    L.append("=" * 78)
    L.append("Solver NLP para LibreOffice - Fase 1: medicao do tempo de recalculo")
    L.append("=" * 78)
    L.append("Planilha: %s" % nome_doc)
    L.append("Data: %s   Medicao v%s   Execucao: %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                       VERSAO, modo_execucao))
    L.append("%s | Python %s | %s | %s CPUs" % (amb.get("libreoffice", "?"), amb.get("python"),
                                               amb.get("so"), amb.get("cpus")))
    L.append("Calculo em threads: %s | OpenCL: %s" % (amb.get("calculo_em_threads"), amb.get("opencl")))
    L.append("")
    melhor = None
    if med is not None:
        if "erro" in med:
            L.append("ERRO NA MEDICAO DO RECALCULO:")
            L.append(med["erro"])
            R.append("ERRO na medicao do recalculo:")
            R.append(med["erro"][-600:])
        else:
            L.append("-- Modelo " + "-" * 68)
            L.extend(med["modelo"])
            if med.get("celulas_formula") is not None:
                L.append("Celulas com formula no arquivo: %d" % med["celulas_formula"])
            v, onde = med["violacao_x0"]
            L.append("Ponto atual: violacao maxima das restricoes = %.3g%s"
                     % (v, (" em " + onde) if v > 1e-6 and onde else ""))
            L.append("Recalculo completo inicial (calculateAll): %s" % _ms(med["t_calculateAll_inicial_s"]))
            L.append("")
            L.append("-- Custo de UMA avaliacao (escrever x, recalcular, ler resultados) " + "-" * 10)
            for modo in med["modos"]:
                L.append("%s  [%d repeticoes]" % (modo["titulo"], modo["repeticoes"]))
                L.append(_linha_estat("total por avaliacao", modo["total"]))
                partes = []
                for nome in ("escrita", "recalculo", "leitura"):
                    e = modo[nome]
                    if e and e["mediana"] > 0:
                        partes.append("%s %s" % (nome, _ms(e["mediana"])))
                if partes:
                    L.append("      (medianas: %s)" % ", ".join(partes))
            conf = med.get("conferencia", {})
            L.append("")
            L.append("-- Conferencia contra recalculo completo " + "-" * 37)
            for chave, c in conf.items():
                L.append("  %-12s %s  (diferenca relativa max %.2g em %d pontos)"
                         % (chave, "OK" if c["ok"] else "DIVERGE", c["dif_relativa_max"], c["pontos"]))
            L.append("  Estado original restaurado: %s" % ("sim" if med.get("restaurado_igual") else "NAO - confira!"))

            modos = {m["chave"]: m for m in med["modos"]}
            candidatos = [k for k in ("auto", "calculate") if k in modos and conf.get(k, {}).get("ok")]
            if candidatos:
                melhor = min(candidatos, key=lambda k: modos[k]["total"]["mediana"])
            else:
                melhor = "calculateAll"
            t = modos[melhor]["total"]["mediana"]
            t_fd = modos["dif_finita"]["total"]["mediana"] if conf.get("dif_finita", {}).get("ok") else t
            n = med["n"]
            t_canal = canal["ciclo"]["mediana"] if canal and canal.get("ciclo") else 0.0
            L.append("")
            L.append("-- Estimativas para o solver " + "-" * 49)
            L.append("Modo de recalculo recomendado: %s -> %s por avaliacao%s"
                     % (melhor, _ms(t), (" + %s do canal de texto" % _ms(t_canal)) if t_canal else ""))
            te = t + t_canal
            tg = n * t_fd + t + (t_canal if t_canal else 0.0)
            L.append("  1 gradiente por diferencas finitas (n+1 = %d avaliacoes): %s" % (n + 1, _duracao(tg)))
            L.append("  Linear (extrair coeficientes: n+2 = %d avaliacoes):    %s" % (n + 2, _duracao((n + 2) * te)))
            for it in (30, 100):
                L.append("  Nao linear tipo GRG/SLSQP, %3d iteracoes (~%d aval.):  %s"
                         % (it, it * (n + 3), _duracao(it * (tg + 2 * te))))
            pop = 15 * n
            L.append("  Evolutivo, 1 geracao com populacao 15*n = %d:        %s" % (pop, _duracao(pop * te)))
            L.append("  Evolutivo, populacao 50 x 500 geracoes (25000 aval.):  %s" % _duracao(25000 * te))
            L.append("  (diferencas finitas com escrita de 1 celula: %s por avaliacao)" % _ms(t_fd))
            R.append("Modelo: n = %d variaveis, %d celulas lidas por avaliacao" % (n, med["m"]))
            R.append("Uma avaliacao (modo %s): %s" % (melhor, _ms(t)))
            for chave in ("auto", "calculate", "calculateAll", "dif_finita"):
                if chave in modos:
                    R.append("   %-13s %s" % (chave, _ms(modos[chave]["total"]["mediana"])))
            falhas = [k for k, c in conf.items() if not c["ok"]]
            R.append("Conferencia com recalculo completo: %s" % ("OK" if not falhas else "DIVERGE em " + ", ".join(falhas)))
            R.append("1 gradiente (n+1 aval.): %s" % _duracao(tg))
            R.append("Nao linear, 100 iteracoes: %s" % _duracao(100 * (tg + 2 * te)))
            R.append("Evolutivo, 1 geracao (pop. %d): %s" % (pop, _duracao(pop * te)))
    if canal is not None:
        L.append("")
        L.append("-- Canal de texto com Python externo " + "-" * 41)
        for c in canal.get("candidatos", []):
            extra = ""
            if c.get("scipy"):
                extra = " -> %s" % c["scipy"]
            L.append("  candidato: %s  (%s)%s" % (c["comando"], c.get("versao") or "nao executou", extra))
        if canal.get("erro"):
            L.append("  ERRO: %s" % canal["erro"])
        if canal.get("escolhido"):
            e = canal["escolhido"]
            L.append("  Usado: %s" % e.get("executavel"))
            L.append("  Partida do processo + import do SciPy: %s (so o import: %s)"
                     % (_ms(e.get("t_partida_s")), _ms(e.get("t_import_scipy_s"))))
            L.append(_linha_estat("ida e volta vazia (PING)", canal.get("ping")))
            L.append(_linha_estat("ciclo %d -> %d numeros" % (canal["m"], canal["n"]), canal.get("ciclo")))
            if canal.get("lote"):
                L.append(_linha_estat("lote de %d pontos" % canal["lote_k"], canal.get("lote")))
            R.append("Python externo: %s" % e.get("scipy"))
            if canal.get("ciclo"):
                R.append("Canal de texto: %s por ciclo; partida %s"
                         % (_ms(canal["ciclo"]["mediana"]), _duracao(e.get("t_partida_s") or 0)))
        elif canal.get("erro"):
            R.append("Canal de texto: ERRO - %s" % canal["erro"][-400:])
    L.append("")
    return "\n".join(L), melhor, "\n".join(R)


# ---------------------------------------------------------------------------
# Execucao (menu, macro ou linha de comando)
# ---------------------------------------------------------------------------

def _caminho_saida(doc, sufixo):
    url = doc.getURL() if doc is not None else ""
    if url and url.startswith("file:"):
        caminho = uno.fileUrlToSystemPath(url)
        base = os.path.splitext(caminho)[0]
        return base + sufixo
    pasta = os.path.join(os.path.expanduser("~"), "Documents")
    if not os.path.isdir(pasta):
        pasta = os.path.expanduser("~")
    return os.path.join(pasta, "sem_titulo" + sufixo)


def _nome_doc(doc):
    try:
        url = doc.getURL()
        if url:
            return os.path.basename(uno.fileUrlToSystemPath(url))
        return doc.getTitle()
    except Exception:
        return "?"


def executar(ctx, doc, acao="tudo", modo_execucao="dentro do LibreOffice", saida=None,
             orcamento_s=6.0, progresso=None):
    """Roda a medicao e devolve (texto_do_relatorio, caminho_do_relatorio)."""
    progresso = progresso or (lambda t: None)
    amb = info_ambiente(ctx)
    med, canal = None, None
    n, m = 200, 20
    if acao in ("medir", "tudo"):
        if doc is None or not doc.supportsService("com.sun.star.sheet.SpreadsheetDocument"):
            med = {"erro": "O documento ativo nao e uma planilha do Calc."}
        else:
            try:
                med = Medidor(ctx, doc, orcamento_s=orcamento_s, progresso=progresso).executar()
                n, m = med["n"], max(1, med["m"])
            except ErroModelo as e:
                med = {"erro": str(e)}
            except Exception:
                med = {"erro": traceback.format_exc()}
    elif doc is not None:
        try:
            mm = ler_modelo(doc)
            n, m = mm.n, max(1, mm.m)
        except Exception:
            pass
    if acao in ("canal", "tudo"):
        progresso("Testando o canal com o Python externo...")
        try:
            canal = medir_canal(n=n, m=m)
        except Exception:
            canal = {"erro": traceback.format_exc()}
    texto, melhor, resumo = montar_relatorio(_nome_doc(doc) if doc is not None else "-", amb, med, canal, modo_execucao)
    caminho = saida or _caminho_saida(doc, "_fase1_medicao.txt")
    try:
        brutos = {"ambiente": amb, "recalculo": _para_json(med), "canal": _para_json(canal),
                  "modo_recomendado": melhor, "versao_medicao": VERSAO}
        with open(os.path.splitext(caminho)[0] + ".json", "w", encoding="utf-8") as fh:
            json.dump(brutos, fh, ensure_ascii=False, indent=1)
        # o .txt e gravado por ultimo e de uma vez (quem espera por ele le o arquivo completo)
        with open(caminho + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(texto)
        os.replace(caminho + ".tmp", caminho)
    except Exception:
        caminho = None
    return texto, caminho, resumo


def _para_json(obj):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return {k: _para_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_para_json(v) for v in obj]
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else str(obj)
    if isinstance(obj, (int, str, bool)) or obj is None:
        return obj
    return str(obj)


def _mensagem(ctx, doc, titulo, texto, tipo="infobox"):
    try:
        janela = doc.getCurrentController().getFrame().getContainerWindow()
        tk = ctx.ServiceManager.createInstanceWithContext("com.sun.star.awt.Toolkit", ctx)
        from com.sun.star.awt.MessageBoxType import INFOBOX, ERRORBOX, QUERYBOX
        t = {"infobox": INFOBOX, "errorbox": ERRORBOX, "querybox": QUERYBOX}[tipo]
        botoes = 2 if tipo == "querybox" else 1  # MessageBoxButtons: OK_CANCEL ou OK
        caixa = tk.createMessageBox(janela, t, botoes, titulo, texto)
        r = caixa.execute()
        caixa.dispose()
        return r
    except Exception:
        return 1


def _barra_status(doc):
    try:
        ind = doc.getCurrentController().getStatusIndicator()
        ind.start("Solver - Fase 1", 100)
        return ind
    except Exception:
        return None


def executar_interativo(ctx, doc, acao):
    if acao in ("medir", "tudo"):
        r = _mensagem(ctx, doc, "Solver - Fase 1",
                      "A medicao vai mexer nas celulas variaveis por ate 1 minuto e depois "
                      "restaurar os valores originais.\n\nO LibreOffice vai parecer travado "
                      "enquanto isso. Continuar?", "querybox")
        if r != 1:
            return
    ind = _barra_status(doc)
    def progresso(texto):
        if ind is not None:
            try:
                ind.setText(texto)
            except Exception:
                pass
    try:
        texto, caminho, resumo = executar(ctx, doc, acao, progresso=progresso)
    finally:
        if ind is not None:
            try:
                ind.end()
            except Exception:
                pass
    if caminho:
        resumo += "\n\nRelatorio completo salvo em:\n%s\n\nAbrir o relatorio completo agora?" % caminho
        if _mensagem(ctx, doc, "Solver - Fase 1: resultado", resumo, "querybox") == 1:
            _abrir_relatorio(ctx, caminho)
    else:
        _mensagem(ctx, doc, "Solver - Fase 1: resultado", resumo + "\n\n" + texto)


def _abrir_relatorio(ctx, caminho):
    try:
        desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
        desktop.loadComponentFromURL(uno.systemPathToFileUrl(caminho), "_blank", 0,
                                     (_pv("FilterName", "Text (encoded)"), _pv("FilterOptions", "UTF8")))
    except Exception:
        pass


class Fase1Medicao(unohelper.Base, XJobExecutor):
    """Componente chamado pelo menu da extensao (Addons.xcu)."""

    def __init__(self, ctx):
        self.ctx = ctx

    def trigger(self, arg):
        doc = None
        try:
            if arg.startswith("auto|"):
                # Uso automatizado: auto|<acao>|<url do documento>|<arquivo de saida>
                _, acao, url, saida = arg.split("|", 3)
                self._automatico(acao, url, saida)
                return
            desktop = self.ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", self.ctx)
            doc = desktop.getCurrentComponent()
            executar_interativo(self.ctx, doc, arg or "tudo")
        except Exception:
            _mensagem(self.ctx, doc, "Solver - Fase 1: erro", traceback.format_exc(), "errorbox")

    def _automatico(self, acao, url, saida):
        doc = None
        try:
            if url:
                desktop = self.ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", self.ctx)
                doc = desktop.loadComponentFromURL(url, "_blank", 0, (_pv("Hidden", True),))
            executar(self.ctx, doc, acao, saida=saida)
        except Exception:
            with open(saida + ".tmp", "w", encoding="utf-8") as fh:
                fh.write("ERRO\n" + traceback.format_exc())
            os.replace(saida + ".tmp", saida)
        finally:
            if doc is not None:
                doc.close(True)


# Pontos de entrada como macro (arquivo copiado para user/Scripts/python)
def medir_tudo(*args):
    executar_interativo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument(), "tudo")  # noqa: F821


def medir_recalculo(*args):
    executar_interativo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument(), "medir")  # noqa: F821


def testar_canal(*args):
    executar_interativo(XSCRIPTCONTEXT.getComponentContext(), XSCRIPTCONTEXT.getDocument(), "canal")  # noqa: F821


def automatico(acao, url, saida, orcamento_s=6.0):
    """Para linha de comando (fase1/rodar_headless.py): roda sem janelas e grava em 'saida'."""
    ctx = XSCRIPTCONTEXT.getComponentContext()  # noqa: F821
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    doc = desktop.loadComponentFromURL(url, "_blank", 0, (_pv("Hidden", True),)) if url else None
    try:
        executar(ctx, doc, acao, saida=saida, orcamento_s=float(orcamento_s),
                 modo_execucao="dentro do LibreOffice (linha de comando)")
    finally:
        if doc is not None:
            doc.close(True)
    return saida


g_exportedScripts = (medir_tudo, medir_recalculo, testar_canal)

g_ImplementationHelper = unohelper.ImplementationHelper()
g_ImplementationHelper.addImplementation(Fase1Medicao, NOME_IMPLEMENTACAO, ("com.sun.star.task.Job",))
