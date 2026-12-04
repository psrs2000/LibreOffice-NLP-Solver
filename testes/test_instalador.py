# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""
Testes da instalacao automatica do Python (extensao/pythonpath/nlpsolver_lo/
instalador.py), sem internet: um servidor HTTP local serve pacotes falsos
(um "Python embeddable" e uma "roda") e confere-se baixar, assinatura,
cancelar, descompactar, o arquivo ._pth e que nada fica pela metade.

Uso:  python testes/test_instalador.py      (ou: python -m unittest testes.test_instalador)
"""
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(AQUI), "extensao", "pythonpath"))

from nlpsolver_lo import canal, instalador  # noqa: E402


def _zip(arquivos):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for nome, dados in arquivos.items():
            z.writestr(nome, dados)
    return buf.getvalue()


PYTHON_FALSO = _zip({
    "python.exe": b"MZ falso",
    "python314.zip": b"",
    "python314._pth": b"python314.zip\r\n.\r\n\r\n# Uncomment to run site.main() automatically\r\n#import site\r\n",
})
RODA_FALSA = _zip({
    "pacote/__init__.py": b"VERSAO = '1.0'\n",
    "pacote/sub/modulo.py": b"x = 1\n",
    "pacote/tests/test_algo.py": b"assert False\n",
    "pacote/sub/tests/test_outro.py": b"assert False\n",
    "pacote-1.0.dist-info/METADATA": b"Name: pacote\n",
    "pacote-1.0.data/scripts/pacote.exe": b"MZ",
    "pacote-1.0-cp314-cp314-win_amd64.whl": b"",
    "pacote.libs/biblioteca.dll": b"MZ",
})


class _Servidor(http.server.BaseHTTPRequestHandler):
    arquivos = {}
    cortar = set()      # caminhos servidos pela metade (com o tamanho certo no cabecalho)

    def do_GET(self):
        dados = self.arquivos.get(self.path)
        if dados is None:
            self.send_error(404)
            return
        self.send_response(200)
        if self.path in self.cortar:
            dados = dados[:len(dados) // 2]
        self.send_header("Content-Length", str(len(dados)))
        self.end_headers()
        self.wfile.write(dados)

    def log_message(self, *a):
        pass


def _sha(dados):
    return hashlib.sha256(dados).hexdigest()


class TestesInstalador(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Servidor)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        _Servidor.arquivos = {"/python.zip": PYTHON_FALSO, "/pacote.whl": RODA_FALSA}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="nlpsolver_inst_")
        self._env = os.environ.get("NLPSOLVER_TESTE_INSTALADOR")
        os.environ["NLPSOLVER_TESTE_INSTALADOR"] = json.dumps({"base": self.base})
        _Servidor.cortar = set()

    def tearDown(self):
        if self._env is None:
            os.environ.pop("NLPSOLVER_TESTE_INSTALADOR", None)
        else:
            os.environ["NLPSOLVER_TESTE_INSTALADOR"] = self._env
        shutil.rmtree(self.base, ignore_errors=True)

    def lista(self, sha_roda=None):
        return [("Python", self.url + "/python.zip", len(PYTHON_FALSO), _sha(PYTHON_FALSO)),
                ("Pacote", self.url + "/pacote.whl", len(RODA_FALSA), sha_roda or _sha(RODA_FALSA))]

    def test_tabela_de_pacotes(self):
        """Os pacotes fixos: tres por arquitetura, o Python primeiro, assinaturas de 64 hex."""
        for arq, lista in instalador.PACOTES.items():
            self.assertEqual(len(lista), 3)
            self.assertTrue(lista[0][1].endswith("embed-%s.zip" % arq))
            for nome, url, tam, sha in lista:
                self.assertTrue(url.startswith("https://"))
                self.assertGreater(tam, 1000000)
                self.assertEqual(len(sha), 64)
                int(sha, 16)
                if url.endswith(".whl"):
                    self.assertIn("cp314-cp314-win_%s" % arq, url)

    def test_instala(self):
        p = instalador.Progresso()
        exe = instalador.instalar(p, base=self.base, lista=self.lista(), verificar=False)
        pasta = os.path.join(self.base, "python")
        self.assertEqual(exe, os.path.join(pasta, "python.exe"))
        self.assertEqual(instalador.python_proprio(self.base), exe)
        self.assertEqual(instalador.comando_proprio(self.base), [exe])
        self.assertEqual(p.fracao, 1.0)
        site = os.path.join(pasta, "Lib", "site-packages")
        self.assertTrue(os.path.isfile(os.path.join(site, "pacote", "__init__.py")))
        self.assertTrue(os.path.isfile(os.path.join(site, "pacote", "sub", "modulo.py")))
        self.assertTrue(os.path.isfile(os.path.join(site, "pacote.libs", "biblioteca.dll")))
        self.assertTrue(os.path.isfile(os.path.join(site, "pacote-1.0.dist-info", "METADATA")))
        # ficam de fora: pastas tests, .data e o .whl vazio na raiz
        self.assertFalse(os.path.exists(os.path.join(site, "pacote", "tests")))
        self.assertFalse(os.path.exists(os.path.join(site, "pacote", "sub", "tests")))
        self.assertFalse(os.path.exists(os.path.join(site, "pacote-1.0.data")))
        self.assertFalse(os.path.exists(os.path.join(site, "pacote-1.0-cp314-cp314-win_amd64.whl")))
        with open(os.path.join(pasta, "python314._pth"), "rb") as fh:
            pth = fh.read()
        self.assertEqual(pth.split(b"\r\n")[:3], [b"python314.zip", b".", b"Lib\\site-packages"])
        self.assertIn(b"#import site", pth)
        with open(os.path.join(pasta, instalador.MARCA)) as fh:
            marca = json.load(fh)
        self.assertEqual(marca["scipy"], instalador.SCIPY)
        # nada sobra do trabalho
        self.assertEqual(sorted(os.listdir(self.base)), ["python"])
        # de novo: substitui a pasta, sem duplicar a linha do ._pth
        instalador.instalar(base=self.base, lista=self.lista(), verificar=False)
        with open(os.path.join(pasta, "python314._pth"), "rb") as fh:
            self.assertEqual(fh.read().count(b"site-packages"), 1)
        self.assertEqual(sorted(os.listdir(self.base)), ["python"])

    def test_assinatura_errada(self):
        """Assinatura que nao confere: erro, nada instalado e a instalacao antiga intacta."""
        instalador.instalar(base=self.base, lista=self.lista(), verificar=False)
        exe = instalador.python_proprio(self.base)
        with self.assertRaises(instalador.ErroInstalacao) as cm:
            instalador.instalar(base=self.base, lista=self.lista(sha_roda="0" * 64), verificar=False)
        self.assertIn("assinatura", str(cm.exception))
        self.assertEqual(instalador.python_proprio(self.base), exe)
        self.assertEqual(sorted(os.listdir(self.base)), ["python"])

    def test_sem_instalacao_nada_conta(self):
        with self.assertRaises(instalador.ErroInstalacao):
            instalador.instalar(base=self.base, lista=self.lista(sha_roda="0" * 64), verificar=False)
        self.assertIsNone(instalador.python_proprio(self.base))
        self.assertEqual(os.listdir(self.base), [])

    def test_veio_cortado(self):
        """Arquivo cortado: tenta de novo e, se continuar cortado, desiste sem instalar."""
        _Servidor.cortar = {"/pacote.whl"}
        lista = self.lista()
        with self.assertRaises(instalador.ErroInstalacao):
            instalador.baixar(lista[1][1], os.path.join(self.base, "x.whl"), lista[1][2], lista[1][3],
                              tentativas=2)

    def test_fora_do_ar(self):
        with self.assertRaises(instalador.ErroInstalacao) as cm:
            instalador.baixar(self.url + "/nao_existe.zip", os.path.join(self.base, "x"), 10, "0" * 64,
                              tentativas=1)
        self.assertIn("não consegui baixar", str(cm.exception))

    def test_cancelar(self):
        p = instalador.Progresso()
        chamadas = []

        def cancelado():
            chamadas.append(1)
            return len(chamadas) > 1  # cancela no meio da descompactacao
        p.cancelar = False
        lista = self.lista()
        instalador.baixar(lista[0][1], os.path.join(self.base, "a.zip"), lista[0][2], lista[0][3])
        os.makedirs(os.path.join(self.base, "dest"))
        with self.assertRaises(instalador.Cancelado):
            instalador.extrair(os.path.join(self.base, "a.zip"), os.path.join(self.base, "dest"), False,
                               cancelado=cancelado)
        # cancelar a instalacao inteira: nada fica
        p = instalador.Progresso()
        p.cancelar = True
        with self.assertRaises(instalador.Cancelado):
            instalador.instalar(p, base=self.base, lista=self.lista(), verificar=False)
        self.assertNotIn("python", os.listdir(self.base))
        self.assertNotIn("python.novo", os.listdir(self.base))
        self.assertNotIn("baixando", os.listdir(self.base))

    def test_thread(self):
        p = instalador.Progresso()
        t = instalador.instalar_em_thread(p, base=self.base, lista=self.lista(), verificar=False)
        t.join(60)
        self.assertTrue(p.fim)
        self.assertIsNone(p.erro)
        self.assertTrue(p.resultado.endswith("python.exe"))
        p = instalador.Progresso()
        t = instalador.instalar_em_thread(p, base=self.base, lista=self.lista(sha_roda="1" * 64),
                                          verificar=False)
        t.join(60)
        self.assertTrue(p.fim)
        self.assertIn("assinatura", p.erro)

    def test_nome_suspeito(self):
        ruim = os.path.join(self.base, "ruim.whl")
        with open(ruim, "wb") as fh:
            fh.write(_zip({"../fora.py": b"x"}))
        with self.assertRaises(instalador.ErroInstalacao):
            instalador.extrair(ruim, os.path.join(self.base, "dest"), True)
        self.assertFalse(os.path.exists(os.path.join(self.base, "fora.py")))

    def test_candidatos(self):
        """O Python instalado vem primeiro; NLPSOLVER_PYTHON=proprio usa so ele."""
        antes = os.environ.get("NLPSOLVER_PYTHON")
        try:
            os.environ.pop("NLPSOLVER_PYTHON", None)
            self.assertNotIn([os.path.join(self.base, "python", "python.exe")], canal.candidatos_python())
            os.environ["NLPSOLVER_PYTHON"] = "proprio"
            self.assertEqual(canal.candidatos_python(), [])
            exe = instalador.instalar(base=self.base, lista=self.lista(), verificar=False)
            self.assertEqual(canal.candidatos_python(), [[exe]])
            os.environ.pop("NLPSOLVER_PYTHON", None)
            self.assertEqual(canal.candidatos_python()[0], [exe])
            os.environ["NLPSOLVER_PYTHON"] = "/outro/python"
            self.assertEqual(canal.candidatos_python()[:2], [["/outro/python"], [exe]])
        finally:
            if antes is None:
                os.environ.pop("NLPSOLVER_PYTHON", None)
            else:
                os.environ["NLPSOLVER_PYTHON"] = antes

    def test_instrucoes(self):
        texto = instalador.instrucoes_manuais()
        self.assertIn("NLPSOLVER_PYTHON", texto)
        self.assertIn("scipy", texto.lower())


if __name__ == "__main__":
    unittest.main()
