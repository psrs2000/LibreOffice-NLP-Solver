# -*- coding: utf-8 -*-
"""
Um solve completo, do lado do LibreOffice.

  1. le o modelo salvo na planilha;
  2. abre (ou reaproveita) o Python externo com SciPy;
  3. bloqueia a tela e entrega o problema ao programa externo;
  4. atende os pedidos dele (avaliar, gradiente, progresso) ate o "fim";
  5. confere a solucao NA PLANILHA (restricoes e limites) e decide se a
     mantem, se restaura os valores originais ou se deixa a decisao para o
     usuario (a janela pergunta);
  6. monta o relatorio (texto em portugues e um dicionario com os numeros).

Quem acompanha o solve (a janela) implementa a interface Observador: recebe
a etapa, o progresso e "pulsos" frequentes, e diz se o usuario pediu para
parar.
"""

import json
import math
import os
import time
import traceback

from . import VERSAO
from .avaliador import Avaliador, Interrompido
from .canal import ErroCanal, canal_aberto, descartar_canal, obter_canal, pasta_logs
from .modelo import ErroModelo, ler_modelo

STATUS = {
    "otimo": "O solver convergiu para uma solução ótima.",
    "parou": "O solver parou sem confirmar que a solução é ótima.",
    "limite_iteracoes": "O solver atingiu o limite de iterações.",
    "interrompido": "O solve foi interrompido.",
    "inviavel": "O problema não tem solução viável.",
    "ilimitado": "O objetivo pode melhorar sem limite (problema ilimitado).",
    "nao_linear": "O modelo não é linear.",
    "falhou": "O solver falhou.",
    "erro": "Erro durante o solve.",
    "erro_modelo": "Não foi possível ler o modelo salvo.",
    "sem_python": "Não foi possível abrir o Python externo com SciPy.",
}

INTERVALO_PULSO = 0.1   # segundos entre atualizacoes da janela
ESPERA_PARADA = 15.0    # segundos de silencio do externo, depois do Parar, ate encerra-lo


class Observador(object):
    """Quem acompanha o solve. Esta versao nao faz nada (uso sem janela)."""

    def etapa(self, texto):
        pass

    def progresso(self, msg):
        pass

    def pulso(self, n_aval):
        pass

    def deve_parar(self):
        return False


# ---------------------------------------------------------------------------
# Atendimento dos pedidos do programa externo
# ---------------------------------------------------------------------------

def servir(canal, avaliador, progresso=None, timeout=3600.0, pulso=None, deve_parar=None,
           espera_parada=ESPERA_PARADA):
    """Responde aval/grad/progresso ate chegar o 'fim'; devolve a mensagem 'fim'.

    pulso(): chamado enquanto espera (a cada ~0,1 s) e a cada pedido.
    deve_parar(): se True, o proximo pedido e respondido com "parar" (uma vez
    so: depois disso o externo ainda pode avaliar o ponto final normalmente).
    Se o externo ficar mudo por espera_parada segundos depois do pedido de
    parada, ele e encerrado (Interrompido)."""
    parada_enviada = False
    t_parada = None
    t_ultimo = time.perf_counter()
    while True:
        if pulso is None:
            msg = canal.receber(timeout=timeout)
        else:
            msg = canal.tentar_receber(INTERVALO_PULSO)
            agora = time.perf_counter()
            if msg is None:
                pulso()
                if not parada_enviada and deve_parar is not None and deve_parar():
                    if t_parada is None:
                        t_parada = agora
                    elif agora - t_parada > espera_parada:
                        raise Interrompido("O Python externo não atendeu o pedido de parada e foi encerrado.")
                if agora - t_ultimo > timeout:
                    raise ErroCanal("o Python externo não respondeu em %.0f s" % timeout)
                continue
            t_ultimo, t_parada = agora, None
        cmd = msg.get("cmd")
        if cmd == "fim":
            canal.enviar({"ok": True})
            return msg
        if not parada_enviada and deve_parar is not None and deve_parar():
            parada_enviada = True
            resp = {"ok": False, "parar": True, "erro": "interrompido pelo usuário"}
        else:
            try:
                if cmd == "aval":
                    resp = {"ok": True, "y": avaliador.aval(msg["x"])}
                elif cmd == "grad":
                    y, dy = avaliador.grad(msg["x"], msg["h"])
                    resp = {"ok": True, "y": y, "dy": dy}
                elif cmd == "progresso":
                    parar = bool(progresso(msg)) if progresso is not None else False
                    parada_enviada = parada_enviada or parar
                    resp = {"ok": True, "parar": parar}
                else:
                    resp = {"ok": False, "erro": "comando desconhecido: %r" % cmd}
            except Interrompido:
                parada_enviada = True
                resp = {"ok": False, "parar": True, "erro": "interrompido pelo usuário"}
            except Exception as e:
                resp = {"ok": False, "erro": "%s: %s" % (type(e).__name__, e)}
        canal.enviar(resp)
        if pulso is not None:
            pulso()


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
            anotar(math.inf, linha["origem"] + " (célula com erro ou sem número)")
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

class _VetoFechar(object):
    """Impede que a planilha seja fechada no meio do solve."""

    def __init__(self, doc):
        self.doc = doc
        self.ouvinte = None
        try:
            import unohelper
            from com.sun.star.util import XCloseListener, CloseVetoException

            class Ouvinte(unohelper.Base, XCloseListener):
                def queryClosing(self, evento, dono):
                    raise CloseVetoException("O Solver NLP está resolvendo esta planilha.", self)

                def notifyClosing(self, evento):
                    pass

                def disposing(self, evento):
                    pass

            self.ouvinte = Ouvinte()
            doc.addCloseListener(self.ouvinte)
        except Exception:
            self.ouvinte = None

    def remover(self):
        if self.ouvinte is not None:
            try:
                self.doc.removeCloseListener(self.ouvinte)
            except Exception:
                pass
            self.ouvinte = None


class Solve(object):
    """Um solve do modelo salvo em 'doc'.

    opcoes (todas opcionais), repassadas ao programa externo:
      metodo           "auto" (padrao), "lp" ou "slsqp"
      escala_objetivo  "auto" (padrao), "asinh" ou "nenhuma"
      passo            passo relativo da diferenca finita (padrao 1e-6)
      max_iter, ftol, tempo_max, tol_restricoes
    e usada aqui:
      manter           "auto" (padrao): mantem a solucao se ela cumpre as
                       restricoes e nao piora o objetivo; "nunca": sempre
                       restaura; "sempre": escreve o ponto final de qualquer
                       jeito; "perguntar": escreve o ponto final (para o
                       usuario ver) e espera decidir(manter)
    """

    def __init__(self, doc, opcoes=None):
        self.doc = doc
        self.opcoes = dict(opcoes or {})
        self.manter = self.opcoes.pop("manter", "auto")
        self.tol = float(self.opcoes.get("tol_restricoes", 1e-6))
        self.r = {"versao": VERSAO, "status": "erro", "mantida": False,
                  "opcoes": dict(self.opcoes, manter=self.manter)}
        self.m = None
        self.av = None
        self.obs = Observador()
        self._t_pulso = 0.0

    # Chamado com frequencia; devolve True se o usuario pediu para parar.
    def _pulsar(self):
        agora = time.perf_counter()
        if agora - self._t_pulso >= INTERVALO_PULSO:
            self._t_pulso = agora
            self.obs.pulso(self.av.n_aval if self.av is not None else 0)
        return self.obs.deve_parar()

    def executar(self, obs=None):
        if obs is not None:
            self.obs = obs
        obs = self.obs
        r = self.r
        t0 = time.perf_counter()

        obs.etapa("lendo o modelo")
        try:
            m = ler_modelo(self.doc)
        except ErroModelo as e:
            r["mensagem"] = str(e)
            r["status"] = "erro_modelo"
            return r
        self.m = m
        r["modelo"] = m.descrever()
        r["n"], r["m"] = m.n, m.m
        r["nomes_x"] = m.nomes_x

        obs.etapa("preparando o Python externo" if canal_aberto() else "abrindo o Python externo")
        try:
            canal = obter_canal(pulso=self._pulsar)
        except ErroCanal as e:
            r["mensagem"] = str(e)
            r["status"] = "sem_python"
            return r
        r["python"] = dict(canal.info or {})
        r["t_partida"] = time.perf_counter() - t0
        if obs.deve_parar():
            r["status"] = "interrompido"
            r["mensagem"] = "interrompido pelo usuário antes de começar"
            return r

        veto = _VetoFechar(self.doc)
        av = Avaliador(self.doc, m)
        av.pulso = self._pulsar
        self.av = av
        av.iniciar()
        x_final = None
        try:
            y0 = av.aval(m.x0)
            r["objetivo_inicial"] = _objetivo(m, y0)
            v0, onde0, ok0 = conferir(m, m.x0, y0, self.tol)
            r["viavel_inicial"], r["violacao_inicial"] = ok0, v0
            obs.etapa("resolvendo")
            t1 = time.perf_counter()
            canal.enviar({"cmd": "resolver", "modelo": m.para_solver(), "opcoes": self.opcoes})
            fim = servir(canal, av, obs.progresso, pulso=self._pulsar, deve_parar=obs.deve_parar)
            r["t_solver"] = time.perf_counter() - t1
            for k in ("status", "mensagem", "metodo", "iteracoes", "tentativas", "aviso",
                      "erro_linearidade", "pedidos", "t_externo"):
                if k in fim:
                    r[k] = fim[k]
            x = fim.get("x")
            if x is not None:
                obs.etapa("conferindo a solução na planilha")
                y = av.aval(x)
                v, onde, ok = conferir(m, x, y, self.tol)
                f = _objetivo(m, y)
                melhor = (not ok0) or _melhor(m, f, r["objetivo_inicial"])
                r.update({"x": list(x), "objetivo": f, "viavel": ok, "violacao": v,
                          "pior_restricao": onde, "melhorou": melhor,
                          "recomendado": "manter" if (ok and melhor) else "restaurar"})
                if self.manter in ("sempre", "perguntar"):
                    x_final = x
                elif self.manter == "auto" and r["recomendado"] == "manter":
                    x_final = x
        except Interrompido as e:
            # Pedido de parada que o externo nao atendeu: ele foi encerrado.
            descartar_canal()
            r["status"] = "interrompido"
            r["mensagem"] = str(e) or "interrompido pelo usuário"
            x_final = None
        except Exception as e:
            # Erro no meio do protocolo: o processo externo pode estar num estado
            # qualquer, entao e descartado (o proximo solve abre outro).
            descartar_canal()
            r["status"] = "erro"
            r["mensagem"] = "%s: %s" % (type(e).__name__, e)
            r["traceback"] = traceback.format_exc()
            x_final = None
        finally:
            try:
                av.finalizar(x_final)
            finally:
                veto.remover()
            r["avaliacoes"] = av.n_aval
            r["t_planilha"] = av.t_planilha
            r["t_total"] = time.perf_counter() - t0
        r["mantida"] = x_final is not None
        if r["mantida"]:
            # Le de novo, ja com a tela liberada, para o relatorio.
            try:
                r["objetivo"] = m.objetivo.ler()[0] if m.objetivo is not None else None
            except Exception:
                pass
        return r

    def decidir(self, manter):
        """Depois de manter="perguntar": fica com a solucao mostrada ou volta
        aos valores originais."""
        self.r["decisao"] = "manter" if manter else "restaurar"
        if not manter and self.r.get("mantida") and self.av is not None:
            self.av.restaurar_depois()
            self.r["mantida"] = False


def resolver_documento(doc, opcoes=None, progresso=None):
    """Resolve o modelo salvo em 'doc' sem janela. Devolve o dicionario do resultado."""
    s = Solve(doc, opcoes)
    obs = None
    if progresso is not None:
        obs = Observador()
        obs.progresso = progresso
    return s.executar(obs)


# ---------------------------------------------------------------------------
# Relatorio
# ---------------------------------------------------------------------------

def _num(v):
    """Numero para o usuario, com virgula decimal."""
    if v is None:
        return "-"
    if isinstance(v, float):
        return ("%.10g" % v).replace(".", ",")
    return str(v)


def _milhar(n):
    return "{:,}".format(int(n)).replace(",", ".")


def _tempo(s):
    if s < 60:
        return ("%.1f s" % s).replace(".", ",")
    return "%d min %02d s" % (int(s) // 60, int(s) % 60)


def _nao_resolveu(r):
    st = r.get("status")
    return st in ("erro_modelo", "sem_python") or (st in ("erro", "interrompido") and "objetivo" not in r)


def resumo(r):
    """Texto curto para a caixa de mensagem e para a janela."""
    L = []
    st = r.get("status")
    if _nao_resolveu(r):
        L.append(STATUS.get(st, st))
        L.append("")
        L.append(r.get("mensagem", ""))
        L.append("")
        L.append("Os valores da planilha não foram alterados.")
        return "\n".join(L)
    L.append(STATUS.get(st, st))
    if r.get("mensagem") and st not in ("otimo",) and r["mensagem"] != "interrompido pelo usuário":
        L.append("Mensagem: %s" % r["mensagem"])
    if r.get("aviso"):
        L.append("Aviso: %s" % r["aviso"])
    L.append("")
    L.append("Objetivo inicial: %s" % _num(r.get("objetivo_inicial")))
    if "objetivo" in r:
        L.append("Objetivo final:   %s" % _num(r.get("objetivo")))
    if "viavel" in r:
        if r["viavel"]:
            L.append("Restrições: todas cumpridas.")
        else:
            L.append("Restrições: NÃO cumpridas. Pior: %s (violação %s)."
                     % (r.get("pior_restricao"), ("%.3g" % r.get("violacao", float("nan"))).replace(".", ",")))
    L.append("")
    if r.get("decisao") is None and r.get("x") is not None and r.get("mantida") and \
            r.get("opcoes", {}).get("manter") == "perguntar":
        L.append("A planilha está mostrando o ponto encontrado.")
    elif r.get("mantida"):
        L.append("A solução foi escrita na planilha.")
    else:
        L.append("Os valores originais foram restaurados.")
    L.append("")
    L.append("Método: %s" % r.get("metodo", "-"))
    L.append("%s iterações, %s avaliações da planilha, %s (planilha: %s)"
             % (_num(r.get("iteracoes")), _milhar(r.get("avaliacoes") or 0),
                _tempo(r.get("t_total", 0.0)), _tempo(r.get("t_planilha", 0.0))))
    return "\n".join(L)


def relatorio(r, nome_doc=""):
    """Texto completo, para o arquivo de log."""
    L = ["Solver NLP para LibreOffice %s - relatório do solve" % r.get("versao", ""),
         "Data: %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
         "Planilha: %s" % nome_doc, ""]
    L.append(resumo(r))
    if r.get("decisao"):
        L.append("Escolha do usuário: %s" % ("manter a solução" if r["decisao"] == "manter"
                                              else "restaurar os valores originais"))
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
    if r.get("janela"):
        j = r["janela"]
        L.append("Janela: %d atualizações, %.2f s no total, a mais lenta %.0f ms (%s)"
                 % (j.get("chamadas", 0), j.get("t_total", 0.0), 1000 * j.get("t_max", 0.0),
                    j.get("metodo") or "nenhum método"))
    L.append("Opções: %s" % json.dumps(r.get("opcoes", {}), ensure_ascii=False))
    if r.get("modelo"):
        L.append("")
        L.append("Modelo:")
        L.extend("  " + s for s in r["modelo"])
    if r.get("x") is not None:
        L.append("")
        L.append("Ponto final (%s):" % ("escrito na planilha" if r.get("mantida") else "não escrito"))
        nomes = r.get("nomes_x") or []
        diferentes = [(nomes[j] if j < len(nomes) else "x%d" % j, v) for j, v in enumerate(r["x"]) if v != 0.0]
        L.append("  %d de %d variáveis diferentes de zero" % (len(diferentes), len(r["x"])))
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
