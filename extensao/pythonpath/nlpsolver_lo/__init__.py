# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.
"""Solver NLP para LibreOffice - parte que roda dentro do LibreOffice.

So biblioteca padrao (o Python que vem com o LibreOffice nao tem NumPy/SciPy):
  modelo     le e grava o modelo do Solver na planilha (nomes solver_*)
  avaliador  a planilha como funcao y = F(x), com gradiente por diferenca finita
  canal      conversa por texto (JSON por linha) com o Python externo
  sessao     junta tudo: um solve completo e o relatorio
  janela     a janela do solve (progresso, Parar, manter/restaurar)
  editor     a janela do modelo (objetivo, variaveis, restricoes, metodo)
"""

VERSAO = "0.7.0"
