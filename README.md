# LibreOffice NLP Solver

Um solver geral para o LibreOffice Calc (linear, não linear e evolutivo), no
espírito do Solver do Excel, que lê o mesmo modelo salvo na planilha.

## Arquitetura prevista

```
LibreOffice Calc                              Python externo (com SciPy)
┌──────────────────────────────┐   texto    ┌──────────────────────────┐
│ extensão .oxt (Python do LO) │ ◄────────► │ otimizador               │
│ - lê o modelo (solver_*)     │ stdin/out  │ - linprog / HiGHS        │
│ - escreve x, recalcula, lê   │            │ - SLSQP, trust-constr…   │
│ - calcula gradientes         │            │ - evolutivo              │
│ - janela do solver           │            │                          │
└──────────────────────────────┘            └──────────────────────────┘
```

O Python que vem com o LibreOffice no Windows não tem NumPy nem SciPy. Por
isso o otimizador roda num Python separado e as duas partes conversam por
linhas de texto.

Desde a 0.8.0, a extensão também manda ao Python externo as fórmulas de que
o modelo depende, e ele as traduz para NumPy. Conferida a tradução com a
planilha, o externo resolve sem pedir pontos ao LibreOffice. Na carteira, no
Windows, o GRG caiu de cerca de 60 s para **2,1 s** e o Evolutivo chegou ao
mesmo ótimo em **5,1 s** (46 mil avaliações; pela planilha seriam uns 4
minutos). Se alguma
fórmula não puder ser traduzida, ou se a tradução não bater com a planilha,
o solve avalia pela planilha, como antes.

## Ambiente-alvo

* Windows 11 com LibreOffice 26.8.3.1 (Python 3.13 embutido) e um Python
  externo com SciPy
* Casos de referência: planilha de ração de poedeiras (`.ods`, linear) e
  planilha de carteira de ações (`.xlsx`, não linear, 195 variáveis). As
  planilhas ficam fora do repositório.

## Como experimentar agora

Baixe [`dist/solver-nlp.oxt`](dist/solver-nlp.oxt), instale em
**Ferramentas → Gerenciador de extensões** e, no Calc, use
**Ferramentas → Solver NLP...** (logo abaixo do **Solver...** do
LibreOffice): abre direto uma janela como a do Solver do Excel, já com o
modelo que estiver na planilha, e o botão **Resolver** resolve.

O otimizador precisa de um Python com SciPy. Se não houver nenhum, no
Windows a extensão oferece baixar e instalar um sozinha (cerca de 63 MB,
numa pasta só dela, sem administrador); no Linux e no macOS ela diz o
comando para instalar. Detalhes em [extensao/README.md](extensao/README.md).

## Fases

| Fase | Situação | Conteúdo |
|---|---|---|
| [1](fase1/README.md) | concluída (medida no Windows) | Medição do custo de recálculo e do canal de texto, antes de construir a janela |
| [2](extensao/README.md) | concluída (validada no Windows) | Protocolo de texto e solver sem janela: avaliação, gradiente do lado da extensão, LP por extração de coeficientes (HiGHS, com inteiros), NLP com SciPy (SLSQP com `asinh`) |
| 3, parte 1 | pronta e testada no Windows (0.3.1) | Janela do solve: progresso, botão Parar, escolha entre manter a solução e restaurar os valores originais |
| 3, parte 2 | pronta e testada no Windows (0.4.0) | Janela do modelo (objetivo, variáveis, restrições e método), como a do Solver do Excel, com seleção das células pelo mouse |
| 4 | pronta e testada no Windows (0.5.1) | Método Evolutivo (evolução diferencial, com inteiras e polimento pelo GRG), janela de Opções, pausa com **Continuar** depois do Parar, Continuar a partir do ponto achado, Python aberto com antecedência |
| 4, ajustes | pronta (0.6.4), a testar no Windows | Evolutivo próprio com busca local pelo GRG quando empaca e restrições lineares cumpridas por conserto (resolve a carteira); partida suave do GRG (opção, desmarcada por padrão desde a 0.6.2); polimento do evolutivo sem a partida suave; opção "modelo de liga/desliga" do evolutivo (0.6.3); **Multistart do GRG** (opção, 0.6.4) |
| 5, distribuição | pronta e testada no Windows (0.7.0) | Menu único **Ferramentas → Solver NLP...** (0.6.5); **instalação automática do Python com SciPy** no Windows, para quem não tem; licença MPL-2.0 |
| 6, fórmulas traduzidas | pronta e testada no Windows (0.8.0) | O Python externo traduz as fórmulas do modelo para NumPy e resolve sem recalcular a planilha, depois de conferir a tradução com ela; o mesmo tradutor do Solver NLP do ONLYOFFICE |
| 6, modelos do Excel | pronta (0.8.1), a testar no Windows | Nomes definidos nas restrições, **inteiras no GRG** (LP inteiro se o modelo for linear; senão branch and bound sobre o GRG), **"todos diferentes"**, restrição que não depende das variáveis, recálculo da planilha antes do solve: 40 de 41 exemplos públicos da Frontline resolvem (antes, 15) |

## Estrutura do repositório

```
extensao/        a extensão (.oxt) e o programa externo com SciPy
dist/            a extensão pronta para instalar
construir_oxt.py gera dist/solver-nlp.oxt a partir de extensao/
ferramentas/     rodar_headless.py: resolve planilhas sem abrir a janela (testes)
                 testar_janela.py: testa as janelas numa tela virtual (Linux)
testes/          testes do programa externo e do protocolo, sem LibreOffice
fase1/           medição do recálculo (Fase 1)
LICENSE          a licença (MPL-2.0)
```

## Licença

[Mozilla Public License 2.0](LICENSE) (MPL-2.0), a mesma do LibreOffice.
Quem distribuir uma versão modificada de um destes arquivos precisa
publicar o código das modificações; o resto do programa que os use pode
ter outra licença.
