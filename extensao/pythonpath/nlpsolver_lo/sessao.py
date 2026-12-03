# -*- coding: utf-8 -*-
"""
Um solve completo, do lado do LibreOffice.

  1. le o modelo salvo na planilha;
  2. abre (ou reaproveita) o Python externo com SciPy;
  3. bloqueia a tela e entrega o problema ao programa externo;
  4. atende os pedidos dele (avaliar, gradiente, progresso) ate o "fim";
  5. confere a solucao NA PLANILHA (restricoes e limites) e decide se a
     mantem ou se restaura os valores originais;
  6. monta o relatorio (texto em portugues e um dicionario com os numeros).
"""

import json
import math
import os
import time
import traceback

from . import VERSAO
from .avaliador import Avaliador
from .canal import ErroCanal, descartar_canal, obter_canal, pasta_logs
from .modelo import ErroModelo, ler_modelo

STATUS = {
    "otimo": "o solver convergiu para uma solucao otima",
    "parou": "o solver parou sem confirmar que a solucao e otima",
    "limite_iteracoes": "o solver atingiu o limite de iteracoes",
    "interrompido": "o solve foi interrompido",
    "inviavel": "o problema nao tem solucao viavel",
    "ilimitado": "o objetivo pode melhorar sem limite (problema ilimitado)",
    "nao_linear": "o modelo nao e linear",
    "falhou": "o solver falhou",
    "erro": "erro",
}


# ---------------------------------------------------------------------------
# Atendimento dos pedidos do programa externo
# ---------------------------------------------------------------------------

def servir(canal, avaliador, progresso=None, timeout=3600.0):
    """Responde aval/grad/progresso ate chegar o 'fim'; devolve a mensagem 'fim'."""
    while True:
        msg = canal.receber(timeout=timeout)
        cmd = msg.get("cmd")
        if cmd == "fim":
            canal.enviar({"ok": True})
            return msg
        try:
            if cmd == "aval":
                resp = {"ok": True, "y": avaliador.aval(msg["x"])}
            elif cmd == "grad":
                y, dy = avaliador.grad(msg["x"], msg["h"])
                resp = {"ok": True, "y": y, "dy": dy}
            elif cmd == "progresso":
                parar = bool(progresso(msg)) if progresso is not None else False
                resp = {"ok": True, "parar": parar}
            else:
                resp = {"ok": False, "erro": "comando desconhecido: %r" % cmd}
        except Exception as e:
            resp = {"ok": False, "erro": "%s: %s" % (type(e).__name__, e)}
        canal.enviar(resp)


# ---------------------------------------------------------------------------
# Conferencia da solucao na planilha
# ---------------------------------------------------------------------------

def _valor(fonte, x, y):
    tipo, v = fonte
    if tipo == "x":
        return x[int(v)]
    if tipo == "y":
        return y[int(v)]
    return float(v)


def conferir(m, x, y, tol=1e-6):
    """Maior violacao (relativa a max(1, |lado direito|)) e onde ela ocorre."""
    pior, onde = 0.0, None

    def anotar(v, texto):
        nonlocal pior, onde
        if v > pior or (math.isnan(v) and not math.isnan(pior)):
            pior, onde = v, texto

    linhas = list(m.linhas)
    if m.sentido == "valor" and m.obj_indice is not None:
        linhas.append({"rel": "=", "a": ["y", m.obj_indice], "b": ["c", m.valor_alvo],
                       "origem": "objetivo = valor desejado"})
    for linha in linhas:
        a = _valor(linha["a"], x, y)
        b = _valor(linha["b"], x, y)
        if not (math.isfinite(a) and math.isfinite(b)):
            anotar(math.inf, linha["origem"] + " (celula com erro ou sem numero)")
            continue
        rel = linha["rel"]
        if rel == "<=":
            v = max(0.0, a - b)
        elif rel == ">=":
            v = max(0.0, b - a)
        else:
            v = abs(a - b)
        anotar(v / max(1.0, abs(b)), "%s (%s: %.10g %s %.10g)" % (
            linha["origem"], _nome_fonte(m, linha["a"]), a, rel, b))
    for j in range(m.n):
        if x[j] < m.lb[j]:
            anotar((m.lb[j] - x[j]) / max(1.0, abs(m.lb[j])), "limite inferior de %s" % m.nomes_x[j])
        if x[j] > m.ub[j]:
            anotar((x[j] - m.ub[j]) / max(1.0, abs(m.ub[j])), "limite superior de %s" % m.nomes_x[j])
    for j in m.inteiras:
        anotar(abs(x[j] - round(x[j])), "%s deveria ser inteiro" % m.nomes_x[j])
    return pior, onde, pior <= tol


def _nome_fonte(m, fonte):
    tipo, v = fonte
    if tipo == "x":
        return m.nomes_x[int(v)]
    if tipo == "y":
        return m.nomes_y[int(v)]
    return repr(v)


def _objetivo(m, y):
    if m.obj_indice is None:
        return None
    return y[m.obj_indice]


def _melhor(m, f_novo, f_velho):
    if f_novo is None or f_velho is None or not math.isfinite(f_velho):
        return True
    if m.sentido == "max":
        return f_novo >= f_velho
    if m.sentido == "min":
        return f_novo <= f_velho
    if m.sentido == "valor":
        return abs(f_novo - m.valor_alvo) <= abs(f_velho - m.valor_alvo)
    return True


# ---------------------------------------------------------------------------
# Solve completo
# ---------------------------------------------------------------------------

def resolver_documento(doc, opcoes=None, progresso=None):
    """Resolve o modelo salvo em 'doc'. Devolve um dicionario com o resultado.

    opcoes (todas opcionais), repassadas ao programa externo:
      metodo           "auto" (padrao), "lp" ou "slsqp"
      escala_objetivo  "auto" (padrao), "asinh" ou "nenhuma"
      passo            passo relativo da diferenca finita (padrao 1e-6)
      max_iter, ftol, tempo_max, tol_restricoes
    e usadas aqui:
      manter           "auto" (padrao): mantem a solucao se ela cumpre as
                       restricoes e nao piora o objetivo; "nunca": sempre
                       restaura; "sempre": escreve o ponto final de qualquer jeito
    """
    opcoes = dict(opcoes or {})
    manter = opcoes.pop("manter", "auto")
    tol = float(opcoes.get("tol_restricoes", 1e-6))
    r = {"versao": VERSAO, "status": "erro", "mantida": False, "opcoes": dict(opcoes, manter=manter)}
    t0 = time.perf_counter()

    try:
        m = ler_modelo(doc)
    except ErroModelo as e:
        r["mensagem"] = str(e)
        r["status"] = "erro_modelo"
        return r
    r["modelo"] = m.descrever()
    r["n"], r["m"] = m.n, m.m

    try:
        canal = obter_canal()
    except ErroCanal as e:
        r["mensagem"] = str(e)
        r["status"] = "sem_python"
        return r
    r["python"] = dict(canal.info or {})
    r["t_partida"] = time.perf_counter() - t0

    av = Avaliador(doc, m)
    av.iniciar()
    x_final = None
    try:
        y0 = av.aval(m.x0)
        r["objetivo_inicial"] = _objetivo(m, y0)
        v0, onde0, ok0 = conferir(m, m.x0, y0, tol)
        r["viavel_inicial"], r["violacao_inicial"] = ok0, v0
        t1 = time.perf_counter()
        canal.enviar({"cmd": "resolver", "modelo": m.para_solver(), "opcoes": opcoes})
        fim = servir(canal, av, progresso)
        r["t_solver"] = time.perf_counter() - t1
        for k in ("status", "mensagem", "metodo", "iteracoes", "tentativas", "aviso",
                  "erro_linearidade", "pedidos", "t_externo"):
            if k in fim:
                r[k] = fim[k]
        x = fim.get("x")
        if x is not None:
            y = av.aval(x)
            v, onde, ok = conferir(m, x, y, tol)
            f = _objetivo(m, y)
            r.update({"x": list(x), "objetivo": f, "viavel": ok, "violacao": v, "pior_restricao": onde})
            if manter == "sempre":
                x_final = x
            elif manter == "auto" and ok and (not ok0 or _melhor(m, f, r["objetivo_inicial"])):
                x_final = x
        r["mantida"] = x_final is not None
    except Exception as e:
        # Erro no meio do protocolo: o processo externo pode estar num estado
        # qualquer, entao e descartado (o proximo solve abre outro).
        descartar_canal()
        r["status"] = "erro"
        r["mensagem"] = "%s: %s" % (type(e).__name__, e)
        r["traceback"] = traceback.format_exc()
        x_final = None
        r["mantida"] = False
    finally:
        av.finalizar(x_final)
        r["avaliacoes"] = av.n_aval
        r["t_planilha"] = av.t_planilha
        r["t_total"] = time.perf_counter() - t0
    if r["mantida"]:
        # Le de novo, ja com a tela liberada, para o relatorio.
        try:
            r["objetivo"] = m.objetivo.ler()[0] if m.objetivo is not None else None
        except Exception:
            pass
    r["nomes_x"] = m.nomes_x
    return r


# ---------------------------------------------------------------------------
# Relatorio
# ---------------------------------------------------------------------------

def _fmt(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return "%.10g" % v
    return str(v)


def resumo(r):
    """Texto curto para a caixa de mensagem."""
    L = []
    st = r.get("status")
    if st in ("erro_modelo", "sem_python") or (st == "erro" and "objetivo" not in r):
        L.append("O solve nao foi concluido.")
        L.append("")
        L.append(r.get("mensagem", ""))
        L.append("")
        L.append("Os valores da planilha nao foram alterados.")
        return "\n".join(L)
    L.append("Resultado: %s." % STATUS.get(st, st))
    if r.get("mensagem") and st not in ("otimo",):
        L.append("Mensagem: %s" % r["mensagem"])
    if r.get("aviso"):
        L.append("Aviso: %s" % r["aviso"])
    L.append("")
    L.append("Objetivo inicial: %s" % _fmt(r.get("objetivo_inicial")))
    if "objetivo" in r:
        L.append("Objetivo final:   %s" % _fmt(r.get("objetivo")))
    if "viavel" in r:
        if r["viavel"]:
            L.append("Restricoes: todas cumpridas (maior violacao %.2g)." % r.get("violacao", 0.0))
        else:
            L.append("Restricoes: NAO cumpridas. Pior: %s (violacao %.3g)."
                     % (r.get("pior_restricao"), r.get("violacao", float("nan"))))
    L.append("")
    if r.get("mantida"):
        L.append("A solucao foi escrita na planilha.")
    else:
        L.append("Os valores originais foram restaurados.")
    L.append("")
    L.append("Metodo: %s; iteracoes: %s; avaliacoes da planilha: %s"
             % (r.get("metodo", "-"), _fmt(r.get("iteracoes")), _fmt(r.get("avaliacoes"))))
    L.append("Tempo: %.1f s (planilha %.1f s)" % (r.get("t_total", 0.0), r.get("t_planilha", 0.0)))
    return "\n".join(L)


def relatorio(r, nome_doc=""):
    """Texto completo, para o arquivo de log."""
    L = ["Solver NLP para LibreOffice %s - relatorio do solve" % r.get("versao", ""),
         "Data: %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
         "Planilha: %s" % nome_doc, ""]
    L.append(resumo(r))
    L.append("")
    if r.get("tentativas"):
        L.append("Tentativas: %s" % r["tentativas"])
    if r.get("python"):
        p = r["python"]
        L.append("Python externo: %s (%s), SciPy %s, NumPy %s"
                 % (p.get("python"), p.get("executavel"), p.get("scipy"), p.get("numpy")))
    for chave, texto in (("t_partida", "abrir o Python externo"), ("t_solver", "solve"),
                         ("t_externo", "dentro do programa externo"), ("t_planilha", "na planilha")):
        if chave in r:
            L.append("Tempo %s: %.2f s" % (texto, r[chave]))
    if "pedidos" in r:
        L.append("Pedidos pelo canal: %s" % r["pedidos"])
    L.append("Opcoes: %s" % json.dumps(r.get("opcoes", {}), ensure_ascii=False))
    if r.get("modelo"):
        L.append("")
        L.append("Modelo:")
        L.extend("  " + s for s in r["modelo"])
    if r.get("x") is not None:
        L.append("")
        L.append("Ponto final (%s):" % ("escrito na planilha" if r.get("mantida") else "nao escrito"))
        nomes = r.get("nomes_x") or []
        diferentes = [(nomes[j] if j < len(nomes) else "x%d" % j, v) for j, v in enumerate(r["x"]) if v != 0.0]
        L.append("  %d de %d variaveis diferentes de zero" % (len(diferentes), len(r["x"])))
        for nome, v in diferentes[:300]:
            L.append("  %-14s %.10g" % (nome, v))
    if r.get("traceback"):
        L.append("")
        L.append(r["traceback"])
    return "\n".join(L) + "\n"


def gravar(r, nome_doc="", caminho=None):
    """Grava o relatorio (.txt) e os numeros (.json). Devolve o caminho do .txt."""
    if caminho is None:
        base = os.path.splitext(os.path.basename(nome_doc or ""))[0] or "sem_nome"
        base = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in base)
        caminho = os.path.join(pasta_logs(), "solve_%s.txt" % base)
    texto = relatorio(r, nome_doc)
    with open(caminho + ".tmp", "w", encoding="utf-8") as fh:
        fh.write(texto)
    os.replace(caminho + ".tmp", caminho)
    base = os.path.splitext(caminho)[0]
    with open(base + ".json.tmp", "w", encoding="utf-8") as fh:
        json.dump(_para_json(r), fh, ensure_ascii=False, indent=1)
    os.replace(base + ".json.tmp", base + ".json")
    return caminho


def _para_json(obj):
    if isinstance(obj, dict):
        return {k: _para_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_para_json(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return str(obj)
    return obj
