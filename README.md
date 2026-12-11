# Solver NLP para o LibreOffice Calc

**O Solver do Excel que faltava no LibreOffice: linear, não linear (GRG) e
evolutivo, rápido e compatível com os modelos feitos no Excel.**

[![Versão](https://img.shields.io/github/v/release/psrs2000/LibreOffice-NLP-Solver?label=vers%C3%A3o)](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/psrs2000/LibreOffice-NLP-Solver/total?label=downloads)](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases)
[![LibreOffice 7.0+](https://img.shields.io/badge/LibreOffice-7.0%2B-18A303?logo=libreoffice&logoColor=white)](https://www.libreoffice.org/)
[![Licença MPL-2.0](https://img.shields.io/badge/licen%C3%A7a-MPL--2.0-blue)](LICENSE)

### [⬇ Baixar o Solver NLP (solver-nlp.oxt)](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases/latest/download/solver-nlp.oxt)

Testado no Windows e no Linux (no macOS também deve funcionar). É de graça
e de código aberto.
Também há uma [planilha de exemplo](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases/latest/download/exemplo-solver-nlp.ods)
para experimentar.

![Janela do modelo do Solver NLP, ao lado de uma carteira de investimentos](docs/img/janela-modelo.png)

## Por que usar

* **Resolve o que o Solver do LibreOffice não resolve.** O Solver que vem
  com o LibreOffice trata bem modelos lineares, mas para os não lineares só
  tem algoritmos evolutivos e de enxame. O Solver NLP traz um método por
  gradiente, como o GRG Não Linear do Excel, e o otimizador do SciPy.
* **É rápido.** Numa carteira de ações não linear com 195 variáveis, o
  solve leva **2,1 s** no Windows (antes da tradução das fórmulas, levava
  60 s). Na mesma carteira, o Evolutivo chega ao mesmo ótimo em **5,1 s**.
  Para ficar rápido, a extensão traduz as fórmulas da planilha para Python
  e confere a tradução com a planilha antes de usá-la.
* **Abre os modelos do Excel.** O modelo fica gravado na planilha no mesmo
  formato do Solver do Excel e do LibreOffice: um modelo feito num deles
  abre nos outros. Dos 41 exemplos públicos de Solver da Frontline (a
  empresa que faz o Solver do Excel), **40 resolvem**. Os 32 lineares dão o
  mesmo ótimo que o lp_solve do próprio LibreOffice. O único que fica de
  fora usa uma função de suplemento do Excel que o LibreOffice não tem.
* **Tem os três métodos do Excel:**
  * GRG Não Linear (SLSQP do SciPy), com Multistart para modelos com vários
    ótimos;
  * LP Simplex (HiGHS);
  * Evolutivo, com busca local pelo GRG.
* **Aceita inteiras, binárias e "todos diferentes"** em qualquer método,
  inclusive no GRG (por branch and bound).
* **A janela é como a do Excel.** O modelo se monta selecionando as células
  com o mouse. O botão **Parar** pausa e **Continuar** segue de onde parou;
  no fim, você escolhe manter a solução ou restaurar os valores originais.
  Um relatório completo fica disponível.
* **Instala o Python sozinho no Windows.** Se o computador não tiver um
  Python com SciPy, o primeiro **Resolver** oferece baixar um (63 MB, sem
  administrador e só para a extensão).

| | Solver do LibreOffice | Solver NLP |
|---|---|---|
| Linear (Simplex), com inteiras e binárias | sim | sim (HiGHS) |
| Não linear por gradiente, como o GRG do Excel | não | **sim** (SLSQP) |
| Evolutivo | sim | sim, com busca local pelo GRG |
| "Todos diferentes" (o *AllDifferent* do Excel) | não | **sim** |
| Multistart | não | **sim** |

## Como instalar

1. Baixe o [`solver-nlp.oxt`](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases/latest/download/solver-nlp.oxt).
2. No LibreOffice, abra **Ferramentas → Gerenciador de extensões →
   Adicionar** e escolha o arquivo baixado. Feche e abra o LibreOffice de
   novo.
3. Abra uma planilha e use **Ferramentas → Solver NLP...**, logo abaixo do
   **Solver...** do LibreOffice. A janela já abre com o modelo que estiver
   gravado na planilha. Clique em **Resolver**.

O otimizador roda num Python com SciPy, separado do LibreOffice:

* **Windows:** se já houver um Python com SciPy (por exemplo, o do
  python.org com `py -m pip install scipy`), a extensão usa esse. Se não
  houver, no primeiro **Resolver** ela oferece instalar um sozinha.
* **Linux:** instale o SciPy pelo gerenciador de pacotes, por exemplo
  `sudo apt install python3-scipy` ou `sudo dnf install python3-scipy`.
* **macOS:** `python3 -m pip install scipy`.

Precisa do LibreOffice 7.0 ou mais novo. Foi testado no LibreOffice 26.8 no
Windows 11 e no 24.2 no Linux. A janela está em português.

## Experimente

A [planilha de exemplo](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases/latest/download/exemplo-solver-nlp.ods)
(também em [`exemplos/`](exemplos/)) tem dois modelos prontos, com dados
inventados:

* **Carteira:** o menor risco para um retorno desejado (não linear, GRG).
  Partindo de 20% em cada ativo, o risco cai de 9,93% para 8,48%.
* **Produção:** o maior lucro de uma marcenaria com os recursos do mês
  (linear, com quantidades inteiras). O lucro ótimo é 4.500.

Clique na aba do modelo e use **Ferramentas → Solver NLP... → Resolver**.

![Janela do resultado: o solver achou o ótimo e mostra o resumo](docs/img/janela-resultado.png)

## Perguntas frequentes

**Abre os modelos que eu fiz no Excel?** Sim. Abra o `.xlsx` no
LibreOffice e use **Ferramentas → Solver NLP...**: o modelo aparece na
janela. Ao salvar, o modelo continua no arquivo, inclusive em `.ods`.

**O Solver do próprio LibreOffice continua funcionando?** Sim. O Solver NLP
é um item à parte no menu, e o modelo gravado por um é lido pelo outro.

**Que funções de planilha ele entende?** As fórmulas do modelo são
traduzidas para Python e conferidas com a planilha. Se alguma função não
puder ser traduzida, ou se a tradução não bater, o solve calcula pela
própria planilha. Fica mais lento, mas o resultado é o mesmo. Funções de
suplementos do Excel, como a QUADPRODUCT, não existem no LibreOffice.

**Onde fica o relatório?** Marque **Abrir o relatório completo** na janela
do resultado. O arquivo fica em `%TEMP%\nlpsolver\` no Windows.

**Encontrou um problema?** Abra uma
[issue](https://github.com/psrs2000/LibreOffice-NLP-Solver/issues) e
inclua o relatório do solve.

Mais detalhes sobre a instalação, as janelas e os métodos estão em
[extensao/README.md](extensao/README.md).

## Como funciona

```
LibreOffice Calc                              Python externo (com SciPy)
┌──────────────────────────────┐   texto    ┌──────────────────────────┐
│ extensão .oxt (Python do LO) │ ◄────────► │ otimizador               │
│ - lê o modelo (solver_*)     │ stdin/out  │ - linprog / HiGHS        │
│ - lê as fórmulas do modelo   │            │ - SLSQP, branch and bound│
│ - confere a tradução         │            │ - evolutivo, Multistart  │
│ - janela do solver           │            │ - fórmulas em NumPy      │
└──────────────────────────────┘            └──────────────────────────┘
```

O Python que vem com o LibreOffice no Windows não tem NumPy nem SciPy. Por
isso o otimizador roda num Python separado, e as duas partes conversam por
linhas de texto.

A extensão manda ao Python externo as fórmulas de que o modelo depende, e
ele as traduz para NumPy. Depois de conferir a tradução com a planilha, o
externo resolve sem pedir pontos ao LibreOffice. Se alguma fórmula não
puder ser traduzida, ou se a tradução não bater com a planilha, o solve
avalia pela planilha.

## Histórico do desenvolvimento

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
| 6, modelos do Excel | pronta e testada no Windows (0.8.1) | Nomes definidos nas restrições, **inteiras no GRG** (LP inteiro se o modelo for linear; senão branch and bound sobre o GRG), **"todos diferentes"**, restrição que não depende das variáveis, recálculo da planilha antes do solve: 40 de 41 exemplos públicos da Frontline resolvem (antes, 15). No Windows, os 24 solves conferidos deram o mesmo resultado que no Linux |

## Estrutura do repositório

```
extensao/        a extensão (.oxt) e o programa externo com SciPy
dist/            a extensão pronta para instalar
exemplos/        planilha de exemplo (dados inventados)
docs/img/        imagens deste README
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
publicar o código das modificações. O resto do programa que os use pode
ter outra licença.

## In English

**NLP Solver for LibreOffice Calc** is a free extension that brings an
Excel-style Solver to LibreOffice. It offers GRG Nonlinear (SciPy SLSQP),
Simplex LP (HiGHS) and Evolutionary methods, with integer, binary and
AllDifferent constraints in every method. It reads and writes the same
`solver_*` model that Excel stores in the workbook. It translates the
model's formulas to NumPy and checks them against the sheet, so a 195-variable
nonlinear portfolio solves in about 2 s. The optimizer runs in a separate
Python with SciPy; on Windows, the extension can install one by itself.
The user interface is in Portuguese.
[Download `solver-nlp.oxt`](https://github.com/psrs2000/LibreOffice-NLP-Solver/releases/latest/download/solver-nlp.oxt).
