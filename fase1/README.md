# Fase 1 — medir o tempo de recálculo

Antes de construir a janela do solver, esta fase responde a uma pergunta:
**quanto custa, dentro do LibreOffice, uma avaliação do modelo** (escrever as
variáveis, recalcular a planilha e ler o objetivo e as restrições)? E o
**canal de texto** com um Python externo que tenha SciPy, que é a arquitetura
prevista, aguenta esse ritmo?

O resultado decide como o solver vai conversar com a planilha (fase 2).

## O que tem nesta pasta

| Caminho | O que é |
|---|---|
| `dist/solver-nlp-fase1.oxt` | Extensão pronta para instalar (menu **Solver (Fase 1)** no Calc) |
| `extensao/` | Código-fonte da extensão; `medicao_fase1.py` faz todo o trabalho |
| `construir_oxt.py` | Gera o `.oxt` a partir de `extensao/` |
| `rodar_headless.py` | Roda a medição sem janela, pela linha de comando (para testes) |
| `experimentos/scipy_pela_ponte.py` | Experimento que resolve os modelos com SciPy para contar avaliações (só no Linux) |

A extensão lê o modelo que o Solver salvou na planilha (os nomes ocultos
`solver_adj`, `solver_opt`, `solver_lhsN`/`relN`/`rhsN`…, que são o mesmo
formato no Excel e no LibreOffice). Ela não altera a planilha: no fim, os
valores originais são escritos de volta e o relatório confere se o estado
ficou igual ao de antes.

## Como rodar no Windows (LibreOffice 25.8)

1. **Python com SciPy** (só para o teste do canal de texto). Se ainda não
   tiver: instale o Python pelo python.org e, num terminal, rode
   `py -m pip install scipy`. A extensão procura o Python sozinha: o lançador
   `py`, o `python` do PATH, as pastas comuns do python.org e do
   Anaconda/Miniconda. Para indicar um caminho específico, crie a variável de
   ambiente `NLPSOLVER_PYTHON` com o caminho do `python.exe`.
2. **Instale a extensão**: baixe `fase1/dist/solver-nlp-fase1.oxt`, depois
   **Ferramentas > Gerenciador de extensões > Adicionar…** e reinicie o
   LibreOffice.
3. **Abra a planilha** (a ração `.ods` ou a carteira `.xlsx`) e use o menu
   **Solver (Fase 1) > Medir tudo (recálculo + canal de texto)**.
4. A medição leva de alguns segundos (ração) a cerca de 30–40 s (carteira), e
   o LibreOffice parece travado enquanto ela roda. No fim aparece um resumo e
   o relatório completo é salvo ao lado da planilha como
   `<nome>_fase1_medicao.txt`, junto com os dados brutos em `.json`.
5. **Mande de volta os dois `.txt`** (ração e carteira). Os números do
   Windows são os que valem para a decisão.

**Sem instalar a extensão:** copie `extensao/medicao_fase1.py` para
`%APPDATA%\LibreOffice\4\user\Scripts\python\` (crie as pastas se não
existirem), abra a planilha e use **Ferramentas > Macros > Executar macro >
Minhas macros > medicao_fase1 > medir_tudo**.

**Linha de comando (opcional):**
`"C:\Program Files\LibreOffice\program\python.exe" fase1\rodar_headless.py planilha.ods`.
O comando sobe um LibreOffice invisível com um perfil temporário e grava o
relatório ao lado da planilha. Com `--remoto`, a medição passa pela ponte UNO,
o que serve só para comparação.

## O que é medido

Cada modo repete a avaliação em pontos próximos do atual, por até 6 s ou 300
vezes, e informa a mediana, o mínimo e o p90:

| Modo | O que faz |
|---|---|
| `auto` | Cálculo automático ligado; escreve todas as variáveis de uma vez e lê os resultados. O LibreOffice recalcula só o que a leitura precisa |
| `dif_finita` | Igual ao `auto`, mas muda **uma** variável por vez, como num gradiente por diferenças finitas |
| `celula_a_celula` | Escreve as variáveis uma a uma, para mostrar o custo de não escrever em bloco |
| `calculate` | Cálculo automático desligado, com `calculate()` explícito |
| `calculateAll` | Recálculo completo forçado; é o pior caso |
| `auto_sem_bloqueio` | Só quando há janela visível: igual ao `auto`, mas sem bloquear a atualização da tela |

Depois, a **conferência** compara cada modo barato com o recálculo completo
nos mesmos pontos. Se algum divergir, ele não é recomendado. O **canal de
texto** sobe o Python externo, mede o tempo de partida mais o `import scipy`
e cronometra ciclos de "manda os resultados, recebe o próximo ponto" com o
tamanho real do modelo, incluindo um lote de n+1 pontos.

## Resultados preliminares (servidor de testes: Linux, LibreOffice 24.2, 4 CPUs)

Estes números vêm de uma máquina Linux sem tela. Os do Windows serão
diferentes, mas as proporções devem se manter.

| | Ração (n = 10, 15 células lidas) | Carteira (n = 195, 3 células lidas) |
|---|---|---|
| Recálculo completo inicial | 1,1 ms | 10,8 ms |
| `auto` (1 avaliação) | **0,24 ms** | **10,6 ms** (escrita 5,7 + recálculo/leitura 4,9) |
| `dif_finita` (1 variável) | 0,18 ms | **5,3 ms** |
| `celula_a_celula` | 0,38 ms | 15,0 ms |
| `calculate` | 0,43 ms | 12,5 ms |
| `calculateAll` | 0,29 ms | 14,7 ms |
| Conferência dos modos baratos | OK (diferença 0) | OK (diferença 0) |
| Ponte UNO remota (`auto`) | 1,19 ms (5× mais lento) | 12,4 ms |
| Canal de texto: ciclo resultados → próximo ponto | 0,064 ms | **0,12 ms** |
| Canal de texto: lote de n+1 pontos | 0,18 ms | 10 ms |
| Partida do Python externo + `import scipy` | 0,33 s | 0,36 s |
| 1 gradiente por diferenças finitas | 2 ms | **≈ 1,0 s** |

Experimentos extras na carteira:

* O **cálculo em threads** (opção padrão do LibreOffice) ajuda: desligado, a
  avaliação sobe de 10,4 ms para 12,5 ms.
* **Encurtar os intervalos** que vão até a linha 10002 para a linha 260 não
  mudou nada. O custo vem das ~1.500 células de fórmula que dependem dos
  pesos, não dos intervalos vazios.

### Quantas avaliações um solve de verdade precisa

Com `experimentos/scipy_pela_ponte.py` (SciPy avaliando pela planilha,
gradiente por diferença finita escrevendo uma célula por vez):

| Caso | Método | Iterações | Avaliações | Tempo | Resultado |
|---|---|---|---|---|---|
| Ração | extração linear + HiGHS (`linprog`) | — | 13 | 0,03 s | custo **1,487816** (ótimo) |
| Ração | SLSQP | 11 | 124 | 0,1 s | 1,48782 (concorda) |
| Carteira, B1 fixo em −1, objetivo cru | SLSQP | 24–67 | 4.000–12.700 | 28–93 s | **falha** (busca linear) e termina inviável |
| Carteira, B1 fixo em −1, **`asinh(objetivo)`** | SLSQP | 29 | 5.517 | 38 s | **converge**: 86,27 → **1243,3**, restrições OK, 16 ativos |

Esses tempos passam pela ponte UNO (≈ 7 ms por avaliação). Dentro do
LibreOffice, a mesma conta deve ficar em torno de 30 s.

## Conclusões para a fase 2

1. **A arquitetura de texto está aprovada.** O ciclo pelo canal (0,12 ms)
   custa cerca de 1% de uma avaliação da carteira (10,6 ms). O gargalo é o
   recálculo da planilha, não a comunicação nem o otimizador.
2. **Modo de recálculo:** usar o automático com a tela bloqueada
   (`lockControllers` + `addActionLock`), sem `calculate()`. Ele é o mais
   rápido e a conferência mostrou que é exato.
3. **Escrever as variáveis em bloco** (`setDataArray`). Escrever célula a
   célula custa 40% a mais.
4. **O gradiente deve ser calculado do lado da extensão**, mudando uma
   variável por vez (5,3 ms contra 10,6 ms por avaliação). O protocolo deve
   ter um comando do tipo "gradiente em x com passo h", em vez de o Python
   externo mandar n+1 pontos completos.
5. **Escala do objetivo:** objetivos de razão muito íngremes (como
   Sharpe/(1−R²) da carteira) precisam de transformação. O `asinh` que o
   `optimizer.py` do Portfolio_Optimizer_TKINTER já usa resolveu o caso. O
   solver geral deve oferecer essa opção ou escalar automaticamente.
6. **Ordem de grandeza na carteira:** NLP em ~30 iterações, ~5.500
   avaliações, ~30–40 s. O evolutivo é muito mais caro: uma geração com
   população 15·n = 2.925 pontos leva cerca de 30 s, então só serve com
   população pequena ou como complemento.

## Observações sobre os casos de referência (para confirmar)

* **Ração:** os valores salvos na planilha (custo 1,483) violam a restrição
  de energia metabolizável (2755 < 2800). O ótimo viável é **1,487816**, e a
  extração linear e o SLSQP concordam.
* **Carteira:** o modelo salvo no `.xlsx` limita B1:GN1 entre as linhas 3 e
  2. Para B1 (IBOV), as duas são 0, o que obriga B1 = 0. Só que a planilha
  está com B1 = −1, como um short fixo, que é o que o
  `optimize_portfolio_with_shorts` do `optimizer.py` faz. Com B1 = 0, o
  objetivo salta para 3938 e o SLSQP não sai do lugar. Com B1 fixo em −1, ele
  converge para 1243,3. Falta confirmar qual das duas é a intenção, porque
  isso define a resposta de referência.
* As duas planilhas **não estão no repositório**, porque ele é público e a da
  carteira tem dados pessoais. O `.gitignore` bloqueia `*.xlsx` e `*.ods`.
