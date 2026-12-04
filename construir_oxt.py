# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Empacota extensao/ em dist/solver-nlp.oxt (um .zip).

Uso:  python construir_oxt.py [destino.oxt]
"""
import os
import sys
import zipfile

AQUI = os.path.dirname(os.path.abspath(__file__))
ORIGEM = os.path.join(AQUI, "extensao")
DESTINO = os.path.join(AQUI, "dist", "solver-nlp.oxt")


def construir(destino=DESTINO):
    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for raiz, pastas, arquivos in os.walk(ORIGEM):
            pastas[:] = sorted(p for p in pastas if p != "__pycache__")
            for nome in sorted(arquivos):
                if nome.endswith((".pyc", ".tmp")) or nome == "README.md":
                    continue
                caminho = os.path.join(raiz, nome)
                relativo = os.path.relpath(caminho, ORIGEM).replace(os.sep, "/")
                info = zipfile.ZipInfo(relativo, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with open(caminho, "rb") as fh:
                    z.writestr(info, fh.read())
        licenca = os.path.join(AQUI, "LICENSE")
        if os.path.isfile(licenca):
            info = zipfile.ZipInfo("LICENSE", date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(licenca, "rb") as fh:
                z.writestr(info, fh.read())
    return destino


if __name__ == "__main__":
    print(construir(sys.argv[1] if len(sys.argv) > 1 else DESTINO))
