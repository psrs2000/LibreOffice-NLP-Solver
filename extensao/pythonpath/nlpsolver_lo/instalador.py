# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Instalacao automatica do Python com SciPy, para quem nao tem (Windows).

Baixa tres arquivos, com versao e assinatura (SHA-256) fixas aqui:
  * o Python "embeddable" oficial do python.org (um .zip pronto para uso,
    sem instalador, que nao mexe no registro nem no PATH);
  * as rodas (.whl) do NumPy e do SciPy, do PyPI.
Confere cada um pela assinatura, descompacta tudo em
%LOCALAPPDATA%\\NLPSolver\\python (sem precisar de administrador), testa o
import do SciPy e so entao poe a pasta no lugar. Para desinstalar, basta
apagar a pasta.

Roda no Python do LibreOffice e so usa a biblioteca padrao. A janela
(progresso, cancelar) fica em janela_instalador.py; aqui nao ha nada de UNO,
para os testes rodarem fora do LibreOffice.

Linux e macOS nao tem instalacao automatica: la o Python costuma existir e o
SciPy vem do gerenciador de pacotes; instrucoes_manuais() diz o comando.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile

PYTHON = "3.14.10"
NUMPY = "2.5.5"
SCIPY = "1.18.1"

# (nome, url, tamanho em bytes, sha256). As assinaturas do Python conferem com
# as do .spdx.json publicado pelo python.org; as das rodas, com as do PyPI.
_PY = "https://www.python.org/ftp/python/%s/" % PYTHON
_PYPI = "https://files.pythonhosted.org/packages/"
PACOTES = {
    "amd64": (
        ("Python " + PYTHON, _PY + "python-%s-embed-amd64.zip" % PYTHON, 12619664,
         "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"),
        ("NumPy " + NUMPY, _PYPI + "74/e2/494516771374b43060c1b778b371cba53d576abd3aee1275eecd73896e3b/"
         "numpy-2.5.5-cp314-cp314-win_amd64.whl", 12710543,
         "20145b11776d2f7570cd61351b156a51d3a341822282095baa819d87272bc710"),
        ("SciPy " + SCIPY, _PYPI + "52/94/d73da0d28f16c45bb9b0a5691b91610b0275c5ef0eb5e43c87cf2dc1bf31/"
         "scipy-1.18.1-cp314-cp314-win_amd64.whl", 37362755,
         "78a0d7c918e74a232394117160e7e3db503377572a45bcef8826e4ab8a35feba"),
    ),
    "arm64": (
        ("Python " + PYTHON, _PY + "python-%s-embed-arm64.zip" % PYTHON, 11934283,
         "bbe116bb1248820359cbf25127ac5c7794ea161869d83686cfbc9a45203ff836"),
        ("NumPy " + NUMPY, _PYPI + "1b/e7/abe56b23f4dddf8277429d0efa442abac4c1940ec776c1b707c1e58435e8/"
         "numpy-2.5.5-cp314-cp314-win_arm64.whl", 10812026,
         "2abd39cfbb3d2af11e9bc8cc92b08cd089b0975fe9b1a30c8b7c740c67d397ce"),
        ("SciPy " + SCIPY, _PYPI + "89/25/e996e4dc74e10e227b1e14db5eaf6608bb6dd33884a64851c38f18dd4249/"
         "scipy-1.18.1-cp314-cp314-win_arm64.whl", 25036090,
         "cbf38d043c1aa4ab306e1ada6ab6eddacc3322a20b7af1b30bc93254b366fe09"),
    ),
}

MARCA = "nlpsolver_python.json"   # gravado por ultimo: sem ele a pasta nao conta
SITE = os.path.join("Lib", "site-packages")
TESTE_IMPORT = "import numpy, scipy, scipy.optimize; print(numpy.__version__, scipy.__version__)"
BLOCO = 256 * 1024

# Partes do progresso (somam 1): baixar, descompactar, testar.
PESO_BAIXAR, PESO_EXTRAIR = 0.85, 0.12


class ErroInstalacao(Exception):
    pass


class Cancelado(Exception):
    pass


# -- onde e o que --------------------------------------------------------------------
def _teste():
    """Ajustes para testes automaticos (variavel NLPSOLVER_TESTE_INSTALADOR,
    um JSON): "base" (pasta no lugar de %LOCALAPPDATA%\\NLPSolver), "arq",
    "pacotes" (lista de [nome, url, tamanho, sha256]), "prefixo" (comando
    antes do python.exe), "executavel" (caminho do python dentro da pasta),
    "disponivel", "resposta" ("sim"/"nao", para a janela)."""
    try:
        return json.loads(os.environ.get("NLPSOLVER_TESTE_INSTALADOR") or "{}")
    except ValueError:
        return {}


def pasta_base():
    t = _teste()
    if t.get("base"):
        return t["base"]
    if os.name != "nt":
        return None
    raiz = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(raiz, "NLPSolver")


def pasta_python(base=None):
    base = base or pasta_base()
    return os.path.join(base, "python") if base else None


def _executavel(pasta):
    return os.path.join(pasta, _teste().get("executavel") or "python.exe")


def python_proprio(base=None):
    """O python.exe instalado por aqui, ou None (so conta se a instalacao
    terminou: a marca e gravada por ultimo)."""
    pasta = pasta_python(base)
    if not pasta:
        return None
    exe = _executavel(pasta)
    if os.path.isfile(exe) and os.path.isfile(os.path.join(pasta, MARCA)):
        return exe
    return None


def comando_proprio(base=None):
    exe = python_proprio(base)
    if not exe:
        return None
    return list(_teste().get("prefixo") or []) + [exe]


def arquitetura():
    """'amd64', 'arm64' ou None (Windows de 32 bits ou outro sistema). Vale a
    do Windows, nao a do LibreOffice: um LibreOffice de 32 bits num Windows de
    64 bits recebe o Python de 64 bits (e outro processo)."""
    t = _teste()
    if t.get("arq"):
        return t["arq"]
    if os.name != "nt":
        return None
    a = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or "").upper()
    return {"AMD64": "amd64", "X64": "amd64", "ARM64": "arm64"}.get(a)


def pacotes(arq=None):
    t = _teste()
    if t.get("pacotes"):
        return [tuple(p) for p in t["pacotes"]]
    arq = arq or arquitetura()
    return list(PACOTES.get(arq, ()))


def disponivel():
    """Da para instalar sozinho neste computador?"""
    t = _teste()
    if "disponivel" in t:
        return bool(t["disponivel"])
    return os.name == "nt" and arquitetura() in PACOTES


def tamanho_total(lista=None):
    return sum(p[2] for p in (lista if lista is not None else pacotes()))


def mb(n):
    return ("%.0f MB" % (n / 1e6)) if n >= 10e6 else ("%.1f MB" % (n / 1e6)).replace(".", ",")


# -- instrucoes para instalar a mao ------------------------------------------------
def _linux_id():
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            campos = dict(l.rstrip("\n").split("=", 1) for l in fh if "=" in l)
    except Exception:
        return ""
    return " ".join(campos.get(k, "").strip('"').lower() for k in ("ID", "ID_LIKE"))


def instrucoes_manuais():
    """Como instalar o Python com SciPy a mao, neste sistema."""
    if os.name == "nt":
        return ("Para usar o seu próprio Python: instale o Python do python.org e rode, no "
                "Prompt de Comando, 'py -m pip install scipy'. Ou defina a variável de ambiente "
                "NLPSOLVER_PYTHON com o caminho de um python.exe que tenha o SciPy.")
    if sys.platform == "darwin":
        return ("Instale o Python do python.org e rode, no Terminal, 'python3 -m pip install scipy' "
                "(ou, com o Homebrew, 'brew install python scipy'). Ou defina a variável de ambiente "
                "NLPSOLVER_PYTHON com o caminho de um python3 que tenha o SciPy.")
    ids = _linux_id()
    if any(k in ids for k in ("debian", "ubuntu")):
        cmd = "sudo apt install python3-scipy"
    elif any(k in ids for k in ("fedora", "rhel", "centos")):
        cmd = "sudo dnf install python3-scipy"
    elif any(k in ids for k in ("suse",)):
        cmd = "sudo zypper install python3-scipy"
    elif any(k in ids for k in ("arch", "manjaro")):
        cmd = "sudo pacman -S python-scipy"
    else:
        cmd = "python3 -m pip install --user scipy"
    return ("Instale o SciPy pelo terminal: '%s'. Ou defina a variável de ambiente "
            "NLPSOLVER_PYTHON com o caminho de um python3 que tenha o SciPy." % cmd)


# -- baixar ------------------------------------------------------------------------
def _abrir_url(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "nlpsolver-instalador"})
    return urllib.request.urlopen(req, timeout=60)


def _baixar_urllib(url, destino, h, avancou, cancelado):
    with _abrir_url(url) as resp, open(destino, "wb") as fh:
        while True:
            if cancelado():
                raise Cancelado()
            bloco = resp.read(BLOCO)
            if not bloco:
                break
            fh.write(bloco)
            h.update(bloco)
            avancou(len(bloco))


def _baixar_curl(url, destino, h, avancou, cancelado):
    """Reserva no Windows (curl.exe vem com o Windows 10 e 11): se o Python do
    LibreOffice nao conseguir abrir a conexao segura sozinho."""
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise ErroInstalacao("sem curl")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen([curl, "-sSL", "--fail", "--retry", "2", "-o", destino, url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=flags)
    visto = 0
    while proc.poll() is None:
        if cancelado():
            proc.kill()
            proc.wait()
            raise Cancelado()
        time.sleep(0.2)
        try:
            agora = os.path.getsize(destino)
        except OSError:
            agora = 0
        if agora > visto:
            avancou(agora - visto)
            visto = agora
    if proc.returncode != 0:
        raise ErroInstalacao("curl: %s" % proc.stderr.read().decode("utf-8", "replace").strip()[:300])
    with open(destino, "rb") as fh:
        for bloco in iter(lambda: fh.read(BLOCO), b""):
            h.update(bloco)
    try:
        agora = os.path.getsize(destino)
    except OSError:
        agora = visto
    if agora > visto:
        avancou(agora - visto)


def baixar(url, destino, tamanho, sha256, avancou=None, cancelado=None, tentativas=3):
    """Baixa url em destino e confere tamanho e SHA-256. avancou(n) recebe os
    bytes a cada bloco (negativo quando uma tentativa recomeca do zero)."""
    avancou = avancou or (lambda n: None)
    cancelado = cancelado or (lambda: False)
    erros = []
    for k in range(tentativas):
        for jeito in (_baixar_urllib, _baixar_curl):
            if jeito is _baixar_curl and os.name != "nt":
                continue
            h = hashlib.sha256()
            contado = [0]

            def conta(n):
                contado[0] += n
                avancou(n)
            try:
                jeito(url, destino, h, conta, cancelado)
            except Cancelado:
                raise
            except Exception as e:
                avancou(-contado[0])
                erros.append("%s" % (e,))
                continue
            tam = os.path.getsize(destino)
            if tam != tamanho:  # veio cortado (ou a mais): tenta de novo
                avancou(-contado[0])
                erros.append("%s veio com %d bytes em vez de %d" % (url, tam, tamanho))
                continue
            if h.hexdigest() != sha256:
                avancou(-contado[0])
                _apagar(destino)
                raise ErroInstalacao("o arquivo baixado de %s não confere com a assinatura esperada "
                                     "(SHA-256 %s); por segurança, nada foi instalado."
                                     % (url, h.hexdigest()))
            return destino
        if cancelado():
            raise Cancelado()
        time.sleep(min(5, 1 + 2 * k))
    raise ErroInstalacao("não consegui baixar %s: %s" % (url, "; ".join(erros[-2:])))


# -- descompactar --------------------------------------------------------------------
def _membros(z, roda):
    """Membros a extrair. Das rodas ficam de fora as pastas tests/ (~25 MB que
    o solver nunca usa) e as pastas .data (scripts e cabecalhos)."""
    for info in z.infolist():
        nome = info.filename.replace("\\", "/")
        if nome.startswith("/") or ".." in nome.split("/"):
            raise ErroInstalacao("nome suspeito dentro do pacote: %r" % nome)
        if roda:
            partes = nome.split("/")
            if "tests" in partes[:-1] or partes[0].endswith(".data"):
                continue
            if len(partes) == 1 and nome.endswith(".whl"):
                continue
        yield info


def contar_membros(caminho, roda):
    with zipfile.ZipFile(caminho) as z:
        return sum(1 for _ in _membros(z, roda))


def extrair(caminho, destino, roda, avancou=None, cancelado=None):
    avancou = avancou or (lambda n: None)
    cancelado = cancelado or (lambda: False)
    with zipfile.ZipFile(caminho) as z:
        for info in _membros(z, roda):
            if cancelado():
                raise Cancelado()
            z.extract(info, destino)
            avancou(1)


def ajustar_pth(pasta):
    """O Python embeddable so procura modulos onde o arquivo pythonXY._pth
    manda; poe Lib\\site-packages nele."""
    achados = [n for n in os.listdir(pasta) if n.lower().endswith("._pth")]
    if not achados:
        raise ErroInstalacao("o pacote do Python não tem o arquivo ._pth")
    for nome in achados:
        caminho = os.path.join(pasta, nome)
        with open(caminho, "r", encoding="utf-8") as fh:
            linhas = [l.rstrip("\r\n") for l in fh]
        if not any(l.strip().replace("/", "\\").lower() == "lib\\site-packages" for l in linhas):
            linhas.insert(min(2, len(linhas)), "Lib\\site-packages")
        with open(caminho, "w", encoding="utf-8", newline="\r\n") as fh:
            fh.write("\n".join(linhas) + "\n")


def testar(exe, prefixo=(), timeout=600):
    """Roda o Python novo e importa o SciPy. Devolve as versoes ('2.5.5 1.18.1')."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    env = dict(os.environ)
    for k in list(env):
        if k.upper().startswith("PYTHON"):
            del env[k]
    try:
        r = subprocess.run(list(prefixo) + [exe, "-E", "-c", TESTE_IMPORT], capture_output=True,
                           timeout=timeout, creationflags=flags, env=env,
                           cwd=os.path.dirname(exe) or None)
    except subprocess.TimeoutExpired:
        raise ErroInstalacao("o Python instalado não respondeu em %d s" % timeout)
    except OSError as e:
        raise ErroInstalacao("não consegui rodar o Python instalado: %s" % e)
    if r.returncode != 0:
        raise ErroInstalacao("o Python instalado não conseguiu importar o SciPy:\n%s"
                             % r.stderr.decode("utf-8", "replace")[-1200:])
    return r.stdout.decode("utf-8", "replace").strip()


def _apagar(caminho):
    try:
        if os.path.isdir(caminho):
            shutil.rmtree(caminho, ignore_errors=True)
        elif os.path.exists(caminho):
            os.remove(caminho)
    except OSError:
        pass


# -- tudo junto ---------------------------------------------------------------------
class Progresso(object):
    """Estado compartilhado entre a instalacao (numa thread) e a janela."""

    def __init__(self):
        self.lock = threading.Lock()
        self.etapa = "começando"
        self.fracao = 0.0
        self.cancelar = False
        self.fim = False
        self.erro = None
        self.cancelado = False
        self.resultado = None

    def atualizar(self, etapa=None, fracao=None):
        with self.lock:
            if etapa is not None:
                self.etapa = etapa
            if fracao is not None:
                self.fracao = max(0.0, min(1.0, fracao))

    def ler(self):
        with self.lock:
            return self.etapa, self.fracao


def instalar(progresso=None, base=None, lista=None, prefixo=None, verificar=True):
    """Instala o Python com SciPy em base\\python. Devolve o caminho do
    python.exe. Em caso de erro ou cancelamento nao deixa nada pela metade
    (a pasta antiga, se havia, continua como estava)."""
    p = progresso or Progresso()
    base = base or pasta_base()
    if not base:
        raise ErroInstalacao("a instalação automática só existe no Windows")
    lista = list(lista if lista is not None else pacotes())
    if not lista:
        raise ErroInstalacao("não há Python pronto para este Windows (só 64 bits: x64 ou ARM64)")
    if prefixo is None:
        prefixo = list(_teste().get("prefixo") or [])
    cancelado = lambda: p.cancelar  # noqa: E731
    final = pasta_python(base)
    novo = final + ".novo"
    baixando = os.path.join(base, "baixando")
    os.makedirs(base, exist_ok=True)
    _apagar(novo)
    _apagar(baixando)
    os.makedirs(baixando)
    try:
        # 1. baixar
        total = float(tamanho_total(lista)) or 1.0
        feito = [0]
        arquivos = []
        for nome, url, tamanho, sha in lista:
            def avancou(n, nome=nome, tamanho=tamanho, ini=feito[0]):
                feito[0] += n
                p.atualizar("Baixando %s (%s de %s)" % (nome, mb(max(0, feito[0] - ini)), mb(tamanho)),
                            PESO_BAIXAR * feito[0] / total)
            avancou(0)
            destino = os.path.join(baixando, url.rsplit("/", 1)[-1])
            baixar(url, destino, tamanho, sha, avancou, cancelado)
            arquivos.append((nome, destino))
        # 2. descompactar: o Python na pasta, as rodas em Lib\site-packages
        site = os.path.join(novo, SITE)
        os.makedirs(site)
        n_total = float(sum(contar_membros(a, k > 0) for k, (_, a) in enumerate(arquivos))) or 1.0
        n = [0]
        for k, (nome, arquivo) in enumerate(arquivos):
            def contou(d, nome=nome):
                n[0] += d
                if n[0] % 25 == 0 or n[0] >= n_total:
                    p.atualizar("Descompactando %s" % nome, PESO_BAIXAR + PESO_EXTRAIR * n[0] / n_total)
            contou(0)
            extrair(arquivo, novo if k == 0 else site, k > 0, contou, cancelado)
        ajustar_pth(novo)
        if cancelado():
            raise Cancelado()
        # 3. testar
        exe = _executavel(novo)
        versoes = ""
        if verificar:
            p.atualizar("Testando o Python instalado (o primeiro import do SciPy demora um pouco)",
                        PESO_BAIXAR + PESO_EXTRAIR)
            versoes = testar(exe, prefixo)
        with open(os.path.join(novo, MARCA), "w", encoding="utf-8") as fh:
            json.dump({"python": PYTHON, "numpy": NUMPY, "scipy": SCIPY, "arquitetura": arquitetura(),
                       "pacotes": [[nome, url, tam, sha] for nome, url, tam, sha in lista],
                       "teste": versoes, "instalado_em": time.strftime("%Y-%m-%d %H:%M:%S")},
                      fh, indent=1)
        # 4. por no lugar (a pasta velha, se havia, sai antes)
        if os.path.exists(final):
            velha = final + ".velho"
            _apagar(velha)
            os.rename(final, velha)
            _apagar(velha)
        os.rename(novo, final)
        p.atualizar("Pronto", 1.0)
        return _executavel(final)
    except BaseException:
        _apagar(novo)
        raise
    finally:
        _apagar(baixando)


def instalar_em_thread(progresso, **kw):
    """Roda instalar() numa thread; o resultado vai para progresso."""
    def corpo():
        try:
            progresso.resultado = instalar(progresso, **kw)
        except Cancelado:
            progresso.cancelado = True
        except ErroInstalacao as e:
            progresso.erro = str(e)
        except Exception as e:
            progresso.erro = "%s: %s" % (type(e).__name__, e)
        finally:
            progresso.fim = True
    t = threading.Thread(target=corpo, daemon=True)
    t.start()
    return t
