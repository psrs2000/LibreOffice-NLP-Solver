# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Canal de texto com o Python externo (o que tem SciPy).

Cada mensagem e um objeto JSON numa linha (UTF-8), nos dois sentidos, por
stdin/stdout do processo externo. O stderr do processo vai para um arquivo
de log. A Fase 1 mediu ~0,08 ms por ciclo no Windows: desprezivel.

O processo fica vivo entre um solve e outro (abrir o Python + import scipy
leva 0,6-0,7 s no Windows), e o comando que funcionou fica guardado.
"""

import glob
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import instalador

PASTA_EXTERNO = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                             "externo")
PROGRAMA = os.path.join(PASTA_EXTERNO, "nlpsolver_scipy.py")


class ErroCanal(Exception):
    pass


def pasta_logs():
    p = os.path.join(tempfile.gettempdir(), "nlpsolver")
    os.makedirs(p, exist_ok=True)
    return p


def _ambiente_limpo():
    """Ambiente sem as variaveis do Python do LibreOffice (PYTHONHOME etc.)."""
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
    """Comandos candidatos para o Python externo, em ordem de preferencia."""
    cands = []

    def add(cmd):
        if cmd and cmd not in cands:
            cands.append(cmd)

    # O Python que a propria extensao instalou (instalador.py) vem primeiro:
    # foi posto la justamente para isto. NLPSOLVER_PYTHON=proprio usa so ele
    # (para testar a instalacao automatica num computador que ja tem Python).
    proprio = instalador.comando_proprio()
    var = os.environ.get("NLPSOLVER_PYTHON")
    if var and var.strip().lower() == "proprio":
        return [proprio] if proprio else []
    if var:
        add([var])
    if proprio:
        add(proprio)
    if os.name == "nt":
        py = shutil.which("py")
        if py:
            add([py, "-3"])
        for nome in ("python", "python3"):
            p = shutil.which(nome)
            if p and "windowsapps" not in p.lower():
                add([p])
        locais = []
        for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"),
                     os.environ.get("ProgramFiles(x86)")):
            if base:
                for padrao in (("Programs", "Python", "Python3*"), ("Python3*",), ("Python", "Python3*")):
                    locais += sorted(glob.glob(os.path.join(base, *padrao + ("python.exe",))), reverse=True)
        for base in (os.environ.get("USERPROFILE", ""), os.environ.get("ProgramData", ""),
                     os.environ.get("LOCALAPPDATA", "")):
            for nome in ("anaconda3", "miniconda3", "Anaconda3", "Miniconda3", "miniforge3", "mambaforge"):
                if base:
                    locais.append(os.path.join(base, nome, "python.exe"))
        for p in locais:
            if os.path.isfile(p):
                add([p])
    else:
        for nome in ("python3", "python"):
            p = shutil.which(nome)
            if p:
                add([p])
        for p in ("/usr/bin/python3", "/usr/local/bin/python3", "/opt/homebrew/bin/python3"):
            if os.path.isfile(p):
                add([p])
    return cands


class Canal(object):
    """Processo externo falando JSON por linhas."""

    def __init__(self, comando, programa=PROGRAMA):
        self.comando = list(comando)
        self.log_path = os.path.join(pasta_logs(), "externo_stderr.log")
        self._log = open(self.log_path, "ab")
        self._log.write(("\n==== %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(self.comando))).encode("utf-8"))
        self._log.flush()
        self.proc = subprocess.Popen(
            self.comando + ["-E", "-u", programa],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
            env=_ambiente_limpo(), creationflags=_flags_processo(), bufsize=-1)
        self.fila = queue.Queue()
        threading.Thread(target=self._ler, daemon=True).start()
        self.info = None

    def _ler(self):
        try:
            for linha in iter(self.proc.stdout.readline, b""):
                self.fila.put(linha)
        except Exception:
            pass
        finally:
            self.fila.put(None)

    def vivo(self):
        return self.proc.poll() is None

    def enviar(self, obj):
        dados = json.dumps(obj, separators=(",", ":")).encode("utf-8") + b"\n"
        try:
            self.proc.stdin.write(dados)
            self.proc.stdin.flush()
        except Exception as e:
            raise ErroCanal("não consegui falar com o Python externo (%s). %s" % (e, self.fim_do_log()))

    def receber(self, timeout=None):
        try:
            linha = self.fila.get(timeout=timeout)
        except queue.Empty:
            raise ErroCanal("o Python externo não respondeu em %.0f s" % timeout)
        return self._decodificar(linha)

    def tentar_receber(self, timeout):
        """Como receber, mas devolve None se nada chegar em 'timeout' segundos."""
        try:
            linha = self.fila.get(timeout=timeout)
        except queue.Empty:
            return None
        return self._decodificar(linha)

    def _decodificar(self, linha):
        if linha is None:
            raise ErroCanal("o Python externo terminou inesperadamente. %s" % self.fim_do_log())
        try:
            return json.loads(linha.decode("utf-8"))
        except ValueError:
            raise ErroCanal("resposta inválida do Python externo: %r" % linha[:200])

    def fim_do_log(self, quanto=1500):
        try:
            self._log.flush()
            with open(self.log_path, "rb") as fh:
                fh.seek(0, 2)
                tam = fh.tell()
                fh.seek(max(0, tam - quanto))
                return fh.read().decode("utf-8", "replace")
        except Exception:
            return ""

    def fechar(self):
        try:
            if self.vivo():
                self.enviar({"cmd": "sair"})
                self.proc.wait(timeout=5)
        except Exception:
            self.matar()
        self._fechar_arquivos()

    def matar(self):
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:
            pass
        self._fechar_arquivos()

    def _fechar_arquivos(self):
        for f in (self.proc.stdin, self.proc.stdout, self._log):
            try:
                f.close()
            except Exception:
                pass


# Processo e comando guardados entre solves (o modulo fica carregado no LibreOffice).
_canal_vivo = None
_comando_ok = None
_canal_preparando = None  # (comando, Canal) aberto antes, ainda sem esperar o "ola"


def canal_aberto():
    """Ha um processo externo vivo, pronto para reaproveitar?"""
    return _canal_vivo is not None and _canal_vivo.vivo()


def canal_preparando():
    """Ha um Python externo abrindo (preparar_canal), ainda sem uso?"""
    return _canal_preparando is not None


def _candidatos_em_ordem():
    candidatos = candidatos_python()
    if _comando_ok in candidatos:
        candidatos.remove(_comando_ok)
        candidatos.insert(0, _comando_ok)
    return candidatos


def preparar_canal():
    """Abre o Python externo sem esperar por ele (o import do SciPy leva
    ~0,7 s). Chamado quando a janela do modelo abre e no comeco do solve:
    quando o solve precisar do canal, ele ja deve estar pronto."""
    global _canal_preparando
    if canal_aberto() or _canal_preparando is not None:
        return
    try:
        candidatos = _candidatos_em_ordem()
        if candidatos:
            _canal_preparando = (candidatos[0], Canal(candidatos[0]))
    except Exception:
        _canal_preparando = None


def _esperar_ola(canal, timeout, pulso):
    if pulso is None:
        return canal.receber(timeout=timeout)
    fim = time.perf_counter() + timeout
    while True:
        msg = canal.tentar_receber(0.1)
        if msg is not None:
            return msg
        pulso()
        if time.perf_counter() > fim:
            raise ErroCanal("o Python externo não respondeu em %.0f s" % timeout)


def obter_canal(timeout_partida=120.0, pulso=None):
    """Devolve um canal pronto (reaproveita o processo vivo, se houver).

    pulso, se dado, e chamado enquanto espera o Python abrir (para a janela
    continuar respondendo)."""
    global _canal_vivo, _comando_ok, _canal_preparando
    if _canal_vivo is not None and _canal_vivo.vivo():
        return _canal_vivo
    _canal_vivo = None
    tentativas = []
    candidatos = _candidatos_em_ordem()
    preparado = None
    if _canal_preparando is not None:
        preparado, _canal_preparando = _canal_preparando, None
        if preparado[0] in candidatos:
            candidatos.remove(preparado[0])
        candidatos.insert(0, preparado[0])
    for cmd in candidatos:
        canal = None
        try:
            if preparado is not None and preparado[0] == cmd:
                canal = preparado[1]
                preparado = None
            else:
                canal = Canal(cmd)
            ola = _esperar_ola(canal, timeout_partida, pulso)
        except Exception as e:
            tentativas.append("%s: %s" % (" ".join(cmd), e))
            if canal is not None:
                canal.fechar()
            continue
        if ola.get("cmd") == "ola" and ola.get("ok"):
            canal.info = ola
            _canal_vivo, _comando_ok = canal, cmd
            return canal
        tentativas.append("%s: %s" % (" ".join(cmd), ola.get("erro", "sem SciPy")))
        canal.fechar()
    raise ErroCanal("Nenhum Python com SciPy foi encontrado.\n\nTentativas:\n  %s\n\n%s"
                    % ("\n  ".join(tentativas) or "(nenhum Python encontrado)",
                       instalador.instrucoes_manuais()))


def descartar_canal():
    """Fecha o processo guardado (por exemplo, depois de um erro no meio do protocolo)."""
    global _canal_vivo
    if _canal_vivo is not None:
        _canal_vivo.matar()
    _canal_vivo = None
