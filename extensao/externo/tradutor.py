# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Traduz as formulas de uma planilha para NumPy.

Recebe as formulas (no formato do Excel: SUM(A1,B2), Folha!A1) e os valores
das folhas, as celulas variaveis e as celulas de saida (objetivo e
restricoes). Usado pelo Solver NLP do ONLYOFFICE e pelo do LibreOffice; onde
os dois programas calculam diferente, usar_dialeto() escolhe qual imitar. Acha as celulas de que as saidas dependem, separa as que mudam
com as variaveis (essas sao traduzidas) das que nao mudam (essas usam o valor
da planilha) e avalia K pontos de uma vez: cada celula vira um vetor de K
valores.

Formula ou funcao que nao sabe traduzir: NaoSuportado (quem chama volta a
avaliar pela planilha).
"""
import heapq
import math
import re

import numpy as np


class NaoSuportado(Exception):
    pass


# Quem le a planilha pode mandar so as formulas de que as saidas dependem; as
# outras vem com este texto, e a traducao e recusada se precisar de alguma.
NAO_LIDA = "=FORMULA_NAO_LIDA_PELO_SOLVER("


# -- enderecos ------------------------------------------------------------------
def col_num(letras):
    n = 0
    for ch in letras.upper():
        n = n * 26 + ord(ch) - 64
    return n


def col_letras(n):
    t = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        t = chr(65 + r) + t
    return t


_CEL = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)$")


def celula(txt):
    m = _CEL.match(txt)
    if not m:
        raise NaoSuportado("referencia: " + txt)
    return int(m.group(2)), col_num(m.group(1))


def area(txt, folha_padrao):
    """'Folha'!$A$1:$B$2 -> (folha, l1, c1, l2, c2), linhas e colunas a partir de 1."""
    txt = txt.strip().lstrip("=")
    folha = folha_padrao
    if "!" in txt:
        folha, txt = txt.rsplit("!", 1)
        if folha.startswith("'"):
            folha = folha[1:-1].replace("''", "'")
    partes = txt.split(":")
    l1, c1 = celula(partes[0])
    l2, c2 = celula(partes[1]) if len(partes) > 1 else (l1, c1)
    return folha, min(l1, l2), min(c1, c2), max(l1, l2), max(c1, c2)


# -- leitura das formulas ------------------------------------------------------------
_TOKEN = re.compile(r"""
    (?P<esp>\s+)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<err>\#(?:NULL!|DIV/0!|VALUE!|REF!|NAME\?|NUM!|N/A))
  | (?P<func>(?:_xlfn\.|_xlws\.)*[^\W\d][\w.]*)\(
  | (?P<ref>(?:(?:'(?:[^']|'')+'|[^\W\d][\w.]*)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)(?![\w(])
  | (?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<nome>[^\W\d][\w.]*)
  | (?P<op><>|<=|>=|[-+*/^&=<>%(),;{}])
""", re.X)


def tokens(formula):
    pos, out = 0, []
    while pos < len(formula):
        m = _TOKEN.match(formula, pos)
        if not m:
            raise NaoSuportado("nao entendi a formula perto de: " + formula[pos:pos + 20])
        pos = m.end()
        tipo = m.lastgroup
        if tipo == "esp":
            continue
        out.append((tipo, m.group(tipo)))
    out.append(("fim", None))
    return out


class _Leitor:
    """Analisador descendente; precedencia do Excel (o menos unario liga mais que ^)."""

    def __init__(self, formula, folha, canon=None, nomes=None, prof=0):
        self.t = tokens(formula)
        self.i = 0
        self.folha = folha
        self.canon = canon or (lambda f: f)
        self.nomes = nomes      # nome definido -> (texto, folha), ou None
        self.prof = prof

    def ver(self):
        return self.t[self.i]

    def pegar(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def esperar(self, op):
        tok = self.pegar()
        if tok != ("op", op):
            raise NaoSuportado("esperava %r, veio %r" % (op, tok[1]))

    def ler(self):
        no = self.comparacao()
        if self.ver()[0] != "fim":
            raise NaoSuportado("sobrou: %r" % (self.ver()[1],))
        return no

    def comparacao(self):
        a = self.concat()
        while self.ver()[0] == "op" and self.ver()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.pegar()[1]
            a = ("bin", op, a, self.concat())
        return a

    def concat(self):
        a = self.soma()
        while self.ver() == ("op", "&"):
            self.pegar()
            a = ("bin", "&", a, self.soma())
        return a

    def soma(self):
        a = self.produto()
        while self.ver()[0] == "op" and self.ver()[1] in ("+", "-"):
            op = self.pegar()[1]
            a = ("bin", op, a, self.produto())
        return a

    def produto(self):
        a = self.potencia()
        while self.ver()[0] == "op" and self.ver()[1] in ("*", "/"):
            op = self.pegar()[1]
            a = ("bin", op, a, self.potencia())
        return a

    def potencia(self):
        a = self.porcento()
        while self.ver() == ("op", "^"):
            self.pegar()
            a = ("bin", "^", a, self.porcento())
        return a

    def porcento(self):
        a = self.unario()
        while self.ver() == ("op", "%"):
            self.pegar()
            a = ("bin", "/", a, ("num", 100.0))
        return a

    def unario(self):
        if self.ver()[0] == "op" and self.ver()[1] in ("-", "+"):
            op = self.pegar()[1]
            a = self.unario()
            return ("neg", a) if op == "-" else a
        return self.primario()

    def primario(self):
        tipo, v = self.pegar()
        if tipo == "num":
            return ("num", float(v))
        if tipo == "str":
            return ("str", v[1:-1].replace('""', '"'))
        if tipo == "err":
            return ("err", v)
        if tipo == "ref":
            a = area(v, self.folha)
            return ("ref", self.canon(a[0])) + a[1:]
        if tipo == "nome":
            if v.upper() in ("TRUE", "FALSE"):
                return ("bool", v.upper() == "TRUE")
            d = self.nomes(v, self.folha) if self.nomes else None
            if d is None:
                raise NaoSuportado("nome definido: " + v)
            if self.prof > 10:
                raise NaoSuportado("nome definido que se repete: " + v)
            texto, folha = d
            texto = texto.strip()
            return _Leitor(texto[1:] if texto.startswith("=") else texto, folha or self.folha,
                           self.canon, self.nomes, self.prof + 1).ler()
        if tipo == "func":
            nome = re.sub(r"^(?:_xlfn\.|_xlws\.)+", "", v).upper()
            args = []
            if self.ver() != ("op", ")"):
                while True:
                    if self.ver()[0] == "op" and self.ver()[1] in (",", ";", ")"):
                        args.append(("vazio",))
                    else:
                        args.append(self.comparacao())
                    if self.ver()[0] == "op" and self.ver()[1] in (",", ";"):
                        self.pegar()
                        continue
                    break
            self.esperar(")")
            return ("f", nome, args)
        if (tipo, v) == ("op", "("):
            a = self.comparacao()
            self.esperar(")")
            return a
        raise NaoSuportado("nao sei ler %r" % (v,))


def ler_formula(formula, folha, canon=None, nomes=None):
    return _Leitor(formula[1:] if formula.startswith("=") else formula, folha, canon, nomes).ler()


def refs(no, acc):
    if no[0] == "ref":
        acc.append(no[1:])
    elif no[0] == "f":
        for a in no[2]:
            refs(a, acc)
    elif no[0] == "bin":
        refs(no[2], acc)
        refs(no[3], acc)
    elif no[0] == "neg":
        refs(no[1], acc)
    return acc


# Programa cuja planilha a traducao tem que imitar nos casos em que eles diferem
# (TETO de negativo, PISO com fator 0, MEDIA.GEOMETRICA de negativos...).
DIALETO = "onlyoffice"


def usar_dialeto(nome):
    """'onlyoffice' ou 'libreoffice'."""
    global DIALETO
    if nome not in ("onlyoffice", "libreoffice"):
        raise ValueError(nome)
    DIALETO = nome


def _lo():
    return DIALETO == "libreoffice"


# -- valores durante a avaliacao -------------------------------------------------------
# escalar: float, str, bool ou None (vazia); vetor: ndarray (K,) de float ou bool.
VAZIA = None


def _num(v):
    """Valor de celula usado numa conta (+, *, ...): vazia vira 0."""
    if v is VAZIA:
        return 0.0
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return math.nan   # #VALUE!
    if isinstance(v, np.ndarray) and v.dtype == bool:
        return v.astype(float)
    return v


def _e_numero(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)) or (
        isinstance(v, np.ndarray) and v.dtype != bool)


class Folhas:
    """As folhas lidas da planilha: formulas e valores da area usada de cada uma.

    folhas: {nome: {"end": "A1:HC1126", "formulas": [[...]], "valores": [[...]]}}
    (as do ONLYOFFICE vem do GetFormula/GetValue; as do LibreOffice, da
    extensao, ja no formato do Excel). Os nomes de folha nas
    referencias nao diferenciam maiusculas (como no Excel).
    """

    def __init__(self, folhas, definidos=None):
        self.f = {}
        for nome, d in folhas.items():
            _, l1, c1, _, _ = area(d["end"], nome)
            F, V = d["formulas"], d["valores"]
            if F and not isinstance(F[0], list):
                F, V = [F], [V]
            self.f[nome] = (l1, c1, F, V)
        self.mapa = {nome.upper(): nome for nome in self.f}
        # nomes definidos (os da folha valem antes dos da pasta): (folha ou None, NOME) -> (texto, folha)
        self.definidos = {}
        for d in definidos or []:
            nome, folha, ref = str(d.get("nome") or ""), d.get("folha"), d.get("ref")
            if "!" in nome:
                folha, nome = nome.rsplit("!", 1)
                folha = folha[1:-1].replace("''", "'") if folha.startswith("'") else folha
            if nome and ref not in (None, ""):
                folha = self.canon(folha) if folha else None
                self.definidos[(folha, nome.upper())] = (str(ref), folha)

    def definido(self, nome, folha):
        """Texto e folha de um nome definido usado numa formula da 'folha'; None se nao ha."""
        u = nome.upper()
        d = self.definidos.get((folha, u)) or self.definidos.get((None, u))
        if d is None:
            outros = [v for (f, n), v in self.definidos.items() if n == u]
            d = outros[0] if len(outros) == 1 else None
        return d

    def __contains__(self, nome):
        return nome in self.f

    def canon(self, nome):
        return nome if nome in self.f else self.mapa.get(nome.upper(), nome)

    def bruto(self, k):
        """(texto da formula ou do valor, valor); celula vazia: ("", VAZIA)."""
        folha, l, c = k
        if folha not in self.f:
            raise NaoSuportado("folha que nao li: " + folha)
        l0, c0, F, V = self.f[folha]
        i, j = l - l0, c - c0
        if i < 0 or j < 0 or i >= len(F) or j >= len(F[i]):
            return "", VAZIA
        v = V[i][j]
        f = F[i][j]
        if (v == "" or v is None) and not (isinstance(f, str) and f.startswith("=")):
            v = VAZIA
        return f, v

    def e_formula(self, k):
        f = self.bruto(k)[0]
        return isinstance(f, str) and f.startswith("=")

    def valor(self, k):
        v = self.bruto(k)[1]
        if isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        return v

    def area(self, txt, folha_padrao):
        a = area(txt, folha_padrao)
        return (self.canon(a[0]),) + a[1:]


class Modelo:
    """Planilha traduzida: avalia as saidas para K pontos de uma vez.

    folhas: Folhas (ou o dicionario que Folhas recebe).
    variaveis: lista de enderecos (ex.: ["Dados!B1:GN1"]); saidas idem.
    """

    def __init__(self, folhas, variaveis, saidas, folha_padrao):
        self.folhas = folhas if isinstance(folhas, Folhas) else Folhas(folhas)
        fp = self.folhas.canon(folha_padrao)
        self.var = [k for a in variaveis for k in self._celulas(self.folhas.area(a, fp), todas=True)]
        self.saidas = [k for a in saidas for k in self._celulas(self.folhas.area(a, fp), todas=True)]
        self.ivar = {k: i for i, k in enumerate(self.var)}
        self._montar()

    # -- leitura das celulas da planilha
    def _bruto(self, k):
        return self.folhas.bruto(k)

    def _celulas(self, a, todas=False):
        """Chaves das celulas de uma area; sem 'todas', so as nao vazias (as vazias nao dependem de nada)."""
        folha, l1, c1, l2, c2 = a
        if not todas and folha in self.folhas:
            l0, c0, F, _ = self.folhas.f[folha]
            l2 = min(l2, l0 + len(F) - 1)
            c2 = min(c2, c0 + len(F[0]) - 1)
        out = []
        for l in range(l1, l2 + 1):
            for c in range(c1, c2 + 1):
                k = (folha, l, c)
                if todas or self._bruto(k)[1] is not VAZIA or self._e_formula(k):
                    out.append(k)
        return out

    def _e_formula(self, k):
        return self.folhas.e_formula(k)

    # -- grafo de dependencias
    def _montar(self):
        self.arvores = {}       # chave -> arvore da formula
        self.precede = {}       # chave -> celulas de que depende
        pilha = list(self.saidas)
        vistas = set()
        while pilha:
            k = pilha.pop()
            if k in vistas:
                continue
            vistas.add(k)
            if k in self.ivar or not self._e_formula(k):
                continue
            txt = self._bruto(k)[0]
            if txt.startswith(NAO_LIDA):
                raise NaoSuportado("formula que nao foi lida: " + self.nome(k))
            arv = ler_formula(txt, k[0], self.folhas.canon, self.folhas.definido)
            self.arvores[k] = arv
            ps = []
            for a in refs(arv, []):
                ps.extend(self._celulas(a))
            self.precede[k] = ps
            pilha.extend(ps)
        # quais mudam com as variaveis, em ordem de calculo
        self.muda = {}
        ordem = []
        for k0 in list(self.arvores) + self.saidas:
            if k0 in self.muda:
                continue
            pilha = [(k0, False)]
            while pilha:
                k, pronto = pilha.pop()
                if k in self.muda and not pronto:
                    continue
                if k in self.ivar:
                    self.muda[k] = True
                    continue
                if k not in self.arvores:
                    self.muda[k] = False
                    continue
                if pronto:
                    self.muda[k] = any(self.muda[p] for p in self.precede[k])
                    if self.muda[k]:
                        ordem.append(k)
                    continue
                self.muda[k] = None    # visitando (ciclo = referencia circular)
                pilha.append((k, True))
                for p in self.precede[k]:
                    if p not in self.muda:
                        pilha.append((p, False))
                    elif self.muda[p] is None:
                        raise NaoSuportado("referencia circular em %s" % self.nome(p))
        self.ordem = ordem
        # as que mudam: o valor no ponto inicial tem que ser numero (texto e logico: ainda nao)
        for k in ordem:
            v = self._bruto(k)[1]
            if not _e_numero(v):
                raise NaoSuportado("celula que muda com as variaveis e nao e numero: %s = %r" % (self.nome(k), v))
        self.n_traduzidas = len(ordem)
        self.n_constantes = sum(1 for k in self.arvores if not self.muda[k])
        self._programar()

    def nome(self, k):
        return "%s!%s%d" % (k[0], col_letras(k[2]), k[1])

    # -- compilacao: arvore -> funcao(estado) -> valor
    def _valor_const(self, k):
        return self.folhas.valor(k)

    def _compilar(self, no):
        tipo = no[0]
        if tipo == "num":
            v = no[1]
            return lambda e: v
        if tipo == "str":
            v = no[1]
            return lambda e: v
        if tipo == "bool":
            v = no[1]
            return lambda e: v
        if tipo == "err":
            return lambda e: math.nan
        if tipo == "vazio":
            return lambda e: VAZIA
        if tipo == "ref":
            folha, l1, c1, l2, c2 = no[1:]
            if l1 == l2 and c1 == c2:
                k = (folha, l1, c1)
                if self.muda.get(k):
                    i = self.indice[k]
                    return lambda e: e.D[i]
                v = self._valor_const(k)
                return lambda e: v
            return self._compilar_faixa(no[1:])
        if tipo == "neg":
            a = self._compilar(no[1])
            if self._e_matriz(no[1]):
                def menos(e):
                    v = _m(e, a(e))
                    return _Matriz(-_cru(v), v.forma)
                return menos
            return lambda e: -_num(a(e))
        if tipo == "bin":
            if self._e_matriz(no):
                return self._compilar_bin_matriz(no[1], self._compilar(no[2]), self._compilar(no[3]))
            return self._compilar_bin(no[1], self._compilar(no[2]), self._compilar(no[3]))
        if tipo == "f":
            return self._compilar_funcao(no[1], no[2])
        raise NaoSuportado(str(tipo))

    def _varia(self, no):
        """O no depende das variaveis?"""
        t = no[0]
        if t == "ref":
            folha, l1, c1, l2, c2 = no[1:]
            return any(self.muda.get((folha, l, c)) for l in range(l1, l2 + 1) for c in range(c1, c2 + 1))
        if t == "neg":
            return self._varia(no[1])
        if t == "bin":
            return self._varia(no[2]) or self._varia(no[3])
        if t == "f":
            return any(self._varia(a) for a in no[2])
        return False

    def _e_matriz(self, no):
        """O no da uma area de valores (conta com area), e nao um numero."""
        t = no[0]
        if t == "ref":
            return not (no[2] == no[4] and no[3] == no[5])
        if t == "neg":
            return self._e_matriz(no[1])
        if t == "bin":
            return no[1] != "&" and (self._e_matriz(no[2]) or self._e_matriz(no[3]))
        if t == "f":
            return no[1] in _F_MATRIZ and any(self._e_matriz(a) for a in no[2])
        return False

    def _compilar_bin_matriz(self, op, a, b):
        fn = {"+": np.add, "-": np.subtract, "*": np.multiply, "/": _dividir, "^": _potencia}.get(op)

        def conta(e):
            x, y = _m(e, a(e)), _m(e, b(e))
            mx, my = isinstance(x, _Matriz), isinstance(y, _Matriz)
            if mx and my and x.forma != y.forma:
                raise NaoSuportado("conta com areas de tamanhos diferentes")
            forma = x.forma if mx else y.forma
            if fn is not None:
                with np.errstate(all="ignore"):
                    return _Matriz(fn(_cru(x), _cru(y)), forma)
            # comparacao: com texto, celula a celula como no Excel
            if isinstance(y, str) or isinstance(x, str):
                fa, txt, antes = (a(e), y, True) if isinstance(y, str) else (b(e), x, False)
                if not isinstance(fa, _FaixaCompilada):
                    raise NaoSuportado("comparacao de texto com conta de areas")
                return _Matriz(fa.mascara_texto(op, txt, antes), forma)
            return _Matriz(_CMP[op](_cru(x), _cru(y)), forma)
        return conta

    def _compilar_faixa(self, a):
        folha, l1, c1, l2, c2 = a
        posicoes = [(folha, l, c) for l in range(l1, l2 + 1) for c in range(c1, c2 + 1)]
        forma = (l2 - l1 + 1, c2 - c1 + 1)
        return _FaixaCompilada(self, forma, posicoes)

    def _compilar_bin(self, op, a, b):
        if op == "+":
            return lambda e: _num(a(e)) + _num(b(e))
        if op == "-":
            return lambda e: _num(a(e)) - _num(b(e))
        if op == "*":
            return lambda e: _num(a(e)) * _num(b(e))
        if op == "/":
            return lambda e: _dividir(_num(a(e)), _num(b(e)))
        if op == "^":
            return lambda e: _potencia(_num(a(e)), _num(b(e)))
        if op == "&":
            def concat(e):
                x, y = a(e), b(e)
                if isinstance(x, np.ndarray) or isinstance(y, np.ndarray):
                    raise NaoSuportado("& com valor que muda")
                return _texto(x) + _texto(y)
            return concat
        cmp = {"=": np.equal, "<>": np.not_equal, "<": np.less, ">": np.greater,
               "<=": np.less_equal, ">=": np.greater_equal}[op]

        def comparar(e):
            x, y = a(e), b(e)
            if isinstance(x, str) or isinstance(y, str):
                if isinstance(x, np.ndarray) or isinstance(y, np.ndarray):
                    raise NaoSuportado("comparacao de texto com valor que muda")
                return bool(cmp(_ordem_excel(x, y), _ordem_excel(y, x)))
            r = cmp(_num(x), _num(y))
            return r if isinstance(r, np.ndarray) else bool(r)
        return comparar

    def _compilar_funcao(self, nome, args):
        fn = FUNCOES.get(nome)
        if fn is None:
            raise NaoSuportado("funcao " + nome)
        fixo = _FIXOS.get(nome)
        if fixo is not None:
            for i, a in enumerate(args):
                if fixo(i) and self._varia(a):
                    raise NaoSuportado("%s com argumento que muda com as variaveis" % nome)
        cs = [self._compilar(a) for a in args]
        if nome in _F_MATRIZ and any(self._e_matriz(a) for a in args):
            def celula_a_celula(e):
                vs = [_m(e, c(e)) for c in cs]
                forma = next(v.forma for v in vs if isinstance(v, _Matriz))
                r = fn(e, *[_cru(v) for v in vs])
                return _Matriz(np.asarray(r), forma)
            return celula_a_celula
        return lambda e: fn(e, *[c(e) for c in cs])

    # -- avaliacao
    def _executar(self, e, programa):
        D = e.D
        for passo in programa:
            if passo[0] == "c":
                v = passo[2](e)
                if isinstance(v, np.ndarray):
                    D[passo[1]] = v
                elif isinstance(v, (_FaixaCompilada, _Matriz)):
                    raise NaoSuportado("formula que devolve uma area")
                else:
                    D[passo[1]] = _num(v)
            else:
                v = passo[3](e)
                if isinstance(v, (_FaixaCompilada, _Matriz)):
                    raise NaoSuportado("formula que devolve uma area")
                D[passo[1]:passo[2]] = v if isinstance(v, np.ndarray) else _num(v)

    def _estado(self, X, programa=None):
        X = np.asarray(X, dtype=float)
        if X.ndim == 1:
            X = X[None, :]
        e = _Estado(len(self.indice), X.shape[0])
        e.D[:len(self.var)] = X.T
        self._executar(e, self.programa if programa is None else programa)
        return e

    def avaliar(self, X):
        """X: (K, n) pontos. Devolve (K, m) com os valores das saidas."""
        e = self._estado(X)
        out = np.empty((e.K, len(self.saidas)))
        for j, k in enumerate(self.saidas):
            if self.muda.get(k):
                out[:, j] = e.D[self.indice[k]]
            else:
                v = self._valor_const(k)
                out[:, j] = v if _e_numero(v) else math.nan
        return out

    def valores_no_ponto(self, x):
        """Todas as celulas traduzidas avaliadas em x (para conferir com a planilha)."""
        e = self._estado(np.asarray(x, dtype=float)[None, :])
        return {k: float(e.D[self.indice[k]][0]) for k in self.ordem}

    # -- formulas repetidas: um grupo avaliado de uma vez ------------------------------------
    # Uma formula arrastada pela coluna (ou pela linha) e a mesma formula em
    # R1C1. As copias que nao dependem umas das outras viram um grupo: as
    # referencias que andam com a celula viram vetores (G celulas x K pontos) e
    # a formula e avaliada uma vez para o grupo todo. O que o grupo nao sabe
    # fazer volta a ser celula por celula; e, antes de usar, os grupos sao
    # conferidos com a avaliacao celula por celula.
    def _programar(self):
        try:
            grupos = self._agrupar()
        except Exception:
            grupos = [[k] for k in self.ordem]
        self.indice = {k: i for i, k in enumerate(self.var)}
        for g in grupos:
            g.sort(key=lambda k: (k[2], k[1]))
            for k in g:
                self.indice[k] = len(self.indice)
        por_celula = {k: self._compilar(self.arvores[k]) for g in grupos for k in g}
        self.programa_celulas = [("c", self.indice[k], por_celula[k]) for g in grupos for k in g]
        programa = []
        self.n_grupos = self.n_agrupadas = 0
        self.grupos_recusados = []
        for g in grupos:
            if len(g) > 1:
                try:
                    f = self._g_compilar(_zipar([self.arvores[k] for k in g]), len(g))
                    programa.append(("g", self.indice[g[0]], self.indice[g[0]] + len(g), f))
                    self.n_grupos += 1
                    self.n_agrupadas += len(g)
                    continue
                except Exception as ex:      # o grupo volta a ser celula por celula
                    self.grupos_recusados.append("%s (%d celulas): %s" % (self.nome(g[0]), len(g), ex))
            programa.extend(("c", self.indice[k], por_celula[k]) for k in g)
        self.programa = programa
        self.aviso_grupos = None
        if self.n_grupos:
            self._conferir_grupos()

    def _agrupar(self):
        """Grupos de celulas com a mesma formula em R1C1, em ordem de calculo."""
        chaves = {}
        for k in self.ordem:
            try:
                ch = (k[0], _chave_r1c1(self._bruto(k)[0], k))
            except NaoSuportado:
                ch = ("", k)
            chaves.setdefault(ch, []).append(k)
        grupos = list(chaves.values())
        while True:
            de = {k: gi for gi, g in enumerate(grupos) for k in g}
            arestas = [set() for _ in grupos]
            ruins = set()
            for k in self.ordem:
                gk = de[k]
                for p in self.precede[k]:
                    gp = de.get(p)
                    if gp is None:
                        continue
                    if gp == gk:
                        ruins.add(gk)          # uma copia depende de outra (ex.: saldo acumulado)
                    else:
                        arestas[gp].add(gk)
            ruins |= _em_ciclo(arestas)
            ruins = {gi for gi in ruins if len(grupos[gi]) > 1}
            if not ruins:
                break
            novos = []
            for gi, g in enumerate(grupos):
                if gi in ruins:
                    novos.extend([k] for k in g)
                else:
                    novos.append(g)
            grupos = novos
        # ordem de calculo dos grupos (Kahn), estavel pela ordem das celulas
        pos = {k: i for i, k in enumerate(self.ordem)}
        entram = [0] * len(grupos)
        for a in arestas:
            for b in a:
                entram[b] += 1
        prontos = [(min(pos[k] for k in g), gi) for gi, g in enumerate(grupos) if entram[gi] == 0]
        heapq.heapify(prontos)
        ordem = []
        while prontos:
            _, gi = heapq.heappop(prontos)
            ordem.append(grupos[gi])
            for b in arestas[gi]:
                entram[b] -= 1
                if entram[b] == 0:
                    heapq.heappush(prontos, (min(pos[k] for k in grupos[b]), b))
        if len(ordem) != len(grupos):
            raise NaoSuportado("ordem de calculo dos grupos")
        return ordem

    def _conferir_grupos(self):
        """Os grupos tem que dar o mesmo que a avaliacao celula por celula."""
        x0 = np.array([v if _e_numero(v) else 0.0 for v in (self._valor_const(k) for k in self.var)], dtype=float)
        rng = np.random.default_rng(7)
        u = rng.random((2, len(x0))) - 0.5
        X = np.vstack([x0, x0 * (1 + 0.2 * u[0]) + 0.05 * u[1]])
        try:
            ref = self._estado(X, self.programa_celulas).D
        except Exception:
            ref = None
        try:
            if ref is None:
                raise _NaoAgrupa("a avaliacao celula por celula falhou no teste")
            D = self._estado(X, self.programa).D
            n = len(self.var)
            a, b = ref[n:], D[n:]
            fa, fb = np.isfinite(a), np.isfinite(b)
            if np.any(fa != fb):
                raise _NaoAgrupa("erro (nan) diferente")
            with np.errstate(invalid="ignore"):
                dif = np.abs(np.where(fa, a - b, 0.0)) / np.maximum(1.0, np.maximum(np.abs(np.where(fa, a, 0.0)),
                                                                                    np.abs(np.where(fb, b, 0.0))))
            if dif.size and dif.max() > 1e-11:
                i = int(np.argmax(dif.max(axis=1)))
                k = next(k for k, j in self.indice.items() if j == n + i)
                raise _NaoAgrupa("diferenca %.1e em %s" % (dif.max(), self.nome(k)))
        except Exception as ex:
            self.aviso_grupos = "grupos desligados: %s" % ex
            self.programa = self.programa_celulas
            self.n_grupos = self.n_agrupadas = 0

    def _g_texto(self, no):
        """O no e um texto fixo (para recusar comparacao de texto num grupo)."""
        if no[0] == "str":
            return True
        if no[0] == "ref" and _comum(no):
            f, l1, c1, l2, c2 = no[1][0]
            if (l1, c1) == (l2, c2) and not self.muda.get((f, l1, c1)) and f in self.folhas:
                return isinstance(self._valor_const((f, l1, c1)), str)
        return False

    def _g_compilar(self, no, G, vazio_zero=True):
        """No zipado -> funcao(e) com escalar, (1, K), (G, 1) ou (G, K)."""
        if _comum(no):
            f = self._compilar(_primeiro(no))
            return lambda e: _linha(f(e))
        t = no[0]
        if t == "ref":
            if all(a[1] == a[3] and a[2] == a[4] for a in no[1]):
                return self._g_celulas([a[:3] for a in no[1]], vazio_zero)
            raise _NaoAgrupa("area que muda fora de funcao")
        if t == "neg":
            a = self._g_compilar(no[1], G)
            return lambda e: -_num(a(e))
        if t == "bin":
            op = no[1]
            if op == "&":
                raise _NaoAgrupa("&")
            if op in ("=", "<>", "<", ">", "<=", ">=") and (self._g_texto(no[2]) or self._g_texto(no[3])):
                raise _NaoAgrupa("comparacao com texto")
            return self._compilar_bin(op, self._g_compilar(no[2], G), self._g_compilar(no[3], G))
        if t == "f":
            return self._g_funcao(no[1], no[2], G)
        raise _NaoAgrupa(t)

    def _g_celulas(self, alvos, vazio_zero=True):
        """Uma celula por membro do grupo -> (G, K) ou (G, 1)."""
        G = len(alvos)
        idx = np.full(G, -1, dtype=int)
        const = np.zeros(G)
        for g, k in enumerate(alvos):
            if self.muda.get(k):
                idx[g] = self.indice[k]
                continue
            v = self._valor_const(k) if k[0] in self.folhas else VAZIA
            if v is VAZIA:
                if not vazio_zero:
                    raise _NaoAgrupa("celula vazia")
            elif isinstance(v, bool):
                const[g] = float(v)
            elif _e_numero(v):
                const[g] = v
            else:
                raise _NaoAgrupa("celula com texto")
        sel = idx >= 0
        if not sel.any():
            c = const[:, None]
            return lambda e: c
        if sel.all():
            ix = _indexador(idx)
            return lambda e: e.D[ix]
        cc, isel, ivar = const[:, None], np.nonzero(sel)[0], idx[sel]

        def mistura(e):
            m = np.repeat(cc, e.K, axis=1)
            m[isel] = e.D[ivar]
            return m
        return mistura

    def _g_funcao(self, nome, args, G):
        if nome in ("SUM", "MIN", "MAX"):
            return self._g_soma(nome, args, G)
        if nome == "SUMPRODUCT":
            return self._g_sumproduct(args, G)
        if nome not in _G_ELEMENTO:
            raise _NaoAgrupa("funcao " + nome)
        if nome in ("IF", "IFS") and any(self._g_texto(a) for a in args[1:]):
            raise _NaoAgrupa("%s com texto" % nome)
        fixo = _FIXOS.get(nome)
        if fixo is not None:
            for i, a in enumerate(args):
                if fixo(i) and (not _comum(a) or self._varia(_primeiro(a))):
                    raise _NaoAgrupa("%s com argumento que muda" % nome)
        for a in args:
            if a[0] == "ref" and not all(x[1] == x[3] and x[2] == x[4] for x in a[1]):
                raise _NaoAgrupa("area em %s" % nome)
        fn = FUNCOES[nome]
        cs = [self._g_compilar(a, G) for a in args]
        return lambda e: fn(e, *[c(e) for c in cs])

    def _g_soma(self, nome, args, G):
        """SUM, MIN, MAX: cada argumento vira (G, K) e os argumentos se combinam."""
        partes = []
        um = {"SUM": f_sum, "MIN": f_min, "MAX": f_max}[nome]
        for a in args:
            if a[0] == "vazio":
                continue
            area = a[0] == "ref" and not all(x[1] == x[3] and x[2] == x[4] for x in a[1])
            if _comum(a):
                f = self._compilar(_primeiro(a))
                if isinstance(f, _FaixaCompilada) and not len(f.pos_num):
                    continue                     # area sem numeros nao conta
                if a[0] == "ref" and not area and nome != "SUM":
                    k = tuple(a[1][0][:3])
                    if not self.muda.get(k) and not _e_numero(self._valor_const(k) if k[0] in self.folhas else VAZIA):
                        raise _NaoAgrupa("%s com celula sem numero" % nome)
                partes.append(lambda e, f=f: _linha(um(e, f(e))))
            elif area:
                if nome != "SUM":
                    raise _NaoAgrupa("%s de area que muda" % nome)
                partes.append(self._g_janela(a[1], G))
            else:
                partes.append(self._g_compilar(a, G, vazio_zero=(nome == "SUM")))
        if not partes:
            return lambda e: 0.0
        comb = {"SUM": np.add, "MIN": np.minimum, "MAX": np.maximum}[nome]

        def soma(e):
            r = _num(partes[0](e))
            for p in partes[1:]:
                r = comb(r, _num(p(e)))
            return r
        return soma

    def _g_janela(self, areas, G):
        """SUM de uma area que anda com a celula, numa coluna (ou linha) so:
        soma acumulada (inicio fixo) ou janela deslizante (tamanho fixo)."""
        f = areas[0][0]
        if any(a[0] != f for a in areas):
            raise _NaoAgrupa("janela em folhas diferentes")
        if all(a[2] == a[4] == areas[0][2] for a in areas):          # uma coluna
            c, lmin, lmax = areas[0][2], min(a[1] for a in areas), max(a[3] for a in areas)
            pos = [(f, l, c) for l in range(lmin, lmax + 1)]
            ini = np.array([a[1] - lmin for a in areas])
            fim = np.array([a[3] - lmin + 1 for a in areas])
        elif all(a[1] == a[3] == areas[0][1] for a in areas):        # uma linha
            l, cmin, cmax = areas[0][1], min(a[2] for a in areas), max(a[4] for a in areas)
            pos = [(f, l, c) for c in range(cmin, cmax + 1)]
            ini = np.array([a[2] - cmin for a in areas])
            fim = np.array([a[4] - cmin + 1 for a in areas])
        else:
            raise _NaoAgrupa("area que muda e nao e uma janela numa coluna ou linha")
        faixa = _FaixaCompilada(self, (len(pos), 1), pos)
        if np.all(ini == ini[0]):
            def acumulada(e):
                M = faixa.matriz(e)
                P = np.zeros((M.shape[0] + 1, M.shape[1]))
                np.cumsum(M[ini[0]:], axis=0, out=P[ini[0] + 1:])
                return P[fim]
            return acumulada
        tam = fim - ini
        if np.all(tam == tam[0]):
            w = int(tam[0])

            def deslizante(e):
                M = faixa.matriz(e)
                J = np.lib.stride_tricks.sliding_window_view(M, w, axis=0)   # (L-w+1, K, w)
                return J[ini].sum(axis=-1)
            return deslizante
        raise _NaoAgrupa("janelas de tamanhos diferentes")

    def _g_sumproduct(self, args, G):
        """SUMPRODUCT(area que anda com a celula, areas fixas): uma multiplicacao de matrizes."""
        if len(args) < 2 or any(a[0] != "ref" for a in args):
            raise _NaoAgrupa("SUMPRODUCT sem areas")
        varia = [i for i, a in enumerate(args) if not _comum(a)]
        if len(varia) != 1:
            raise _NaoAgrupa("SUMPRODUCT com mais de uma area que anda")
        av = args[varia[0]][1]
        formas = {(a[3] - a[1] + 1, a[4] - a[2] + 1) for a in av}
        if len(formas) != 1:
            raise _NaoAgrupa("SUMPRODUCT com areas de tamanhos diferentes")
        forma = formas.pop()
        comuns = [self._compilar(_primeiro(a)) for i, a in enumerate(args) if i != varia[0]]
        if any(not isinstance(c, _FaixaCompilada) or c.forma != forma for c in comuns):
            raise _NaoAgrupa("SUMPRODUCT com areas de formas diferentes")
        C = np.zeros((G, forma[0] * forma[1]))
        for g, (f, l1, c1, l2, c2) in enumerate(av):
            p = 0
            for l in range(l1, l2 + 1):
                for c in range(c1, c2 + 1):
                    k = (f, l, c)
                    if self.muda.get(k):
                        raise _NaoAgrupa("SUMPRODUCT com area que muda nos dois lados")
                    v = self._valor_const(k) if f in self.folhas else VAZIA
                    if _e_numero(v):
                        C[g, p] = v
                    p += 1

        def sp(e):
            S = comuns[0].matriz(e)
            for c in comuns[1:]:
                S = S * c.matriz(e)
            return C @ S
        return sp


class _Estado:
    __slots__ = ("D", "K", "cache")

    def __init__(self, n, K):
        self.D = np.zeros((n, K))
        self.K = K
        self.cache = {}


class _FaixaCompilada:
    """Area usada como argumento de funcao. Os tipos das celulas sao fixos: as
    que mudam com as variaveis sao numeros; as outras tem o valor da planilha."""

    def __init__(self, modelo, forma, posicoes):
        self.forma = forma
        self.n = n = len(posicoes)
        self.chave = id(self)
        self.modelo, self.posicoes = modelo, posicoes
        self._subs = {}
        self._arit = None
        const = np.zeros(n)                     # valor numerico (0 onde nao e numero)
        var_de_pos = np.full(n, -1, dtype=int)  # indice em D, ou -1
        numerico = np.zeros(n, dtype=bool)
        naovazia = np.zeros(n, dtype=bool)
        self.valores_const = {}                 # posicao -> valor nao numerico (texto, logico)
        for p, k in enumerate(posicoes):
            if modelo.muda.get(k):
                var_de_pos[p] = modelo.indice[k]
                numerico[p] = naovazia[p] = True
                continue
            v = modelo._valor_const(k) if k[0] in modelo.folhas else VAZIA
            if v is VAZIA:
                continue
            naovazia[p] = True
            if _e_numero(v):
                numerico[p] = True
                const[p] = v
            else:
                self.valores_const[p] = v
        self.const, self.var_de_pos = const, var_de_pos
        self.numerico, self.naovazia = numerico, naovazia
        self.tem_var = bool((var_de_pos >= 0).any())
        self.pos_num = np.nonzero(numerico)[0]
        self.todas = np.arange(n)
        self._planos = {}

    def __call__(self, e):
        return self

    def linhas(self, e, P, chave=None, base=None):
        """(len(P), K) com os valores das posicoes P (0 onde nao e numero, ou o de 'base');
        sem variaveis, (len(P), 1)."""
        if chave is not None:
            m = e.cache.get((self.chave, chave))
            if m is not None:
                return m
        plano = self._planos.get(chave) if chave is not None else None
        if plano is None:
            vp = self.var_de_pos[P]
            sel = vp >= 0
            c = (self.const if base is None else base)[P][:, None]
            if not sel.any():
                plano = ("const", c)
            elif sel.all():
                plano = ("var", _indexador(vp))
            else:
                plano = ("misto", c, np.nonzero(sel)[0], vp[sel])
            if chave is not None:
                self._planos[chave] = plano
        if plano[0] == "const":
            m = plano[1]
        elif plano[0] == "var":
            m = e.D[plano[1]]
        else:
            m = np.repeat(plano[1], e.K, axis=1)
            m[plano[2]] = e.D[plano[3]]
        if chave is not None:
            e.cache[(self.chave, chave)] = m
        return m

    def matriz(self, e):
        return self.linhas(e, self.todas, "todas")

    def numeros(self, e):
        """So as posicoes numericas (o que SUM, MIN, DESVPAD... usam)."""
        return self.linhas(e, self.pos_num, "num")

    def valor(self, e, p):
        i = self.var_de_pos[p]
        if i >= 0:
            return e.D[i]
        if self.numerico[p]:
            return float(self.const[p])
        return self.valores_const.get(p, VAZIA)

    def aritmetica(self, e):
        """(n, K) para contas com a area: vazia 0, logico 1/0, texto nan (#VALOR!)."""
        if self._arit is None:
            c = self.const.copy()
            for p, v in self.valores_const.items():
                c[p] = float(v) if isinstance(v, bool) else math.nan
            self._arit = c
        return self.linhas(e, self.todas, "arit", self._arit)

    def sub(self, i0, i1, j0, j1):
        """Sub-area (linhas i0..i1-1, colunas j0..j1-1, a partir de 0)."""
        ch = (i0, i1, j0, j1)
        if ch not in self._subs:
            nc = self.forma[1]
            pos = [self.posicoes[i * nc + j] for i in range(i0, i1) for j in range(j0, j1)]
            self._subs[ch] = _FaixaCompilada(self.modelo, (i1 - i0, j1 - j0), pos)
        return self._subs[ch]

    def coluna(self, j):
        return self.sub(0, self.forma[0], j, j + 1)

    def linha(self, i):
        return self.sub(i, i + 1, 0, self.forma[1])

    def mascara_texto(self, op, txt, faixa_antes):
        """(n, 1): cada celula comparada com um texto, como no Excel."""
        ch = ("txt", op, txt, faixa_antes)
        if ch not in self._subs:
            f = _CMP_PY[op]
            r = np.zeros((self.n, 1), dtype=bool)
            for p in range(self.n):
                v = 0.0 if self.numerico[p] and p not in self.valores_const else self.valor_fixo(p)
                a, b = _ordem_excel(v, txt), _ordem_excel(txt, v)
                r[p, 0] = f(a, b) if faixa_antes else f(b, a)
            self._subs[ch] = r
        return self._subs[ch]

    def valor_fixo(self, p):
        """Valor da celula que nao muda (texto, logico, numero ou VAZIA)."""
        if self.var_de_pos[p] >= 0:
            return 0.0
        if self.numerico[p]:
            return float(self.const[p])
        return self.valores_const.get(p, VAZIA)


class _Matriz:
    """Resultado de uma conta com areas (ex.: (A1:A9>0)*B1:B9, dentro de SUMPRODUCT
    ou SUM): matriz (n celulas, K) e a forma da area."""
    __slots__ = ("m", "forma")

    def __init__(self, m, forma):
        self.m = m
        self.forma = forma


def _m(e, v):
    return _Matriz(v.aritmetica(e), v.forma) if isinstance(v, _FaixaCompilada) else v


def _cru(v):
    """Operando de conta com matriz: _Matriz -> a matriz; vetor (K,) -> (1, K)."""
    if isinstance(v, _Matriz):
        return v.m.astype(float) if v.m.dtype == bool else v.m   # VERDADEIRO/FALSO numa conta: 1/0
    v = _num(v)
    if isinstance(v, np.ndarray) and v.ndim == 1:
        return v[None, :]
    return v


# argumentos que tem de ser fixos (posicao a partir de 0): k, coluna, criterio...
_FIXOS = {
    "LARGE": lambda i: i == 1, "SMALL": lambda i: i == 1,
    "PERCENTILE": lambda i: i == 1, "PERCENTILE.INC": lambda i: i == 1, "PERCENTILE.EXC": lambda i: i == 1,
    "QUARTILE": lambda i: i == 1, "QUARTILE.INC": lambda i: i == 1, "QUARTILE.EXC": lambda i: i == 1,
    "VLOOKUP": lambda i: i >= 2, "HLOOKUP": lambda i: i >= 2, "MATCH": lambda i: i == 2,
    "XLOOKUP": lambda i: i >= 4,
    "SUMIF": lambda i: i == 1, "COUNTIF": lambda i: i == 1, "AVERAGEIF": lambda i: i == 1,
    "SUMIFS": lambda i: i >= 2 and i % 2 == 0, "AVERAGEIFS": lambda i: i >= 2 and i % 2 == 0,
    "MAXIFS": lambda i: i >= 2 and i % 2 == 0, "MINIFS": lambda i: i >= 2 and i % 2 == 0,
    "COUNTIFS": lambda i: i % 2 == 1,
    "NORM.DIST": lambda i: i == 3, "NORMDIST": lambda i: i == 3, "NORM.S.DIST": lambda i: i == 1,
}

_CMP_PY = {"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b,
           ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}

# funcoes que, com area no lugar de numero, valem celula a celula (dentro de SUMPRODUCT etc.)
_F_MATRIZ = {"SQRT", "ABS", "EXP", "LN", "POWER", "IF", "IFERROR", "NOT", "ROUND", "ROUNDDOWN",
             "ROUNDUP", "INT", "TRUNC", "MOD", "SIGN", "LOG", "LOG10", "IFNA", "ISERROR", "ISNUMBER",
             "ISNA", "N"}


def _indexador(idx):
    """Indices em D: uma fatia (sem copiar) se sao seguidos (passo 1 ou -1)."""
    idx = np.asarray(idx)
    if len(idx) > 1:
        d = int(idx[1] - idx[0])
        if d in (1, -1) and np.all(np.diff(idx) == d):
            fim = int(idx[-1]) + d
            return slice(int(idx[0]), fim if fim >= 0 else None, d)
    elif len(idx) == 1:
        return slice(int(idx[0]), int(idx[0]) + 1)
    return idx


def _linha(v):
    """Valor de um no comum a todo o grupo: vetor (K,) vira (1, K)."""
    if isinstance(v, np.ndarray) and v.ndim == 1:
        return v[None, :]
    return v


class _NaoAgrupa(Exception):
    pass


_G_ELEMENTO = {"SQRT", "ABS", "EXP", "LN", "POWER", "IF", "IFERROR", "AND", "OR", "NOT",
               "ROUND", "ROUNDDOWN", "ROUNDUP",
               "INT", "TRUNC", "MOD", "SIGN", "PI", "SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN", "ATAN2",
               "SINH", "COSH", "TANH", "DEGREES", "RADIANS", "LOG", "LOG10", "QUOTIENT", "FLOOR", "CEILING",
               "FLOOR.MATH", "CEILING.MATH", "MROUND",
               "NORM.S.DIST", "NORMSDIST", "NORM.DIST", "NORMDIST", "NORM.S.INV", "NORMSINV", "NORM.INV",
               "NORMINV", "IFNA", "IFS", "XOR", "TRUE", "FALSE"}

_CANTO = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)(\d+)$")


def _ref_r1c1(txt, l, c):
    pre = ""
    if "!" in txt:
        pre, txt = txt.rsplit("!", 1)
        pre = pre.upper() + "!"
    partes = []
    for canto in txt.split(":"):
        m = _CANTO.match(canto)
        if not m:
            return pre + txt
        cc, ll = col_num(m.group(2)), int(m.group(4))
        partes.append(("R%d" % ll if m.group(3) else "R[%d]" % (ll - l)) +
                      ("C%d" % cc if m.group(1) else "C[%d]" % (cc - c)))
    return pre + ":".join(partes)


def _chave_r1c1(formula, k):
    """A formula escrita em R1C1: igual nas copias de uma formula arrastada."""
    _, l, c = k
    out = []
    for tipo, v in tokens(formula[1:] if formula.startswith("=") else formula):
        out.append(_ref_r1c1(v, l, c) if tipo == "ref" else "%s:%s" % (tipo, v))
    return "\x1f".join(out)


def _zipar(arvs):
    """As arvores das copias juntas: cada referencia vira a lista das areas de cada copia."""
    a0 = arvs[0]
    t = a0[0]
    if any(a[0] != t for a in arvs):
        raise _NaoAgrupa("formulas diferentes")
    if t == "ref":
        return ("ref", [tuple(a[1:]) for a in arvs])
    if t == "neg":
        return ("neg", _zipar([a[1] for a in arvs]))
    if t == "bin":
        if any(a[1] != a0[1] for a in arvs):
            raise _NaoAgrupa("formulas diferentes")
        return ("bin", a0[1], _zipar([a[2] for a in arvs]), _zipar([a[3] for a in arvs]))
    if t == "f":
        if any(a[1] != a0[1] or len(a[2]) != len(a0[2]) for a in arvs):
            raise _NaoAgrupa("formulas diferentes")
        return ("f", a0[1], [_zipar([a[2][i] for a in arvs]) for i in range(len(a0[2]))])
    if any(a != a0 for a in arvs):
        raise _NaoAgrupa("formulas diferentes")
    return a0


def _comum(no):
    """Nenhuma referencia do no anda com a celula (e igual em todas as copias)."""
    t = no[0]
    if t == "ref":
        return all(a == no[1][0] for a in no[1])
    if t == "neg":
        return _comum(no[1])
    if t == "bin":
        return _comum(no[2]) and _comum(no[3])
    if t == "f":
        return all(_comum(a) for a in no[2])
    return True


def _primeiro(no):
    """No zipado comum -> a arvore normal (a da primeira copia)."""
    t = no[0]
    if t == "ref":
        return ("ref",) + tuple(no[1][0])
    if t == "neg":
        return ("neg", _primeiro(no[1]))
    if t == "bin":
        return ("bin", no[1], _primeiro(no[2]), _primeiro(no[3]))
    if t == "f":
        return ("f", no[1], [_primeiro(a) for a in no[2]])
    return no


def _em_ciclo(arestas):
    """Nos que estao em algum ciclo do grafo (componentes fortes com mais de um no; Tarjan iterativo)."""
    n = len(arestas)
    indice, baixo, na_pilha = [None] * n, [0] * n, [False] * n
    pilha, saida, cont = [], set(), 0
    for raiz in range(n):
        if indice[raiz] is not None:
            continue
        trabalho = [(raiz, iter(arestas[raiz]))]
        indice[raiz] = baixo[raiz] = cont
        cont += 1
        pilha.append(raiz)
        na_pilha[raiz] = True
        while trabalho:
            v, it = trabalho[-1]
            avancou = False
            for w in it:
                if indice[w] is None:
                    indice[w] = baixo[w] = cont
                    cont += 1
                    pilha.append(w)
                    na_pilha[w] = True
                    trabalho.append((w, iter(arestas[w])))
                    avancou = True
                    break
                if na_pilha[w]:
                    baixo[v] = min(baixo[v], indice[w])
            if avancou:
                continue
            trabalho.pop()
            if trabalho:
                u = trabalho[-1][0]
                baixo[u] = min(baixo[u], baixo[v])
            if baixo[v] == indice[v]:
                comp = []
                while True:
                    w = pilha.pop()
                    na_pilha[w] = False
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    saida.update(comp)
    return saida


# -- funcoes -----------------------------------------------------------------------------
def _dividir(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.divide(a, b)
    if isinstance(r, np.ndarray):
        return np.where(np.asarray(b) == 0, math.nan, r)
    return math.nan if b == 0 else float(r)


def _potencia(a, b):
    with np.errstate(all="ignore"):
        r = np.power(a, b)
    return r if isinstance(r, np.ndarray) else float(r)


def _ordem_excel(v, outro):
    """Chave de comparacao do Excel: numero < texto < logico; texto sem maiusculas;
    celula vazia vale "" diante de texto (e 0 diante de numero)."""
    if v is VAZIA:
        v = "" if isinstance(outro, str) else 0.0
    if isinstance(v, bool):
        return (2, float(v), "")
    if isinstance(v, str):
        return (1, 0.0, v.upper())
    return (0, float(v), "")


def _texto(v):
    if v is VAZIA:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return ("%.15g" % v)
    return str(v)


def _escalar_ou_vetor(r):
    return r if (isinstance(r, np.ndarray) and r.ndim == 1) else float(np.asarray(r).ravel()[0]) if np.size(r) == 1 else r


def _juntar(e, args):
    """Os numeros de varios argumentos (areas e valores) numa matriz (n, K ou 1)."""
    partes = []
    for a in args:
        if isinstance(a, _FaixaCompilada):
            m = a.numeros(e)
            if len(m):
                partes.append(m)
        elif isinstance(a, _Matriz):
            m = a.m.astype(float).reshape(a.m.shape[0], -1)
            if len(m):
                partes.append(m)
        elif a is VAZIA:
            continue
        else:
            v = _num(a)
            partes.append(np.atleast_1d(v)[None, :] if isinstance(v, np.ndarray) else np.array([[v]]))
    if not partes:
        return np.zeros((0, 1))
    if len(partes) == 1:
        return partes[0]
    K = max(p.shape[1] for p in partes)
    return np.vstack([np.broadcast_to(p, (p.shape[0], K)) for p in partes])


def _red(m, fn, vazio=0.0):
    if m.shape[0] == 0:
        return vazio
    return _escalar_ou_vetor(fn(m, axis=0))


def f_sum(e, *args):
    return _red(_juntar(e, args), np.sum)


def f_min(e, *args):
    return _red(_juntar(e, args), np.min)


def f_max(e, *args):
    return _red(_juntar(e, args), np.max)


def f_average(e, *args):
    return _red(_juntar(e, args), np.mean, math.nan)


def f_stdev_p(e, *args):
    return _red(_juntar(e, args), lambda m, axis: np.std(m, axis=axis), math.nan)


def f_stdev_s(e, *args):
    m = _juntar(e, args)
    return math.nan if m.shape[0] < 2 else _red(m, lambda m, axis: np.std(m, axis=axis, ddof=1))


def f_var_p(e, *args):
    return _red(_juntar(e, args), lambda m, axis: np.var(m, axis=axis), math.nan)


def f_var_s(e, *args):
    m = _juntar(e, args)
    return math.nan if m.shape[0] < 2 else _red(m, lambda m, axis: np.var(m, axis=axis, ddof=1))


def f_count(e, *args):
    n = 0
    for a in args:
        if isinstance(a, _FaixaCompilada):
            n += len(a.pos_num)
        elif _e_numero(a):
            n += 1
    return float(n)


def f_counta(e, *args):
    n = 0
    for a in args:
        if isinstance(a, _FaixaCompilada):
            n += int(a.naovazia.sum())
        elif a is not VAZIA:
            n += 1
    return float(n)


def f_sumproduct(e, *args):
    if not all(isinstance(a, (_FaixaCompilada, _Matriz)) for a in args):
        raise NaoSuportado("SUMPRODUCT com algo que nao e area")
    if len({a.forma for a in args}) != 1:
        return math.nan
    # o que nao e numero conta como 0 (inclusive VERDADEIRO/FALSO, por isso o --(...))
    ms = [a.matriz(e) if isinstance(a, _FaixaCompilada) else
          (np.zeros(a.m.shape) if a.m.dtype == bool else a.m) for a in args]
    if len(ms) == 2 and ms[0].shape[1] == 1:
        return _escalar_ou_vetor(ms[0][:, 0] @ ms[1])
    if len(ms) == 2 and ms[1].shape[1] == 1:
        return _escalar_ou_vetor(ms[1][:, 0] @ ms[0])
    r = ms[0]
    for m in ms[1:]:
        r = r * m
    return _escalar_ou_vetor(r.sum(axis=0))


def f_sqrt(e, x):
    with np.errstate(invalid="ignore"):
        r = np.sqrt(_num(x))
    return r if isinstance(r, np.ndarray) else float(r)


def f_abs(e, x):
    r = np.abs(_num(x))
    return r if isinstance(r, np.ndarray) else float(r)


def f_exp(e, x):
    r = np.exp(_num(x))
    return r if isinstance(r, np.ndarray) else float(r)


def f_ln(e, x):
    with np.errstate(all="ignore"):
        x = _num(x)
        r = np.where(np.asarray(x) > 0, np.log(np.where(np.asarray(x) > 0, x, 1.0)), math.nan)
    return r if isinstance(x, np.ndarray) else float(r)


def f_power(e, a, b):
    return _potencia(_num(a), _num(b))


def _criterio(c):
    """'<0', '>=0', '5', 'texto' -> funcao(valores) -> bool."""
    if isinstance(c, np.ndarray):
        raise NaoSuportado("criterio que muda com as variaveis")
    if _e_numero(c):
        return "=", float(c)
    c = str(c)
    m = re.match(r"^(<=|>=|<>|<|>|=)?(.*)$", c, re.S)
    op, resto = m.group(1) or "=", m.group(2)
    try:
        return op, float(resto)
    except ValueError:
        return op, resto


_CMP = {"=": np.equal, "<>": np.not_equal, "<": np.less, ">": np.greater,
        "<=": np.less_equal, ">=": np.greater_equal}


def _casam(e, faixa, criterio):
    """Posicoes que podem casar com o criterio e a mascara (len, K) de quais casam."""
    op, alvo = _criterio(criterio)
    if isinstance(alvo, float):
        P = faixa.pos_num
        msk = _CMP[op](faixa.linhas(e, P, "num"), alvo)
        if op == "<>":   # vazias e textos tambem sao "diferentes de" um numero
            P2 = np.nonzero(~faixa.numerico)[0]
            if len(P2):
                P = np.concatenate([P, P2])
                msk = np.vstack([np.broadcast_to(msk, (msk.shape[0], max(msk.shape[1], 1))),
                                 np.ones((len(P2), msk.shape[1]), dtype=bool)])
        return P, msk
    P = np.array(sorted(p for p, v in faixa.valores_const.items()
                        if isinstance(v, str) and _CMP[op](v.upper(), alvo.upper())), dtype=int)
    return P, np.ones((len(P), 1), dtype=bool)


def f_sumif(e, faixa, criterio, soma=None):
    if not isinstance(faixa, _FaixaCompilada) or (soma not in (None, VAZIA) and not isinstance(soma, _FaixaCompilada)):
        raise NaoSuportado("SUMIF sem area")
    soma = faixa if soma in (None, VAZIA) else soma
    if soma.forma != faixa.forma:
        raise NaoSuportado("SUMIF com areas de tamanhos diferentes")
    P, msk = _casam(e, faixa, criterio)
    if len(P) == 0:
        return 0.0
    s = soma.linhas(e, P, None if soma is not faixa or len(P) != len(faixa.pos_num) else "num")
    return _escalar_ou_vetor(np.where(msk, s, 0.0).sum(axis=0))


def f_countif(e, faixa, criterio):
    if not isinstance(faixa, _FaixaCompilada):
        raise NaoSuportado("COUNTIF sem area")
    P, msk = _casam(e, faixa, criterio)
    return _escalar_ou_vetor(msk.sum(axis=0).astype(float)) if len(P) else 0.0


def f_index(e, faixa, linha, coluna=None):
    if not isinstance(faixa, _FaixaCompilada):
        raise NaoSuportado("INDEX sem area")
    nl, nc = faixa.forma
    linha = _num(linha)
    coluna = 1.0 if coluna is None or coluna is VAZIA else _num(coluna)
    if nl == 1 and nc > 1 and not isinstance(coluna, np.ndarray) and coluna == 1.0:
        linha, coluna = 1.0, linha
    if isinstance(linha, np.ndarray) or isinstance(coluna, np.ndarray):
        li = np.broadcast_to(np.asarray(linha), (e.K,))
        co = np.broadcast_to(np.asarray(coluna), (e.K,))
        if np.all(li == li[0]) and np.all(co == co[0]):
            linha, coluna = float(li[0]), float(co[0])
        else:
            p = ((li.astype(int) - 1) * nc + (co.astype(int) - 1))
            if np.any((p < 0) | (p >= faixa.n)):
                raise NaoSuportado("INDEX fora da area")
            un, inv = np.unique(p, return_inverse=True)
            m = faixa.linhas(e, un)
            return m[inv, np.arange(e.K) if m.shape[1] > 1 else 0]
    l, c = int(linha), int(coluna)
    if l < 1 or c < 1 or l > nl or c > nc:
        return math.nan
    return faixa.valor(e, (l - 1) * nc + (c - 1))


def _pares(e, a, b):
    if not (isinstance(a, _FaixaCompilada) and isinstance(b, _FaixaCompilada)) or a.n != b.n:
        raise NaoSuportado("par de areas")
    P = np.nonzero(a.numerico & b.numerico)[0]
    ca = "num" if len(P) == len(a.pos_num) else None
    cb = "num" if len(P) == len(b.pos_num) else None
    return a.linhas(e, P, ca), b.linhas(e, P, cb)


def _cov(x, y, ddof=0):
    mx, my = x.mean(axis=0), y.mean(axis=0)
    return ((x - mx) * (y - my)).sum(axis=0) / (x.shape[0] - ddof)


def f_slope(e, y, x):
    y, x = _pares(e, y, x)
    with np.errstate(all="ignore"):
        return _escalar_ou_vetor(_cov(x, y) / _cov(x, x))


def f_intercept(e, y, x):
    y, x = _pares(e, y, x)
    with np.errstate(all="ignore"):
        b = _cov(x, y) / _cov(x, x)
        return _escalar_ou_vetor(y.mean(axis=0) - b * x.mean(axis=0))


def f_correl(e, a, b):
    x, y = _pares(e, a, b)
    with np.errstate(all="ignore"):
        return _escalar_ou_vetor(_cov(x, y) / np.sqrt(_cov(x, x) * _cov(y, y)))


def f_rsq(e, y, x):
    r = f_correl(e, y, x)
    return r * r


def f_covariance_p(e, a, b):
    x, y = _pares(e, a, b)
    return _escalar_ou_vetor(_cov(x, y))


def f_covariance_s(e, a, b):
    x, y = _pares(e, a, b)
    return _escalar_ou_vetor(_cov(x, y, 1))


def _percentil(e, faixa, k, exc):
    if isinstance(k, np.ndarray):
        raise NaoSuportado("percentil que muda")
    m = np.sort(_juntar(e, [faixa]), axis=0)
    n = m.shape[0]
    k = float(_num(k))
    pos = k * (n + 1) if exc else k * (n - 1) + 1
    if n == 0 or pos < 1 or pos > n or not 0 <= k <= 1:
        return math.nan
    i = int(math.floor(pos))
    fr = pos - i
    v = m[i - 1] if (i >= n or fr == 0) else m[i - 1] + fr * (m[i] - m[i - 1])
    return _escalar_ou_vetor(v)


def f_percentile_exc(e, faixa, k):
    return _percentil(e, faixa, k, True)


def f_percentile_inc(e, faixa, k):
    return _percentil(e, faixa, k, False)


def f_if(e, cond, sim=True, nao=False):
    if sim is VAZIA:
        sim = 0.0
    if isinstance(cond, np.ndarray):
        if not (_e_numero(sim) or isinstance(sim, (bool, np.ndarray))) or not (
                _e_numero(nao) or isinstance(nao, (bool, np.ndarray))):
            raise NaoSuportado("IF que muda com texto num dos lados")
        return np.where(cond.astype(bool), _num(sim), _num(nao)).astype(float)
    return sim if bool(_num(cond)) else nao


def f_iferror(e, v, alt):
    if isinstance(v, np.ndarray):
        return np.where(np.isfinite(v), v, _num(alt))
    if isinstance(v, float) and not math.isfinite(v):
        return alt
    return v


def f_and(e, *args):
    r = True
    for a in args:
        r = np.logical_and(r, _num(a) != 0)
    return r


def f_or(e, *args):
    r = False
    for a in args:
        r = np.logical_or(r, _num(a) != 0)
    return r


def f_not(e, a):
    return np.logical_not(_num(a) != 0)


# -- mais funcoes ---------------------------------------------------------------------------
def _elem(fn):
    """Funcao de numeros, celula a celula; erro de dominio (inf, nan) vira nan (#NUM!)."""
    def f(e, *args):
        vals = [_num(a) for a in args]
        if any(isinstance(v, (_FaixaCompilada, _Matriz)) for v in vals):
            raise NaoSuportado("area onde se espera um numero")
        with np.errstate(all="ignore"):
            r = fn(*vals)
        if isinstance(r, np.ndarray):
            if r.dtype == bool:
                return r
            return np.where(np.isfinite(r), r, math.nan) if r.ndim else _finito(float(r))
        return _finito(float(r))
    return f


def _finito(v):
    return v if math.isfinite(v) else math.nan


def _sem_zero(b):
    return np.where(np.asarray(b) == 0, math.nan, b)


def _mod(a, b):
    b = _sem_zero(b)
    return a - b * np.floor(a / b)


def _floor(x, s=1.0):
    s0 = np.asarray(s) == 0
    r = np.floor(x / np.where(s0, 1.0, s)) * s
    if _lo():   # como o Excel: fator 0 -> erro; so numero positivo com fator negativo da erro
        return np.where(s0 | ((np.asarray(x) > 0) & (np.asarray(s) < 0)), math.nan, r)
    # ONLYOFFICE (e o Excel antigo): sinais diferentes -> #NUM!; fator 0 -> 0
    return np.where(s0, 0.0, np.where(np.asarray(x) * np.asarray(s) < 0, math.nan, r))


def _ceiling(x, s=1.0):
    # o ONLYOFFICE, com numero negativo e fator positivo, sobe um passo a mais quando o
    # numero ja e multiplo (TETO(-14;2) = -12): faz como ele, para bater com a planilha
    s0 = np.asarray(s) == 0
    q = x / np.where(s0, 1.0, s)
    if _lo():
        r = np.ceil(q) * s
    else:
        r = np.where((np.asarray(x) < 0) & (np.asarray(s) > 0), np.floor(q) + 1.0, np.ceil(q)) * s
    return np.where(s0, 0.0, np.where((np.asarray(x) > 0) & (np.asarray(s) < 0), math.nan, r))


def _floor_math(x, s=1.0, modo=0.0):
    s = np.abs(s)
    s1 = np.where(s == 0, 1.0, s)
    q = x / s1
    r = np.where((np.asarray(x) < 0) & (np.asarray(modo) != 0), np.ceil(q), np.floor(q)) * s1
    return np.where(s == 0, 0.0, r)


def _ceiling_math(x, s=1.0, modo=0.0):
    s = np.abs(s)
    s1 = np.where(s == 0, 1.0, s)
    q = x / s1
    r = np.where((np.asarray(x) < 0) & (np.asarray(modo) != 0), np.floor(q), np.ceil(q)) * s1
    return np.where(s == 0, 0.0, r)


def _mround(x, m):
    q = x / _sem_zero(m)
    r = np.sign(q) * np.floor(np.abs(q) + 0.5) * m
    if _lo():   # o LibreOffice nao recusa sinais diferentes (MROUND(-4,9;1,5) = -4,5)
        return np.where(np.asarray(m) == 0, 0.0, r)
    return np.where(np.asarray(m) == 0, 0.0, np.where(np.sign(x) * np.sign(m) < 0, math.nan, r))


def _log(x, b=10.0):
    x, b = np.asarray(x, dtype=float), np.asarray(b, dtype=float)
    ok = (x > 0) & (b > 0) & (b != 1)
    return np.where(ok, np.log(np.where(x > 0, x, 1.0)) / np.log(np.where(ok, b, 2.0)), math.nan)


def _trunc(x, d=0.0):
    p = 10.0 ** np.trunc(d)
    return np.trunc(x * p) / p


def _atan2(x, y):
    if _lo():   # ATAN2(0;0) = 0 no LibreOffice
        return np.arctan2(y, x)
    return np.where((np.asarray(x) == 0) & (np.asarray(y) == 0), math.nan, np.arctan2(y, x))


def _quociente(a, b):
    return np.trunc(a / _sem_zero(b))


def _escalar(v, nome):
    """Argumento fixo (ja conferido ao compilar; uma conta com area fixa da um vetor de 1)."""
    if isinstance(v, np.ndarray):
        if v.size and np.all(v == v.flat[0]):
            return float(v.flat[0])
        raise NaoSuportado("%s com argumento que muda com as variaveis" % nome)
    return float(_num(v))


def _um(v):
    """Vetor de 1 elemento (conta sem variaveis) -> escalar."""
    if isinstance(v, np.ndarray) and v.size == 1:
        return v.ravel()[0].item()
    return v


def f_product(e, *args):
    return _red(_juntar(e, args), np.prod, 0.0)


def f_sumsq(e, *args):
    m = _juntar(e, args)
    return _red(m * m, np.sum)


def f_median(e, *args):
    return _red(_juntar(e, args), np.median, math.nan)


def f_geomean(e, *args):
    m = _juntar(e, args)
    if m.shape[0] == 0:
        return math.nan
    # ONLYOFFICE: vale se o produto e positivo (negativos aos pares), sem zeros;
    # LibreOffice (e Excel): todos positivos
    neg = (m < 0).sum(axis=0)
    ok = np.all(m > 0, axis=0) if _lo() else (np.all(m != 0, axis=0) & (neg % 2 == 0))
    with np.errstate(all="ignore"):
        a = np.abs(m)
        r = np.where(ok, np.exp(np.mean(np.log(np.where(a > 0, a, 1.0)), axis=0)), math.nan)
    return _escalar_ou_vetor(r)


def f_harmean(e, *args):
    m = _juntar(e, args)
    if m.shape[0] == 0:
        return math.nan
    with np.errstate(all="ignore"):
        r = np.where(np.all(m > 0, axis=0), m.shape[0] / np.sum(1.0 / np.where(m > 0, m, 1.0), axis=0), math.nan)
    return _escalar_ou_vetor(r)


def f_devsq(e, *args):
    m = _juntar(e, args)
    if m.shape[0] == 0:
        return math.nan
    return _escalar_ou_vetor(((m - m.mean(axis=0)) ** 2).sum(axis=0))


def f_avedev(e, *args):
    m = _juntar(e, args)
    if m.shape[0] == 0:
        return math.nan
    return _escalar_ou_vetor(np.abs(m - m.mean(axis=0)).mean(axis=0))


def f_skew(e, *args):
    m = _juntar(e, args)
    n = m.shape[0]
    if n < 3:
        return math.nan
    with np.errstate(all="ignore"):
        z = (m - m.mean(axis=0)) / m.std(axis=0, ddof=1)
        return _escalar_ou_vetor(n / ((n - 1) * (n - 2)) * (z ** 3).sum(axis=0))


def f_kurt(e, *args):
    m = _juntar(e, args)
    n = m.shape[0]
    if n < 4:
        return math.nan
    with np.errstate(all="ignore"):
        z = (m - m.mean(axis=0)) / m.std(axis=0, ddof=1)
        r = (n * (n + 1) / ((n - 1) * (n - 2) * (n - 3)) * (z ** 4).sum(axis=0)
             - 3.0 * (n - 1) ** 2 / ((n - 2) * (n - 3)))
        return _escalar_ou_vetor(r)


def _k_esimo(maior):
    def f(e, dados, k):
        m = np.sort(_juntar(e, [dados]), axis=0)
        n = m.shape[0]
        k = int(math.ceil(_escalar(k, "LARGE/SMALL") - 1e-12))
        if k < 1 or k > n:
            return math.nan
        return _escalar_ou_vetor(m[n - k] if maior else m[k - 1])
    return f


def f_countblank(e, faixa):
    if not isinstance(faixa, _FaixaCompilada):
        return 1.0 if faixa is VAZIA or faixa == "" else 0.0
    n = faixa.n - int(faixa.naovazia.sum())
    n += sum(1 for v in faixa.valores_const.values() if v == "")
    return float(n)


def f_quartile(exc):
    def f(e, faixa, q):
        return _percentil(e, faixa, math.floor(_escalar(q, "QUARTILE")) / 4.0, exc)
    return f


def _normal():
    import scipy.special as sp
    return sp


def _cumulativa(c):
    return bool(_escalar(c, "NORM.DIST")) if c is not VAZIA else False


def f_norm_s_dist(e, z, cum=True):
    z = _num(z)
    with np.errstate(all="ignore"):
        r = _normal().ndtr(z) if _cumulativa(cum) else np.exp(-0.5 * np.square(z)) / math.sqrt(2 * math.pi)
    return r if isinstance(r, np.ndarray) and r.ndim else float(r)


def f_normsdist(e, z):
    return f_norm_s_dist(e, z, True)


def f_norm_dist(e, x, mu, sd, cum):
    x, mu, sd = _num(x), _num(mu), _num(sd)
    with np.errstate(all="ignore"):
        z = (x - mu) / sd
        r = _normal().ndtr(z) if _cumulativa(cum) else np.exp(-0.5 * np.square(z)) / (math.sqrt(2 * math.pi) * sd)
        r = np.where(np.asarray(sd) > 0, r, math.nan)
    return r if r.ndim else float(r)


def f_norm_s_inv(e, p):
    p = _num(p)
    with np.errstate(all="ignore"):
        r = np.where((np.asarray(p) > 0) & (np.asarray(p) < 1), _normal().ndtri(np.clip(p, 1e-300, 1 - 1e-16)), math.nan)
    return r if r.ndim else float(r)


def f_norm_inv(e, p, mu, sd):
    mu, sd = _num(mu), _num(sd)
    z = f_norm_s_inv(e, p)
    r = np.where(np.asarray(sd) > 0, mu + sd * np.asarray(z), math.nan)
    return r if r.ndim else float(r)


# -- condicoes (SOMASES e companhia) --------------------------------------------------------
def _curinga(txt):
    """Texto de criterio com * e ? (e ~ para escapar) -> regex (sem maiusculas)."""
    out, i = [], 0
    while i < len(txt):
        ch = txt[i]
        if ch == "~" and i + 1 < len(txt):
            out.append(re.escape(txt[i + 1]))
            i += 2
            continue
        out.append(".*" if ch == "*" else "." if ch == "?" else re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$", re.I | re.S)


def _mascara(e, faixa, criterio):
    """(n, K ou 1): quais celulas da area casam com o criterio (como em SOMASES)."""
    if not isinstance(faixa, _FaixaCompilada):
        raise NaoSuportado("criterio sem area")
    op, alvo = _criterio(criterio)
    num = faixa.numerico
    if isinstance(alvo, float):
        v = faixa.linhas(e, faixa.todas, "todas")
        with np.errstate(invalid="ignore"):
            msk = _CMP[op](v, alvo) & num[:, None]
        if op == "<>":
            msk = msk | ~num[:, None]
        return msk
    ch = ("crit", op, alvo)
    if ch not in faixa._subs:
        r = np.zeros((faixa.n, 1), dtype=bool)
        alvo_u = alvo.upper()
        logico = alvo_u in ("TRUE", "FALSE", "VERDADEIRO", "FALSO")
        padrao = _curinga(alvo) if op in ("=", "<>") and not logico else None
        for p in range(faixa.n):
            v = faixa.valor_fixo(p) if not faixa.numerico[p] or p in faixa.valores_const else 0.0
            if logico:
                casa = isinstance(v, bool) and v == (alvo_u in ("TRUE", "VERDADEIRO"))
            elif alvo == "":
                casa = v is VAZIA or v == ""
            elif isinstance(v, str):
                casa = bool(padrao.match(v)) if padrao else _CMP_PY[op](v.upper(), alvo_u)
                r[p, 0] = casa if op != "<>" else not casa
                continue
            else:
                casa = False
            r[p, 0] = (not casa) if op == "<>" else casa
        faixa._subs[ch] = r
    return faixa._subs[ch]


def _condicoes(e, pares, forma):
    if len(pares) % 2 or not pares:
        raise NaoSuportado("criterios incompletos")
    msk = None
    for faixa, crit in zip(pares[0::2], pares[1::2]):
        if not isinstance(faixa, _FaixaCompilada) or faixa.forma != forma:
            raise NaoSuportado("areas de criterio de tamanhos diferentes")
        m = _mascara(e, faixa, crit)
        msk = m if msk is None else (msk & m)
    return msk


def f_sumifs(e, valores, *pares):
    if not isinstance(valores, _FaixaCompilada):
        raise NaoSuportado("SUMIFS sem area")
    msk = _condicoes(e, pares, valores.forma)
    return _escalar_ou_vetor(np.where(msk, valores.matriz(e), 0.0).sum(axis=0))


def f_countifs(e, *pares):
    if not pares or not isinstance(pares[0], _FaixaCompilada):
        raise NaoSuportado("COUNTIFS sem area")
    return _escalar_ou_vetor(_condicoes(e, pares, pares[0].forma).sum(axis=0).astype(float))


def f_averageifs(e, valores, *pares):
    if not isinstance(valores, _FaixaCompilada):
        raise NaoSuportado("AVERAGEIFS sem area")
    msk = _condicoes(e, pares, valores.forma) & valores.numerico[:, None]
    n = msk.sum(axis=0)
    with np.errstate(all="ignore"):
        r = np.where(n > 0, np.where(msk, valores.matriz(e), 0.0).sum(axis=0) / np.maximum(n, 1), math.nan)
    return _escalar_ou_vetor(r)


def f_averageif(e, faixa, criterio, valores=None):
    return f_averageifs(e, faixa if valores in (None, VAZIA) else valores, faixa, criterio)


def _maxminifs(maior):
    def f(e, valores, *pares):
        if not isinstance(valores, _FaixaCompilada):
            raise NaoSuportado("MAXIFS/MINIFS sem area")
        msk = _condicoes(e, pares, valores.forma) & valores.numerico[:, None]
        v = np.where(msk, valores.matriz(e), -np.inf if maior else np.inf)
        r = v.max(axis=0) if maior else v.min(axis=0)
        return _escalar_ou_vetor(np.where(msk.any(axis=0), r, 0.0))
    return f


# -- procura (PROCV, CORRESP, ...) ----------------------------------------------------------
def _procurar(e, valor, faixa, tipo, curinga=True):
    """Posicao (a partir de 0) do valor numa area de uma linha ou coluna, como CORRESP:
    tipo 0 exato; 1 o maior <= valor (area crescente); -1 o menor >= valor (decrescente);
    2 e -2 (PROCX): o maior <= / o menor >= sem exigir ordem. nan se nao achou."""
    if not isinstance(faixa, _FaixaCompilada) or min(faixa.forma) != 1:
        raise NaoSuportado("procura fora de uma linha ou coluna")
    if valor is VAZIA:
        return math.nan
    valor = _um(valor)
    if isinstance(valor, bool):
        valor = float(valor)
    if isinstance(valor, str):
        textos = [(p, v) for p, v in sorted(faixa.valores_const.items()) if isinstance(v, str)]
        if tipo == 0:
            padrao = _curinga(valor) if curinga else None
            for p, v in textos:
                if (padrao.match(v) if padrao else v.upper() == valor.upper()):
                    return float(p)
            return math.nan
        cand = [p for p, v in textos if (v.upper() <= valor.upper() if tipo > 0 else v.upper() >= valor.upper())]
        return float(cand[-1]) if cand else math.nan
    v = _num(valor)
    P = faixa.pos_num
    if not len(P):
        return math.nan
    vals = faixa.linhas(e, P, "num")
    alvo = v[None, :] if isinstance(v, np.ndarray) else v
    if tipo == 0:
        casa = vals == alvo
        achou = casa.any(axis=0)
        i = np.argmax(casa, axis=0)
    elif tipo in (1, -1):
        casa = (vals <= alvo) if tipo == 1 else (vals >= alvo)
        cont = casa.sum(axis=0)
        achou = cont > 0
        i = np.maximum(cont - 1, 0)
    else:
        ruim = np.inf if tipo == 2 else -np.inf
        dist = np.where((vals <= alvo) if tipo == 2 else (vals >= alvo), alvo - vals if tipo == 2 else vals - alvo, ruim)
        dist = np.where(np.isnan(dist), np.inf, np.abs(dist))
        achou = np.isfinite(dist).any(axis=0)
        i = np.argmin(dist, axis=0)
    r = np.where(achou, P[i].astype(float), math.nan)
    return _escalar_ou_vetor(r)


def _pegar_em(e, faixa, p):
    """Valor da posicao p (escalar ou vetor (K,), com nan = nao achou) de uma area."""
    if not isinstance(p, np.ndarray):
        if not math.isfinite(p) or p < 0 or p >= faixa.n:
            return math.nan
        return faixa.valor(e, int(p))
    ok = np.isfinite(p)
    pi = np.where(ok, p, 0).astype(int)
    un, inv = np.unique(pi, return_inverse=True)
    for q in un:
        if not faixa.numerico[q] and faixa.valores_const.get(q, VAZIA) is not VAZIA:
            raise NaoSuportado("procura que devolve texto e muda com as variaveis")
    m = faixa.linhas(e, un)
    K = max(len(p), m.shape[1])
    inv = np.broadcast_to(inv.ravel(), (K,)) if len(p) == 1 else inv.ravel()
    v = m[inv, np.arange(K) if m.shape[1] > 1 else 0]
    return np.where(np.broadcast_to(ok, (K,)), v, math.nan)


def _tipo_procura(t, padrao=1):
    if t is None or t is VAZIA:
        return padrao
    return int(np.sign(_escalar(t, "tipo de procura")))


def f_match(e, valor, faixa, tipo=None):
    p = _procurar(e, valor, faixa, _tipo_procura(tipo))
    return p + 1.0


def f_vlookup(e, valor, tabela, col, aprox=None):
    if not isinstance(tabela, _FaixaCompilada):
        raise NaoSuportado("PROCV sem area")
    c = int(_escalar(col, "PROCV"))
    if c < 1 or c > tabela.forma[1]:
        return math.nan
    tipo = 1 if aprox is None or aprox is VAZIA or bool(_escalar(aprox, "PROCV")) else 0
    p = _procurar(e, valor, tabela.coluna(0), tipo)
    return _pegar_em(e, tabela.coluna(c - 1), p)


def f_hlookup(e, valor, tabela, lin, aprox=None):
    if not isinstance(tabela, _FaixaCompilada):
        raise NaoSuportado("PROCH sem area")
    r = int(_escalar(lin, "PROCH"))
    if r < 1 or r > tabela.forma[0]:
        return math.nan
    tipo = 1 if aprox is None or aprox is VAZIA or bool(_escalar(aprox, "PROCH")) else 0
    p = _procurar(e, valor, tabela.linha(0), tipo)
    return _pegar_em(e, tabela.linha(r - 1), p)


def f_xlookup(e, valor, procura, retorno, se_nao=None, modo=None, busca=None):
    if not isinstance(retorno, _FaixaCompilada) or not isinstance(procura, _FaixaCompilada) \
            or retorno.n != procura.n:
        raise NaoSuportado("PROCX com areas diferentes")
    m = 0 if modo is None or modo is VAZIA else int(_escalar(modo, "PROCX"))
    if busca not in (None, VAZIA) and int(_escalar(busca, "PROCX")) != 1:
        raise NaoSuportado("PROCX de tras para frente")
    tipo = {0: 0, -1: 2, 1: -2}.get(m)
    if tipo is None:
        raise NaoSuportado("PROCX com curinga")
    p = _procurar(e, valor, procura, tipo, curinga=False)
    r = _pegar_em(e, retorno, p)
    if se_nao not in (None, VAZIA):
        if isinstance(r, np.ndarray):
            r = np.where(np.isfinite(p), r, _num(se_nao))
        elif not (isinstance(p, float) and math.isfinite(p)):
            r = se_nao
    return r


def f_choose(e, i, *valores):
    i = _um(i)
    if isinstance(i, np.ndarray):
        idx = i.astype(int) - 1
        vals = [_num(v) for v in valores]
        if any(isinstance(v, (_FaixaCompilada, _Matriz)) for v in vals):
            raise NaoSuportado("CHOOSE de areas com indice que muda")
        vs = np.array([np.broadcast_to(np.asarray(v, dtype=float), i.shape) for v in vals])
        ok = (idx >= 0) & (idx < len(vals))
        return np.where(ok, vs[np.clip(idx, 0, len(vals) - 1), np.arange(len(i))], math.nan)
    k = _num(i)
    if not math.isfinite(k):
        return math.nan
    k = int(k)
    return valores[k - 1] if 1 <= k <= len(valores) else math.nan


# -- logicas e informacao -------------------------------------------------------------------
def f_ifs(e, *args):
    if len(args) % 2:
        raise NaoSuportado("IFS incompleto")
    r = math.nan
    for cond, val in reversed(list(zip(args[0::2], args[1::2]))):
        r = f_if(e, cond, val, r)
    return r


def f_xor(e, *args):
    n = 0
    for a in args:
        if isinstance(a, _FaixaCompilada):
            n = n + (a.numeros(e) != 0).sum(axis=0)
        else:
            n = n + (np.asarray(_num(a)) != 0)
    r = np.asarray(n) % 2 == 1
    return r if r.ndim else bool(r)


def f_switch(e, expr, *args):
    padrao = args[-1] if len(args) % 2 else math.nan
    r = padrao
    for val, res in reversed(list(zip(args[0::2], args[1::2]))):
        if isinstance(val, np.ndarray):
            raise NaoSuportado("SWITCH com valor que muda")
        if isinstance(expr, np.ndarray):
            r = np.where(expr == _num(val), _num(res), _num(r))
        elif (isinstance(expr, str) and isinstance(val, str) and expr.upper() == val.upper()) or (
                not isinstance(expr, str) and not isinstance(val, str) and _num(expr) == _num(val)):
            r = res
    return r


def f_iserror(e, v):
    if isinstance(v, np.ndarray):
        return ~np.isfinite(v)
    return isinstance(v, float) and not math.isfinite(v)


def f_isnumber(e, v):
    if isinstance(v, np.ndarray):
        return np.isfinite(v) if v.dtype != bool else np.zeros(v.shape, dtype=bool)
    return _e_numero(v) and math.isfinite(v)


def f_isblank(e, v):
    return v is VAZIA


def f_istext(e, v):
    return isinstance(v, str)


def f_n(e, v):
    if isinstance(v, np.ndarray):
        return v.astype(float)
    return float(v) if _e_numero(v) or isinstance(v, bool) else 0.0


def _arred(fn):
    def f(e, x, d=0.0):
        x, d = _num(x), _num(d)
        if isinstance(d, np.ndarray):
            raise NaoSuportado("casas que mudam")
        p = 10.0 ** int(d)
        r = fn(np.asarray(x) * p) / p
        return r if isinstance(x, np.ndarray) else float(r)
    return f


def _round_excel(v):
    return np.sign(v) * np.floor(np.abs(v) + 0.5)


FUNCOES = {
    "SUM": f_sum, "MIN": f_min, "MAX": f_max, "AVERAGE": f_average,
    "STDEV.P": f_stdev_p, "STDEVP": f_stdev_p, "STDEV.S": f_stdev_s, "STDEV": f_stdev_s,
    "VAR.P": f_var_p, "VARP": f_var_p, "VAR.S": f_var_s, "VAR": f_var_s,
    "COUNT": f_count, "COUNTA": f_counta, "SUMPRODUCT": f_sumproduct,
    "SQRT": f_sqrt, "ABS": f_abs, "EXP": f_exp, "LN": f_ln, "POWER": f_power,
    "SUMIF": f_sumif, "COUNTIF": f_countif, "INDEX": f_index,
    "SLOPE": f_slope, "INTERCEPT": f_intercept, "CORREL": f_correl, "PEARSON": f_correl,
    "RSQ": f_rsq, "COVARIANCE.P": f_covariance_p, "COVAR": f_covariance_p,
    "COVARIANCE.S": f_covariance_s,
    "PERCENTILE.EXC": f_percentile_exc, "PERCENTILE.INC": f_percentile_inc,
    "PERCENTILE": f_percentile_inc,
    "IF": f_if, "IFERROR": f_iferror, "AND": f_and, "OR": f_or, "NOT": f_not,
    "ROUND": _arred(_round_excel), "ROUNDDOWN": _arred(np.trunc),
    "ROUNDUP": _arred(lambda v: np.sign(v) * np.ceil(np.abs(v))),
    # matematica
    "INT": _elem(np.floor), "TRUNC": _elem(_trunc), "MOD": _elem(_mod), "SIGN": _elem(np.sign),
    "PI": lambda e: math.pi, "SIN": _elem(np.sin), "COS": _elem(np.cos), "TAN": _elem(np.tan),
    "ASIN": _elem(np.arcsin), "ACOS": _elem(np.arccos), "ATAN": _elem(np.arctan), "ATAN2": _elem(_atan2),
    "SINH": _elem(np.sinh), "COSH": _elem(np.cosh), "TANH": _elem(np.tanh),
    "DEGREES": _elem(np.degrees), "RADIANS": _elem(np.radians),
    "LOG": _elem(_log), "LOG10": _elem(lambda x: _log(x, 10.0)), "QUOTIENT": _elem(_quociente),
    "FLOOR": _elem(_floor), "CEILING": _elem(_ceiling), "FLOOR.MATH": _elem(_floor_math),
    "CEILING.MATH": _elem(_ceiling_math), "MROUND": _elem(_mround),
    "PRODUCT": f_product, "SUMSQ": f_sumsq,
    # estatistica
    "MEDIAN": f_median, "GEOMEAN": f_geomean, "HARMEAN": f_harmean, "DEVSQ": f_devsq, "AVEDEV": f_avedev,
    "SKEW": f_skew, "KURT": f_kurt, "LARGE": _k_esimo(True), "SMALL": _k_esimo(False),
    "COUNTBLANK": f_countblank,
    "QUARTILE": f_quartile(False), "QUARTILE.INC": f_quartile(False), "QUARTILE.EXC": f_quartile(True),
    "NORM.S.DIST": f_norm_s_dist, "NORMSDIST": f_normsdist, "NORM.DIST": f_norm_dist, "NORMDIST": f_norm_dist,
    "NORM.S.INV": f_norm_s_inv, "NORMSINV": f_norm_s_inv, "NORM.INV": f_norm_inv, "NORMINV": f_norm_inv,
    # condicoes
    "SUMIFS": f_sumifs, "COUNTIFS": f_countifs, "AVERAGEIF": f_averageif, "AVERAGEIFS": f_averageifs,
    "MAXIFS": _maxminifs(True), "MINIFS": _maxminifs(False),
    # procura
    "MATCH": f_match, "VLOOKUP": f_vlookup, "HLOOKUP": f_hlookup, "XLOOKUP": f_xlookup, "CHOOSE": f_choose,
    # logicas e informacao
    "IFS": f_ifs, "XOR": f_xor, "SWITCH": f_switch, "TRUE": lambda e: True, "FALSE": lambda e: False,
    "IFNA": f_iferror, "ISERROR": f_iserror, "ISERR": f_iserror, "ISNA": f_iserror, "ISNUMBER": f_isnumber,
    "ISBLANK": f_isblank, "ISTEXT": f_istext, "N": f_n,
}
