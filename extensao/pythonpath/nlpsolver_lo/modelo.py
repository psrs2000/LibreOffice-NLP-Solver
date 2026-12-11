# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Leitura do modelo do Solver salvo na planilha.

O Solver do Excel e o do LibreOffice guardam o modelo em nomes ocultos da
folha: solver_adj (celulas variaveis), solver_opt (objetivo), solver_typ
(1 max, 2 min, 3 valor), solver_val, solver_num e, para cada restricao i,
solver_lhsi / solver_reli / solver_rhsi (rel: 1 <=, 2 =, 3 >=, 4 inteiro,
5 binario, 6 todos diferentes).

O resultado e um Modelo pronto para o solver:
  * x: as celulas variaveis (vetor de n numeros) e seus limites lb/ub;
  * y: as celulas lidas a cada avaliacao (objetivo e o que as restricoes
    precisam), m numeros;
  * linhas: cada elemento de cada restricao vira uma linha "a REL b", onde
    a e b sao fontes: ("x", j), ("y", k) ou ("c", valor constante).
Restricoes que so envolvem variaveis e constantes viram limites (lb/ub).

So biblioteca padrao: roda no Python do LibreOffice.
"""

import math
import re

RELACOES = {1: "<=", 2: "=", 3: ">=", 4: "inteiro", 5: "binário", 6: "todos diferentes"}
MOTORES = {1: "GRG Não Linear", 2: "LP Simplex", 3: "Evolutivo"}
SENTIDOS = {1: "max", 2: "min", 3: "valor"}

FLAG_FORMULA = 16  # com.sun.star.sheet.CellFlags.FORMULA

# Opcoes do solve, guardadas com os nomes do Solver do Excel (o do
# LibreOffice usa alguns dos mesmos): nome -> (chave para o solver, tipo,
# valor padrao, minimo, maximo). Vazio ou >= SEM_LIMITE = sem limite.
SEM_LIMITE = 2147483647
OPCOES = (
    ("solver_tim", "tempo_max", float, None, 0.0, 1e9),
    ("solver_itr", "max_iter", int, None, 1, 1e9),
    ("solver_pre", "tol_restricoes", float, 1e-6, 1e-12, 0.1),
    ("solver_ssz", "populacao", int, 100, 5, 100000),
    ("solver_rsd", "semente", int, 0, 0, 1e9),
    ("solver_mni", "tempo_sem_melhora", float, 30.0, 0.0, 1e9),
    ("solver_cvg", "convergencia", float, 1e-4, 0.0, 1.0),
    ("solver_nlp_pol", "polir", bool, True, None, None),
    ("solver_nlp_ps", "partida_suave", bool, False, None, None),
    ("solver_msl", "multistart", bool, False, None, None),
    ("solver_nlp_mp", "partidas", int, 10, 1, 1000000),
    ("solver_nlp_ld", "liga_desliga", bool, False, None, None),
)


class ErroModelo(Exception):
    """Problema no modelo salvo, com mensagem para o usuario."""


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
        self._coords = None

    @property
    def nome(self):
        return ";".join(a.AbsoluteName for a in self.areas)

    def ler_bruto(self):
        saida = []
        for a in self.areas:
            for linha in a.getDataArray():
                saida.extend(linha)
        return saida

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
            try:
                a.setDataArray(tuple(bloco))
            except Exception:
                # o LibreOffice recusa a escrita em bloco em documento aberto so
                # para leitura (ex.: arquivo travado por outro programa)
                for r, linha in enumerate(bloco):
                    for c, v in enumerate(linha):
                        a.getCellByPosition(c, r).setValue(v)

    def celula(self, k):
        if self._celulas is None:
            self._celulas = []
            for a, (nl, nc) in zip(self.areas, self.formas):
                for r in range(nl):
                    for c in range(nc):
                        self._celulas.append(a.getCellByPosition(c, r))
        return self._celulas[k]

    def coordenadas(self):
        if self._coords is None:
            out = []
            for a in self.areas:
                ra = a.getRangeAddress()
                for r in range(ra.StartRow, ra.EndRow + 1):
                    for c in range(ra.StartColumn, ra.EndColumn + 1):
                        out.append((ra.Sheet, c, r))
            self._coords = out
        return self._coords

    def nomes_celulas(self):
        out = []
        for a, (nl, nc) in zip(self.areas, self.formas):
            for r in range(nl):
                for c in range(nc):
                    out.append(a.getCellByPosition(c, r).AbsoluteName)
        return out

    def tem_formula(self):
        for a in self.areas:
            try:
                if len(a.queryContentCells(FLAG_FORMULA).getRangeAddresses()) > 0:
                    return True
            except Exception:
                return True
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
        nome = m.group(1).replace("''", "'") if m.group(1) else m.group(2)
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


_RE_NOME = re.compile(r"^[A-Za-z_\\][\w.\\?]*$", re.U)


def _nome_definido(doc, texto, folha_padrao):
    """O nome definido citado no texto ("Capacidade", "Folha.Nome" ou
    "Folha!Nome"): (o nome, a folha em que vale) ou None. Sem folha, vale
    primeiro o nome da folha do modelo e depois o da pasta (como no Excel)."""
    s = texto.strip()
    if s.startswith("="):
        s = s[1:].strip()
    try:
        m = _RE_FOLHA.match(s)
        if m:
            nome_folha = m.group(1).replace("''", "'") if m.group(1) else m.group(2)
            if doc.Sheets.hasByName(nome_folha):
                folha = doc.Sheets.getByName(nome_folha)
                nome = m.group(3)
                if _RE_NOME.match(nome) and folha.NamedRanges.hasByName(nome):
                    return folha.NamedRanges.getByName(nome), folha
                return None
        if not _RE_NOME.match(s):
            return None
        if folha_padrao.NamedRanges.hasByName(s):
            return folha_padrao.NamedRanges.getByName(s), folha_padrao
        if doc.NamedRanges.hasByName(s):
            return doc.NamedRanges.getByName(s), folha_padrao
    except Exception:
        pass
    return None


def _resolver_celulas(doc, nomeado, folha_padrao, _fundo=0):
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
        if a is not None:
            areas.append(a)
            continue
        # Um nome definido: o Excel grava assim quando o modelo usa nomes
        # (solver_rhs1 = "Capacidade" ou "Folha1.Capacidade").
        achado = _nome_definido(doc, parte, folha_padrao) if _fundo < 10 else None
        sub = _resolver_celulas(doc, achado[0], achado[1], _fundo + 1) if achado else None
        if sub is None:
            return None
        areas.extend(sub.areas)
    return Celulas(areas) if areas else None


def _numero(texto):
    if texto is None:
        return None
    t = texto.strip().lstrip("=").strip()
    for cand in (t, t.replace(",", ".")):
        try:
            return float(cand)
        except ValueError:
            pass
    return None


# ---------------------------------------------------------------------------
# Modelo
# ---------------------------------------------------------------------------

class Restricao(object):
    def __init__(self, indice, lhs, rel, rhs_celulas, rhs_const, rhs_texto):
        self.indice = indice
        self.lhs = lhs
        self.rel = rel
        self.rhs_celulas = rhs_celulas
        self.rhs_const = rhs_const
        self.rhs_texto = rhs_texto
        self.e_limite = False

    def descricao(self):
        if self.rel in (4, 5, 6):
            rhs = ""
        elif self.rhs_celulas is not None:
            rhs = self.rhs_celulas.nome
        else:
            rhs = repr(self.rhs_const)
        tipo = "limite de variável" if self.e_limite else (
            "restrição" if self.rel in (1, 2, 3) else "tipo de variável")
        return "%s %s %s   [%s]" % (self.lhs.nome, RELACOES.get(self.rel, "?"), rhs, tipo)


class Modelo(object):
    """Modelo do Solver pronto para resolver (ver docstring do modulo)."""

    def descrever(self):
        L = []
        L.append("Folha do modelo: %s" % self.folha)
        obj = self.objetivo.nome if self.objetivo is not None else "(nenhuma)"
        alvo = " = %r" % self.valor_alvo if self.sentido == "valor" else ""
        L.append("Objetivo: %s %s%s" % (self.sentido, obj, alvo))
        L.append("Variáveis: %s  (n = %d)" % (self.variaveis.nome, self.n))
        L.append("Método salvo: %s; não negativas: %s; supor linear: %s"
                 % (MOTORES.get(self.motor, "?%s" % self.motor),
                    "sim" if self.nao_negativo else "não", "sim" if self.linear else "não"))
        L.append("Restrições (%d):" % len(self.restricoes))
        for r in self.restricoes:
            L.append("  %2d) %s" % (r.indice, r.descricao()))
        if self.inteiras:
            L.append("Variáveis inteiras: %d" % len(self.inteiras))
        if getattr(self, "diferentes", None):
            L.append("Grupos 'todos diferentes': %d" % len(self.diferentes))
        L.append("Células lidas por avaliação: %d; linhas de restrição: %d" % (self.m, len(self.linhas)))
        return L

    def para_solver(self):
        """Descricao do problema para o programa externo (so numeros e indices)."""
        return {
            "n": self.n, "m": self.m, "x0": self.x0,
            "lb": self.lb, "ub": self.ub,
            "obj": self.obj_indice, "sentido": self.sentido, "alvo": self.valor_alvo,
            "linhas": [{"rel": l["rel"], "a": l["a"], "b": l["b"]} for l in self.linhas],
            "inteiras": sorted(self.inteiras),
            "diferentes": [list(g) for g in getattr(self, "diferentes", [])],
            "linear": self.linear, "motor": self.motor,
            "nomes_x": self.nomes_x, "nomes_y": self.nomes_y,
            "origem_linhas": [l["origem"] for l in self.linhas],
        }


def _folha_do_modelo(doc):
    folhas = []
    for i in range(doc.Sheets.getCount()):
        f = doc.Sheets.getByIndex(i)
        if f.NamedRanges.hasByName("solver_adj"):
            folhas.append(f)
    try:
        ativa = doc.getCurrentController().getActiveSheet()
        for f in folhas:
            if f.Name == ativa.Name:
                return f
    except Exception:
        pass
    if folhas:
        return folhas[0]
    if doc.NamedRanges.hasByName("solver_adj"):
        try:
            return doc.getCurrentController().getActiveSheet()
        except Exception:
            return doc.Sheets.getByIndex(0)
    raise ErroModelo("Nenhum modelo do Solver foi encontrado nesta planilha (falta o nome "
                     "oculto 'solver_adj'). Defina o modelo no Solver e salve o arquivo.")


def ler_modelo(doc):
    folha = _folha_do_modelo(doc)
    globais = doc.NamedRanges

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
    m.variaveis = _resolver_celulas(doc, obter("solver_adj"), folha)
    if m.variaveis is None:
        raise ErroModelo("Não consegui interpretar as células variáveis: %r" % texto("solver_adj"))
    m.objetivo = _resolver_celulas(doc, obter("solver_opt"), folha)
    if m.objetivo is not None and m.objetivo.n != 1:
        raise ErroModelo("A célula do objetivo deve ser uma só: %s" % m.objetivo.nome)
    m.sentido = SENTIDOS.get(inteiro("solver_typ", 1), "max")
    m.valor_alvo = _numero(texto("solver_val")) or 0.0
    if m.objetivo is None:
        m.sentido = "nenhum"
    m.motor = inteiro("solver_eng", 1)
    m.opcoes = _opcoes(texto)
    m.nao_negativo = inteiro("solver_neg", 1) == 1
    m.linear = inteiro("solver_lin", 2) == 1 or m.motor == 2
    m.avisos = []

    # Variaveis: nao podem ter formula; vazio conta como 0.
    if m.variaveis.tem_formula():
        raise ErroModelo("Há fórmulas nas células variáveis (%s). Elas devem conter só números."
                         % m.variaveis.nome)
    bruto = m.variaveis.ler_bruto()
    m.vazias = [k for k, v in enumerate(bruto) if v == "" or v is None]
    texto_x = [k for k, v in enumerate(bruto) if isinstance(v, str) and v != ""]
    if texto_x:
        raise ErroModelo("Há texto nas células variáveis (%s)." % m.variaveis.nomes_celulas()[texto_x[0]])
    m.x0 = [v if isinstance(v, float) else 0.0 for v in bruto]
    m.n = m.variaveis.n
    m.nomes_x = m.variaveis.nomes_celulas()

    num = inteiro("solver_num", 0)
    m.restricoes = []
    for i in range(1, num + 1):
        lhs = _resolver_celulas(doc, obter("solver_lhs%d" % i), folha)
        rel = inteiro("solver_rel%d" % i, 0)
        if lhs is None:
            raise ErroModelo("Restrição %d: não consegui ler o lado esquerdo (%r)."
                             % (i, texto("solver_lhs%d" % i)))
        rhs_cel, rhs_const, rhs_txt = None, None, None
        if rel in (1, 2, 3):
            rhs_nome = obter("solver_rhs%d" % i)
            rhs_txt = rhs_nome.getContent() if rhs_nome is not None else None
            rhs_cel = _resolver_celulas(doc, rhs_nome, folha)
            if rhs_cel is None:
                rhs_const = _numero(rhs_txt)
                if rhs_const is None and rhs_txt:
                    # Um nome definido que guarda um número (Limite = 100)
                    achado = _nome_definido(doc, rhs_txt, folha)
                    if achado is not None:
                        rhs_const = _numero(achado[0].getContent())
                if rhs_const is None:
                    raise ErroModelo("Restrição %d: lado direito não suportado (%r). Use um número "
                                     "ou uma referência a células." % (i, rhs_txt))
        elif rel not in (4, 5, 6):
            raise ErroModelo("Restrição %d: tipo de relação desconhecido (%r)." % (i, rel))
        m.restricoes.append(Restricao(i, lhs, rel, rhs_cel, rhs_const, rhs_txt))

    _montar(m)
    return m


def _opcoes(texto):
    """Opcoes do solve gravadas na planilha (so as que valem)."""
    op = {}
    for nome, chave, tipo, padrao, minimo, maximo in OPCOES:
        v = _numero(texto(nome))
        if v is None:
            continue
        if tipo is bool:
            if v in (1, 2):
                op[chave] = v == 1
            continue
        if v >= SEM_LIMITE or not (minimo <= v <= maximo):
            continue
        if chave in ("tempo_max", "semente") and v == 0:
            continue
        op[chave] = tipo(v)
    return op


def _montar(m):
    """Monta limites, saidas (y) e linhas de restricao a partir das restricoes."""
    pos_x = {c: j for j, c in enumerate(m.variaveis.coordenadas())}
    n = m.n
    lb = [-math.inf] * n
    ub = [math.inf] * n
    lb_explicito = [False] * n
    inteiras = set()
    diferentes = []

    saidas, deslocamento = [], {}

    def saida(celulas):
        if celulas.nome not in deslocamento:
            deslocamento[celulas.nome] = sum(c.n for c in saidas)
            saidas.append(celulas)
        base = deslocamento[celulas.nome]
        return [("y", base + k) for k in range(celulas.n)]

    if m.objetivo is not None:
        saida(m.objetivo)
        m.obj_indice = 0
    else:
        m.obj_indice = None

    def fontes_lhs(celulas):
        coords = celulas.coordenadas()
        if all(c in pos_x for c in coords):
            return [("x", pos_x[c]) for c in coords]
        return saida(celulas)

    def fontes_rhs(r, quantos):
        if r.rhs_celulas is None:
            return [("c", r.rhs_const)] * quantos
        cel = r.rhs_celulas
        coords = cel.coordenadas()
        if cel.tem_formula():
            fontes = saida(cel)
        elif any(c in pos_x for c in coords):
            valores = cel.ler()
            fontes = [("x", pos_x[c]) if c in pos_x else ("c", v) for c, v in zip(coords, valores)]
        else:
            fontes = [("c", v) for v in cel.ler()]
        if len(fontes) == 1:
            fontes = fontes * quantos
        if len(fontes) != quantos:
            raise ErroModelo("Restrição %d: os dois lados têm tamanhos diferentes (%d e %d células)."
                             % (r.indice, quantos, len(fontes)))
        for f in fontes:
            if f[0] == "c" and (f[1] is None or math.isnan(f[1])):
                raise ErroModelo("Restrição %d: o lado direito tem célula vazia ou com texto (%s)."
                                 % (r.indice, cel.nome))
        return fontes

    linhas = []
    for r in m.restricoes:
        if r.rel in (4, 5):
            coords = r.lhs.coordenadas()
            if not all(c in pos_x for c in coords):
                raise ErroModelo("Restrição %d: 'inteiro'/'binário' só vale para células variáveis."
                                 % r.indice)
            for c in coords:
                j = pos_x[c]
                inteiras.add(j)
                if r.rel == 5:
                    lb[j] = max(lb[j], 0.0) if lb_explicito[j] else 0.0
                    lb_explicito[j] = True
                    ub[j] = min(ub[j], 1.0)
            r.e_limite = True
            continue
        if r.rel == 6:
            # Como no Excel: as N celulas ficam com os inteiros de 1 a N, cada
            # um numa celula (uma permutacao).
            coords = r.lhs.coordenadas()
            if not all(c in pos_x for c in coords):
                raise ErroModelo("Restrição %d: 'todos diferentes' só vale para células variáveis."
                                 % r.indice)
            grupo = [pos_x[c] for c in coords]
            for j in grupo:
                inteiras.add(j)
                lb[j] = max(lb[j], 1.0) if lb_explicito[j] else 1.0
                lb_explicito[j] = True
                ub[j] = min(ub[j], float(len(grupo)))
            diferentes.append(grupo)
            r.e_limite = True
            continue
        a = fontes_lhs(r.lhs)
        b = fontes_rhs(r, len(a))
        if all(f[0] == "x" for f in a) and all(f[0] == "c" for f in b):
            r.e_limite = True
            for (_, j), (_, v) in zip(a, b):
                if r.rel in (1, 2):
                    ub[j] = min(ub[j], v)
                if r.rel in (3, 2):
                    lb[j] = max(lb[j], v) if lb_explicito[j] else v
                    lb_explicito[j] = True
            continue
        rel = RELACOES[r.rel]
        for k, (fa, fb) in enumerate(zip(a, b)):
            linhas.append({"rel": rel, "a": list(fa), "b": list(fb),
                           "origem": "restrição %d, elemento %d" % (r.indice, k + 1)})

    if m.nao_negativo:
        for j in range(n):
            if not lb_explicito[j]:
                lb[j] = 0.0
    for j in range(n):
        if lb[j] > ub[j]:
            raise ErroModelo("A variável %s tem limite inferior (%g) maior que o superior (%g)."
                             % (m.nomes_x[j], lb[j], ub[j]))

    m.lb, m.ub, m.inteiras = lb, ub, inteiras
    m.diferentes = diferentes
    m.saidas = saidas
    m.m = sum(c.n for c in saidas)
    m.linhas = linhas
    nomes_y = []
    for c in saidas:
        nomes_y.extend(c.nomes_celulas())
    m.nomes_y = nomes_y


# ---------------------------------------------------------------------------
# O modelo como texto (para a janela do modelo): ler, conferir e gravar
# ---------------------------------------------------------------------------

NOME_OCULTO = 16  # com.sun.star.sheet.NamedRangeFlag.HIDDEN


class ModeloTexto(object):
    """O modelo do jeito que fica nos nomes ocultos, como texto.

    restricoes: lista de (lado esquerdo, relacao 1..6, lado direito); o lado
    direito e vazio para inteiro, binario e todos diferentes."""

    def __init__(self, folha=""):
        self.folha = folha
        self.objetivo = ""
        self.sentido = 1  # 1 max, 2 min, 3 valor
        self.valor = ""
        self.variaveis = ""
        self.restricoes = []
        self.nao_negativo = True
        self.motor = 1
        self.motor_lido = None
        self.existia = False
        self.opcoes = opcoes_padrao()

    def copia(self):
        c = ModeloTexto(self.folha)
        c.__dict__.update(self.__dict__)
        c.restricoes = list(self.restricoes)
        c.opcoes = dict(self.opcoes)
        return c


def mostrar_numero(v):
    """Numero para um campo da janela (virgula decimal)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return v
    if float(v) == int(v) and abs(v) < 1e15:
        return str(int(v))
    if 1e-12 <= abs(v) < 1:
        return ("%.12f" % v).rstrip("0").replace(".", ",")
    return ("%.10g" % v).replace(".", ",")


def opcoes_padrao():
    """Opcoes como texto para a janela (chave -> texto, ou bool)."""
    return {chave: (padrao if tipo is bool else mostrar_numero(padrao))
            for _, chave, tipo, padrao, _, _ in OPCOES}


def _folha_para_editar(doc):
    try:
        return _folha_do_modelo(doc)
    except ErroModelo:
        try:
            return doc.getCurrentController().getActiveSheet()
        except Exception:
            return doc.Sheets.getByIndex(0)


def ler_texto(doc):
    """Le o modelo salvo como texto (sem conferir nada). Sem modelo, devolve
    um modelo vazio para a folha ativa."""
    folha = _folha_para_editar(doc)
    globais = doc.NamedRanges

    def texto(nome):
        for colecao in (folha.NamedRanges, globais):
            if colecao.hasByName(nome):
                return colecao.getByName(nome).getContent().strip()
        return None

    def inteiro(nome, padrao):
        v = _numero(texto(nome))
        return int(v) if v is not None else padrao

    mt = ModeloTexto(folha.Name)
    mt.existia = texto("solver_adj") is not None
    if not mt.existia:
        return mt
    mt.objetivo = texto("solver_opt") or ""
    mt.sentido = inteiro("solver_typ", 1)
    if mt.sentido not in (1, 2, 3):
        mt.sentido = 1
    mt.valor = texto("solver_val") or ""
    if mt.sentido != 3 and _numero(mt.valor) == 0:
        mt.valor = ""
    mt.variaveis = texto("solver_adj") or ""
    mt.nao_negativo = inteiro("solver_neg", 1) == 1
    mt.motor = inteiro("solver_eng", 1)
    if mt.motor not in (1, 2, 3):
        mt.motor = 1
    if mt.motor == 1 and inteiro("solver_lin", 2) == 1:
        mt.motor = 2
    mt.motor_lido = mt.motor
    mt.opcoes.update({k: (v if isinstance(v, bool) else mostrar_numero(v)) for k, v in _opcoes(texto).items()})
    for i in range(1, inteiro("solver_num", 0) + 1):
        rel = inteiro("solver_rel%d" % i, 1)
        rhs = "" if rel in (4, 5, 6) else (texto("solver_rhs%d" % i) or "")
        mt.restricoes.append((texto("solver_lhs%d" % i) or "", rel, rhs))
    return mt


def _normalizar_ref(doc, texto, folha, uma_celula=False):
    """Devolve (texto normalizado, Celulas) ou levanta ErroModelo."""
    partes = _separar_referencias(texto)
    if not partes:
        raise ErroModelo("vazio")
    areas, textos = [], []
    for p in partes:
        a = _area_por_texto(doc, p, folha)
        if a is not None:
            areas.append(a)
            textos.append(a.AbsoluteName)
            continue
        # Um nome definido (como os modelos do Excel que usam nomes): fica o nome.
        achado = _nome_definido(doc, p, folha)
        sub = _resolver_celulas(doc, achado[0], achado[1]) if achado else None
        if sub is None:
            raise ErroModelo("não entendi a referência %r" % p)
        areas.extend(sub.areas)
        textos.append(p.strip().lstrip("=").strip())
    cel = Celulas(areas)
    if uma_celula and cel.n != 1:
        raise ErroModelo("deve ser uma célula só (%s tem %d)" % (cel.nome, cel.n))
    return "~".join(textos), cel


def descrever_restricao(lhs, rel, rhs):
    if rel in (4, 5, 6):
        return "%s   %s" % (lhs, RELACOES.get(rel, "?"))
    return "%s   %s   %s" % (lhs, RELACOES.get(rel, "?"), rhs)


def conferir_texto(doc, mt):
    """Confere o modelo digitado e devolve (copia normalizada, lista de erros).
    Os erros sao frases para o usuario; a copia so vale se nao houver erro."""
    folha = doc.Sheets.getByName(mt.folha)
    novo = mt.copia()
    erros = []

    if mt.objetivo.strip():
        try:
            novo.objetivo, _ = _normalizar_ref(doc, mt.objetivo, folha, uma_celula=True)
        except ErroModelo as e:
            erros.append("Objetivo: %s." % e)
    else:
        novo.objetivo = ""
    if mt.sentido == 3:
        v = _numero(mt.valor)
        if v is None:
            erros.append("Valor desejado do objetivo: digite um número.")
        else:
            novo.valor = repr(v) if v != int(v) else str(int(v))
    pos_x = set()
    if not mt.variaveis.strip():
        erros.append("Células variáveis: escolha as células que o solver pode mudar.")
    else:
        try:
            novo.variaveis, cel = _normalizar_ref(doc, mt.variaveis, folha)
            pos_x = set(cel.coordenadas())
            if cel.tem_formula():
                erros.append("Células variáveis: %s tem fórmulas; as variáveis devem conter só números."
                             % cel.nome)
        except ErroModelo as e:
            erros.append("Células variáveis: %s." % e)

    novas = []
    for i, (lhs, rel, rhs) in enumerate(mt.restricoes, 1):
        try:
            nl, cl = _normalizar_ref(doc, lhs, folha)
        except ErroModelo as e:
            erros.append("Restrição %d, célula: %s." % (i, e))
            novas.append((lhs, rel, rhs))
            continue
        if rel in (4, 5, 6):
            if pos_x and not all(c in pos_x for c in cl.coordenadas()):
                erros.append("Restrição %d: '%s' só vale para células variáveis." % (i, RELACOES[rel]))
            novas.append((nl, rel, ""))
            continue
        v = _numero(rhs)
        if v is not None:
            novas.append((nl, rel, repr(v) if v != int(v) else str(int(v))))
            continue
        if not rhs.strip():
            erros.append("Restrição %d: falta o valor (um número ou células)." % i)
            novas.append((nl, rel, rhs))
            continue
        try:
            nr, cr = _normalizar_ref(doc, rhs, folha)
        except ErroModelo as e:
            erros.append("Restrição %d, valor: %s." % (i, e))
            novas.append((nl, rel, rhs))
            continue
        if cr.n != 1 and cr.n != cl.n:
            erros.append("Restrição %d: os dois lados têm tamanhos diferentes (%d e %d células)."
                         % (i, cl.n, cr.n))
        novas.append((nl, rel, nr))
    novo.restricoes = novas
    novo.opcoes, erros_op = conferir_opcoes(mt.opcoes)
    erros.extend(erros_op)
    return novo, erros


NOMES_OPCOES = {
    "tempo_max": "Tempo máximo", "max_iter": "Iterações máximas", "tol_restricoes": "Precisão das restrições",
    "populacao": "Tamanho da população", "semente": "Semente aleatória",
    "tempo_sem_melhora": "Tempo máximo sem melhora", "convergencia": "Convergência",
    "partidas": "Partidas do Multistart",
}


def conferir_opcoes(opcoes):
    """Confere as opcoes digitadas; devolve (opcoes normalizadas, erros).
    Normalizadas: numero como texto com ponto decimal, "" para sem limite."""
    novas, erros = {}, []
    for _, chave, tipo, padrao, minimo, maximo in OPCOES:
        v = opcoes.get(chave, padrao)
        if tipo is bool:
            novas[chave] = bool(v)
            continue
        texto = ("" if v is None else str(v)).strip()
        if not texto:
            if chave in ("tempo_max", "max_iter"):
                novas[chave] = ""
                continue
            texto = repr(padrao)
        n = _numero(texto)
        if n is None or not (minimo <= n <= maximo) or (tipo is int and n != int(n)):
            erros.append("%s: digite %s entre %s e %s." % (
                NOMES_OPCOES[chave], "um número inteiro" if tipo is int else "um número",
                mostrar_numero(minimo), mostrar_numero(maximo)))
            novas[chave] = texto
            continue
        novas[chave] = _texto_numero(n, tipo)
    return novas, erros


def _texto_numero(n, tipo=float):
    """Numero para gravar num nome, sem expoente (0.000001, como o Excel e o
    LibreOffice guardam): assim um modelo sem mudancas nao regrava nada."""
    if tipo is int or n == int(n):
        return str(int(n))
    texto = repr(float(n))
    if "e" not in texto.lower():
        return texto
    for casas in range(1, 40):  # a menor quantidade de casas que da o mesmo numero
        texto = "%.*f" % (casas, n)
        if float(texto) == n:
            return texto
    return repr(n)


def gravar_texto(doc, mt):
    """Grava o modelo (ja conferido) nos nomes ocultos da folha, como o
    Solver do Excel e o do LibreOffice. Restricoes antigas que sobraram sao
    apagadas; os outros nomes solver_* (opcoes do Excel ou do LibreOffice)
    ficam como estavam. Devolve quantos nomes mudaram.

    So mexe nos nomes que mudaram, e com a tela, os graficos e a lista de
    nomes travados: no Windows, com um grafico a vista, cada nome gravado
    custava ~0,1 s (2,7 s para o modelo da carteira)."""
    from .avaliador import destravar_graficos, travar_graficos
    folha = doc.Sheets.getByName(mt.folha)
    nomes = folha.NamedRanges
    doc.lockControllers()
    doc.addActionLock()
    graficos = travar_graficos(doc)
    try:
        nomes.addActionLock()
        travou_nomes = True
    except Exception:
        travou_nomes = False
    try:
        return _gravar_nomes(folha, nomes, mt)
    finally:
        if travou_nomes:
            try:
                nomes.removeActionLock()
            except Exception:
                pass
        destravar_graficos(graficos)
        doc.removeActionLock()
        doc.unlockControllers()


def _gravar_nomes(folha, nomes, mt):
    from com.sun.star.table import CellAddress
    base = CellAddress()
    base.Sheet = folha.getRangeAddress().Sheet
    base.Column = 0
    base.Row = 0
    mudou = [0]

    def por(nome, conteudo):
        if nomes.hasByName(nome):
            nr = nomes.getByName(nome)
            ref = nr.getReferencePosition()
            mesma_base = (ref.Sheet, ref.Column, ref.Row) == (base.Sheet, 0, 0)
            if mesma_base and nr.getContent() == conteudo:
                return
            nr.setContent(conteudo)
            if not mesma_base:
                nr.setReferencePosition(base)
        else:
            nomes.addNewByName(nome, conteudo, base, NOME_OCULTO)
        mudou[0] += 1

    def tirar(nome):
        if nomes.hasByName(nome):
            nomes.removeByName(nome)
            mudou[0] += 1

    if mt.objetivo:
        por("solver_opt", mt.objetivo)
    else:
        tirar("solver_opt")
    por("solver_typ", str(mt.sentido))
    if mt.sentido == 3:
        por("solver_val", mt.valor or "0")
    else:
        tirar("solver_val")  # como o LibreOffice: sem "Valor de" quando nao e usado
    por("solver_adj", mt.variaveis)
    por("solver_neg", "1" if mt.nao_negativo else "2")
    por("solver_eng", str(mt.motor))
    por("solver_lin", "1" if mt.motor == 2 else "2")
    if mt.motor_lido is not None and mt.motor != mt.motor_lido:
        # O Solver do LibreOffice guarda tambem o nome do seu motor; se o
        # metodo mudou aqui, sem isso ele continuaria mostrando o antigo.
        tirar("solver_lo_eng")
    for nome, chave, tipo, padrao, _, _ in OPCOES:
        v = mt.opcoes.get(chave, padrao)
        if tipo is bool:
            por(nome, "1" if v else "2")
        elif v in ("", None):
            por(nome, str(SEM_LIMITE))  # como o Excel grava "sem limite"
        else:
            por(nome, str(v))
    por("solver_num", str(len(mt.restricoes)))
    for i, (lhs, rel, rhs) in enumerate(mt.restricoes, 1):
        por("solver_lhs%d" % i, lhs)
        por("solver_rel%d" % i, str(rel))
        if rel in (4, 5, 6):
            # O lado direito nao conta para esses tipos; grava o nome, como o Excel.
            por("solver_rhs%d" % i, {4: '"integer"', 5: '"binary"', 6: '"AllDifferent"'}[rel])
        else:
            por("solver_rhs%d" % i, rhs)
    sobras = [n for n in nomes.getElementNames()
              if re.match(r"^solver_(lhs|rel|rhs)(\d+)$", n)
              and int(re.match(r"^solver_(?:lhs|rel|rhs)(\d+)$", n).group(1)) > len(mt.restricoes)]
    for n in sobras:
        tirar(n)
    mt.motor_lido = mt.motor
    mt.existia = True
    return mudou[0]
