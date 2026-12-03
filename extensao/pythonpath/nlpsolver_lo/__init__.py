# -*- coding: utf-8 -*-
"""Solver NLP para LibreOffice - parte que roda dentro do LibreOffice.

So biblioteca padrao (o Python que vem com o LibreOffice nao tem NumPy/SciPy):
  modelo     le o modelo do Solver salvo na planilha (nomes solver_*)
  avaliador  a planilha como funcao y = F(x), com gradiente por diferenca finita
  canal      conversa por texto (JSON por linha) com o Python externo
  sessao     junta tudo: um solve completo e o relatorio
"""

VERSAO = "0.3.0"
