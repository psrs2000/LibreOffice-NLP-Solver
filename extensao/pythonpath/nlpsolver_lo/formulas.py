# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Le as formulas e os valores das folhas, no formato do Excel, para o
tradutor do Python externo (que avalia o modelo sem recalcular a planilha).

O LibreOffice devolve as formulas no formato da API dele (SUM(A1;B2),
$Folha.A1, FLOOR.XCL...); o tradutor entende o formato do Excel (SUM(A1,B2),
Folha!A1, FLOOR...). Pedir ao LibreOffice a formula de cada celula no formato
do Excel (FormulaParser com a gramatica OOXML) e exato mas lento (algumas
chamadas por celula), entao a conversao e feita aqui, no texto: separadores,
nomes de folha e nomes de funcao (estes perguntados ao LibreOffice uma vez por
nome). O que foge do comum (matriz {..}, intersecao, referencia externa, 3D...)
vai pelo caminho exato.

So sao lidas as celulas de que o modelo depende (seguindo as referencias a
partir das saidas): numa pasta grande com um modelo pequeno, o custo e o do
modelo. As outras celulas com formula vao marcadas (NAO_LIDA); se o tradutor
precisar de alguma, ele recusa e o solve avalia pela planilha.
"""

import re
import time

import uno

LIMITE_CELULAS = 3000000
# Formula matricial de varias celulas: o tradutor nao conhece esta funcao, entao
# recusa a celula se ela mudar com as variaveis (e avalia pela planilha); as
# referencias de dentro ficam, para ele saber de que a celula depende.
MATRICIAL = "=FORMULA_MATRICIAL_DO_LIBREOFFICE(%s)"


def col_letras(j):
    """0 -> A, 25 -> Z, 26 -> AA."""
    t = ""
    j += 1
    while j:
        j, r = divmod(j - 1, 26)
        t = chr(65 + r) + t
    return t


def nome_folha(nome):
    """Nome de folha como o Excel escreve numa referencia."""
    simples = nome.replace("_", "a").replace(".", "a").isalnum() and not nome[:1].isdigit()
    return nome if simples else "'" + nome.replace("'", "''") + "'"


def endereco(doc, area):
    """Area (objeto do LibreOffice) -> 'Folha!A1:B2'."""
    ra = area.getRangeAddress()
    folha = doc.Sheets.getByIndex(ra.Sheet).Name
    return "%s!%s%d:%s%d" % (nome_folha(folha), col_letras(ra.StartColumn), ra.StartRow + 1,
                            col_letras(ra.EndColumn), ra.EndRow + 1)


class _Escritor(object):
    """Tokens de uma formula -> texto no formato do Excel."""

    def __init__(self, doc):
        K = uno.getConstantByName
        self.parser = doc.createInstance("com.sun.star.sheet.FormulaParser")
        mapper = doc.createInstance("com.sun.star.sheet.FormulaOpCodeMapper")
        mapa = mapper.getAvailableMappings(K("com.sun.star.sheet.FormulaLanguage.OOXML"),
                                           K("com.sun.star.sheet.FormulaMapGroup.ALL_EXCEPT_SPECIAL"))
        uno.invoke(self.parser, "setPropertyValue",
                   ("OpCodeMap", uno.Any("[]com.sun.star.sheet.FormulaOpCodeMapEntry", mapa)))
        self.parser.setPropertyValue("FormulaConvention", K("com.sun.star.sheet.AddressConvention.XL_OOX"))
        self.pos = uno.createUnoStruct("com.sun.star.table.CellAddress")

    def texto(self, tokens, folha, col, lin):
        self.pos.Sheet, self.pos.Column, self.pos.Row = folha, col, lin
        return "=" + self.parser.printFormula(tokens, self.pos)


_ERROS = re.compile(r"#(?:NULL!|DIV/0!|VALUE!|REF!|NAME\?|NUM!|N/A)")
_TEXTO = re.compile(r'("(?:[^"]|"")*")')
_PARTE = r"(\$?[A-Za-z]{1,3}\$?\d+|\$?[A-Za-z]{1,3}(?=:)|(?<=:)\$?[A-Za-z]{1,3}(?![\w.(])|\$?\d+(?=:)|(?<=:)\$?\d+(?![\w.]))"
_FUNCAO = re.compile(r"(?<![\w.])([^\W\d][\w.]*)(\s*\()")
_DECIMAL = re.compile(r"\d*\.\d+|\d+\.")


class _Conversor(object):
    """Texto da API do LibreOffice -> texto do Excel; None quando nao sabe."""

    def __init__(self, doc, esc):
        self.esc = esc
        K = uno.getConstantByName
        self.parser_api = doc.createInstance("com.sun.star.sheet.FormulaParser")
        mapper = doc.createInstance("com.sun.star.sheet.FormulaOpCodeMapper")
        mapa = mapper.getAvailableMappings(K("com.sun.star.sheet.FormulaLanguage.API"),
                                           K("com.sun.star.sheet.FormulaMapGroup.ALL_EXCEPT_SPECIAL"))
        uno.invoke(self.parser_api, "setPropertyValue",
                   ("OpCodeMap", uno.Any("[]com.sun.star.sheet.FormulaOpCodeMapEntry", mapa)))
        self.parser_api.setPropertyValue("FormulaConvention", K("com.sun.star.sheet.AddressConvention.OOO"))
        self.pos = uno.createUnoStruct("com.sun.star.table.CellAddress")
        self.funcoes = {}
        nomes = [doc.Sheets.getByIndex(i).Name for i in range(doc.Sheets.getCount())]
        self.folha_excel = {}
        alts = []
        for n in nomes:
            for forma in ("'" + n.replace("'", "''") + "'", n):
                self.folha_excel[forma] = nome_folha(n)
                alts.append(forma)
        alts.sort(key=len, reverse=True)
        folha = r"(?<![\w.'])\$?(%s)\." % "|".join(re.escape(a) for a in alts)
        self.re_area = re.compile(folha + _PARTE + r":" + folha + _PARTE)
        self.re_ref = re.compile(folha + _PARTE)

    def funcao(self, nome):
        """Nome da funcao no Excel (o LibreOffice converte "=NOME()" uma vez)."""
        chave = nome.upper()
        r = self.funcoes.get(chave)
        if r is None:
            try:
                t = self.esc.parser.printFormula(self.parser_api.parseFormula("=%s()" % nome, self.pos), self.pos)
                r = t[:-2] if t.endswith("()") and "(" not in t[:-2] else ""
            except Exception:
                r = ""
            r = re.sub(r"^(?:_xlfn\.|_xlws\.)+", "", r)
            self.funcoes[chave] = r
        return r or None

    def texto(self, f):
        partes = _TEXTO.split(f)
        out = []
        for k, p in enumerate(partes):
            if k % 2:
                out.append(p)          # texto entre aspas: fica igual
                continue
            q = _ERROS.sub("", p)
            if any(c in q for c in "{}~!#[]@"):
                return None            # matriz, uniao, intersecao, externa...
            q = self.re_ref.sub("", self.re_area.sub("", q))
            if "'" in q or "." in _DECIMAL.sub("", _FUNCAO.sub("(", q)):
                return None            # folha que nao reconheci, nome com ponto...
            p = self._folhas(p)
            if p is None:
                return None
            p = p.replace(";", ",")
            falhou = []

            def fn(m):
                r = self.funcao(m.group(1))
                if r is None:
                    falhou.append(m.group(1))
                    return m.group(0)
                return r + m.group(2)
            p = _FUNCAO.sub(fn, p)
            if falhou:
                return None
            out.append(p)
        return "".join(out)

    def _folhas(self, p):
        erro = []

        def area(m):
            f1, a, f2, b = m.group(1), m.group(2), m.group(3), m.group(4)
            if self.folha_excel[f1] != self.folha_excel[f2]:
                erro.append(1)         # area 3D
                return m.group(0)
            return "%s!%s:%s" % (self.folha_excel[f1], a, b)
        p = self.re_area.sub(area, p)
        if erro:
            return None
        return self.re_ref.sub(lambda m: "%s!%s" % (self.folha_excel[m.group(1)], m.group(2)), p)


# Celula com formula que nao foi lida: o tradutor recusa a traducao se precisar dela.
NAO_LIDA = "=FORMULA_NAO_LIDA_PELO_SOLVER()"
MAX_EXATAS = 2000      # formulas fora do comum (caminho exato, ~0,2 ms cada) antes de desistir

# referencias no formato do Excel, para seguir as dependencias (sobrar nao faz mal)
_F = r"(?:(?P<f>'(?:[^']|'')+'|[^\W\d][\w.]*)!)?"
_CEL = r"\$?[A-Za-z]{1,3}\$?\d+"
_REF = re.compile(r"(?<![\w.$'!])" + _F + r"(?:(?P<a>" + _CEL + r")(?::(?P<b>" + _CEL + r"))?"
                  r"|(?P<c1>\$?[A-Za-z]{1,3}):(?P<c2>\$?[A-Za-z]{1,3})|(?P<r1>\$?\d+):(?P<r2>\$?\d+))(?![\w(!])")
_NOME = re.compile(r"(?<![\w.$'!])([^\W\d][\w.]*)(?![\w(!])")
_CEL_PARTES = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")


class NaoLeio(Exception):
    """As formulas de que o modelo depende nao dao para traduzir (motivo no texto)."""


def _col(letras):
    n = 0
    for ch in letras.upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


class _Folha(object):
    def __init__(self, ws, s, F, D):
        self.ws, self.s, self.nome = ws, s, ws.Name
        self.F = F
        self.nl = len(F)
        self.nc = len(F[0]) if F else 0
        self.V = [list(l) for l in D]
        self.saida = []
        for i, lf in enumerate(F):
            linha = [""] * len(lf)
            for j, f in enumerate(lf):
                if f and f[0] in "={":
                    linha[j] = NAO_LIDA
                    if self.V[i][j] is None:      # formula com erro
                        self.V[i][j] = "#N/A"
            self.saida.append(linha)
        self.matrizes = {}


class _Leitor(object):
    """Le so as celulas de que as saidas dependem (e as folhas onde elas estao)."""

    def __init__(self, doc, limite, pulso):
        self.doc = doc
        self.esc = _Escritor(doc)
        self.conv = _Conversor(doc, self.esc)
        self.limite, self.pulso = limite, pulso
        self.indice = {}
        for s in range(doc.Sheets.getCount()):
            self.indice[doc.Sheets.getByIndex(s).Name.upper()] = s
        self.lidas, self.puladas = {}, []
        self.celulas = self.n_formulas = self.n_lidas = self.n_exatas = 0
        self.cobertura = {}
        self.pilha = []
        self.definidos, self.nomes = self._nomes()
        self.nomes_vistos = set()

    # -- folhas e celulas
    def folha(self, s):
        if s in self.lidas:
            return self.lidas[s]
        ws = self.doc.Sheets.getByIndex(s)
        cur = ws.createCursor()
        cur.gotoEndOfUsedArea(False)
        ra = cur.getRangeAddress()
        n = (ra.EndRow + 1) * (ra.EndColumn + 1)
        if self.celulas + n > self.limite:
            self.puladas.append("%s (%d células)" % (ws.Name, n))
            self.lidas[s] = None
            return None
        self.celulas += n
        rng = ws.getCellRangeByPosition(0, 0, ra.EndColumn, ra.EndRow)
        f = _Folha(ws, s, rng.getFormulaArray(), rng.getDataArray())
        self.n_formulas += sum(1 for l in f.saida for t in l if t)
        self.lidas[s] = f
        return f

    def _novos(self, chave, a, b):
        """Pedacos de [a, b] desta coluna ainda nao visitados (e marca)."""
        feitos = self.cobertura.setdefault(chave, [])
        novos, x = [], a
        for (u, v) in feitos:
            if v < x or u > b:
                continue
            if u > x:
                novos.append((x, u - 1))
            x = max(x, v + 1)
            if x > b:
                break
        if x <= b:
            novos.append((x, b))
        if novos:
            feitos.extend(novos)
            feitos.sort()
            junto = [list(feitos[0])]
            for (u, v) in feitos[1:]:
                if u <= junto[-1][1] + 1:
                    junto[-1][1] = max(junto[-1][1], v)
                else:
                    junto.append([u, v])
            self.cobertura[chave] = [tuple(t) for t in junto]
        return novos

    def visitar(self, s, l1, c1, l2, c2):
        f = self.folha(s)
        if f is None:
            return
        l2, c2 = min(l2, f.nl - 1), min(c2, f.nc - 1)
        for c in range(max(c1, 0), c2 + 1):
            for a, b in self._novos((s, c), max(l1, 0), l2):
                for r in range(a, b + 1):
                    t = f.F[r][c]
                    if t and t[0] in "={":
                        self.pilha.append((f, r, c))

    def ler(self, f, i, j):
        t = f.F[i][j]
        if t[0] == "{":
            if (i, j) not in f.matrizes:
                _matricial(f.ws, self.esc, f.s, i, j, f.matrizes)
            x = f.matrizes[(i, j)]
        else:
            x = self.conv.texto(t)
            if x is None:
                if "[" in _TEXTO.sub("", t):
                    raise NaoLeio("referência de tabela em %s!%s%d" % (f.nome, col_letras(j), i + 1))
                self.n_exatas += 1
                if self.n_exatas > MAX_EXATAS:
                    raise NaoLeio("mais de %d fórmulas fora do comum" % MAX_EXATAS)
                x = self.esc.texto(f.ws.getCellByPosition(j, i).getTokens(), f.s, j, i)
        f.saida[i][j] = x
        self.n_lidas += 1
        self.seguir(x, f.s)

    # -- dependencias
    def seguir(self, texto, s_padrao):
        sem = _TEXTO.sub('""', texto)
        for m in _REF.finditer(sem):
            s = s_padrao
            if m.group("f"):
                nome = m.group("f")
                nome = nome[1:-1].replace("''", "'") if nome.startswith("'") else nome
                s = self.indice.get(nome.upper())
                if s is None:
                    continue           # folha de outro arquivo: o tradutor recusa
            if m.group("a"):
                l1, c1 = self._cel(m.group("a"))
                l2, c2 = self._cel(m.group("b")) if m.group("b") else (l1, c1)
            elif m.group("c1"):
                l1, l2 = 0, 1 << 30
                c1, c2 = _col(m.group("c1").lstrip("$")), _col(m.group("c2").lstrip("$"))
            else:
                c1, c2 = 0, 1 << 14
                l1, l2 = int(m.group("r1").lstrip("$")) - 1, int(m.group("r2").lstrip("$")) - 1
            self.visitar(s, min(l1, l2), min(c1, c2), max(l1, l2), max(c1, c2))
        for m in _NOME.finditer(sem):
            u = m.group(1).upper()
            for folha_nome, ref in self.nomes.get(u, ()):
                chave = (folha_nome, u)
                if chave in self.nomes_vistos:
                    continue
                self.nomes_vistos.add(chave)
                s = self.indice.get(folha_nome.upper(), s_padrao) if folha_nome else s_padrao
                self.seguir(ref, s)

    @staticmethod
    def _cel(t):
        m = _CEL_PARTES.match(t)
        return int(m.group(2)) - 1, _col(m.group(1))

    def _nomes(self):
        """Nomes definidos (os da pasta e os de cada folha), menos os solver_*."""
        out, por_nome = [], {}
        listas = [(None, self.doc.NamedRanges)]
        for s in range(self.doc.Sheets.getCount()):
            ws = self.doc.Sheets.getByIndex(s)
            try:
                listas.append((ws.Name, ws.NamedRanges))
            except Exception:
                pass
        for folha, nomes in listas:
            for nome in nomes.getElementNames():
                if nome.lower().startswith("solver_"):
                    continue
                try:
                    nr = nomes.getByName(nome)
                    ref = self.conv.texto("=" + nr.getContent())
                    if ref is None:
                        pos = nr.getReferencePosition()
                        ref = self.esc.texto(nr.getTokens(), pos.Sheet, pos.Column, pos.Row)
                    ref = ref[1:]
                except Exception:
                    continue
                out.append({"folha": folha, "nome": nome, "ref": ref})
                por_nome.setdefault(nome.upper(), []).append((folha, ref))
        return out, por_nome

    def executar(self, saidas, variaveis):
        for (s, l1, c1, l2, c2) in variaveis:
            self.folha(s)
        for (s, l1, c1, l2, c2) in saidas:
            self.visitar(s, l1, c1, l2, c2)
        k = 0
        while self.pilha:
            self.ler(*self.pilha.pop())
            k += 1
            if self.pulso is not None and k % 1000 == 0:
                self.pulso()


def _area(a):
    ra = a.getRangeAddress()
    return (ra.Sheet, ra.StartRow, ra.StartColumn, ra.EndRow, ra.EndColumn)


def ler_folhas(doc, saidas, variaveis, limite=LIMITE_CELULAS, pulso=None):
    """Le as celulas de que as saidas dependem (saidas e variaveis: areas do LibreOffice).
    Devolve {"folhas": {nome: {"end", "formulas", "valores"}}, "definidos": [...],
    "puladas": [...], "celulas", "formulas", "lidas", "exatas", "t"} (o formato que
    tradutor.Folhas recebe); NaoLeio se o modelo depende de algo que nao da para traduzir."""
    t0 = time.perf_counter()
    lt = _Leitor(doc, limite, pulso)
    lt.executar([_area(a) for a in saidas], [_area(a) for a in variaveis])
    folhas = {}
    for f in lt.lidas.values():
        if f is None:
            continue
        folhas[f.nome] = {"end": "A1:%s%d" % (col_letras(max(f.nc - 1, 0)), max(f.nl, 1)),
                          "formulas": f.saida or [[""]], "valores": f.V or [[""]]}
    return {"folhas": folhas, "definidos": lt.definidos, "puladas": lt.puladas,
            "celulas": lt.celulas, "formulas": lt.n_formulas, "lidas": lt.n_lidas,
            "exatas": lt.n_exatas, "t": time.perf_counter() - t0}


def _matricial(ws, esc, s, i, j, matrizes):
    """Texto das celulas da formula matricial que contem (i, j). A de uma
    celula so e uma formula comum; a de varias vira MATRICIAL."""
    cur = ws.createCursorByRange(ws.getCellByPosition(j, i))
    cur.collapseToCurrentArray()
    ra = cur.getRangeAddress()
    i0, j0 = ra.StartRow, ra.StartColumn
    texto = esc.texto(ws.getCellByPosition(j0, i0).getTokens(), s, j0, i0)
    if ra.EndRow == i0 and ra.EndColumn == j0:
        matrizes[(i, j)] = texto
        return
    marcado = MATRICIAL % texto[1:]
    for ii in range(i0, ra.EndRow + 1):
        for jj in range(j0, ra.EndColumn + 1):
            matrizes[(ii, jj)] = marcado
    matrizes.setdefault((i, j), marcado)
