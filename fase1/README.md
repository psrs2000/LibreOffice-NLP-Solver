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

## Como rodar no Windows (LibreOffice 26.8)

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

## Resultados no Windows (máquina-alvo)

Medido pelo menu da extensão, com a planilha aberta na tela: Windows 11,
LibreOffice 26.8.3.1 (Python 3.13 embutido), Intel de 8 CPUs, Python externo
3.13.3 com SciPy 1.15.3, encontrado sozinho via `py -3`. Para comparar, a
última coluna de cada caso traz o servidor de testes (Linux, LibreOffice
24.2, sem tela).

| Por avaliação | Ração Windows | Ração Linux | Carteira Windows | Carteira Linux |
|---|---|---|---|---|
| **`auto`, tela bloqueada** | **0,231 ms** | 0,235 ms | **10,7 ms** | 10,6 ms |
| `auto`, tela **sem** bloqueio | 12,1 ms (52×) | — | 34,2 ms (3,2×) | — |
| `dif_finita` (1 variável) | 0,101 ms | 0,177 ms | **4,0 ms** | 5,3 ms |
| `celula_a_celula` | 0,193 ms | 0,381 ms | 8,9 ms | 15,0 ms |
| `calculate` | 0,81 ms | 0,43 ms | 21,8 ms (instável: 9–35) | 12,5 ms |
| `calculateAll` | 0,35 ms | 0,29 ms | 26,1 ms (instável: 17–37) | 14,7 ms |
| Conferência com recálculo completo | OK | OK | OK | OK |
| Canal de texto: ciclo resultado → próximo ponto | 0,035 ms | 0,064 ms | **0,081 ms** | 0,12 ms |
| Canal de texto: lote de n+1 pontos | 0,13 ms | 0,18 ms | 12,5 ms | 10 ms |
| Partida do Python externo + `import scipy` | 0,60 s | 0,33 s | 0,68 s | 0,36 s |
| 1 gradiente (n × `dif_finita` + 1 `auto`) | 1 ms | 2 ms | **0,79 s** | 1,0 s |

Experimentos extras na carteira (Linux):

* O **cálculo em threads** (opção padrão do LibreOffice) ajuda: desligado, a
  avaliação sobe de 10,4 ms para 12,5 ms.
* **Encurtar os intervalos** que vão até a linha 10002 para a linha 260 não
  mudou nada. O custo vem das ~1.500 células de fórmula que dependem dos
  pesos, não dos intervalos vazios.

### Quantas avaliações um solve de verdade precisa

Com `experimentos/scipy_pela_ponte.py` (SciPy avaliando pela planilha,
gradiente por diferença finita escrevendo uma célula por vez), no Linux:

| Caso | Método | Iterações | Avaliações | Tempo (Linux, ponte UNO) | Resultado |
|---|---|---|---|---|---|
| Ração | extração linear + HiGHS (`linprog`) | — | 13 | 0,03 s | custo **1,487816** (ótimo) |
| Ração | SLSQP | 11 | 124 | 0,1 s | 1,48782 (concorda) |
| Carteira, B1 fixo em −1, objetivo cru | SLSQP | 24–67 | 4.000–12.700 | 28–93 s | **falha** (busca linear) e termina inviável |
| Carteira, B1 fixo em −1, **`asinh(objetivo)`** | SLSQP | 29 | 5.517 | 37 s | **converge**: 86,27 → **1243,3**, restrições OK, 16 ativos |
| Carteira **como salva (B1 = 0)**, objetivo cru | SLSQP | — | — | — | **falha**: para em 3937,92 |
| Carteira **como salva (B1 = 0)**, **`asinh(objetivo)`**, passo 1e-6 | SLSQP | 60 | 11.840 | 94 s | **converge**: 86,27 → **8191,46**, restrições OK, 38 ativos |

O modelo como está salvo (B1 entre 0 e 0, portanto B1 = 0) é o correto: B1
é resultado da otimização. A referência da carteira é **8191,46**.

**Estimativa para o Windows:** o solve da carteira tem ~11.700 avaliações
de diferença finita (4,0 ms cada) e ~60 avaliações completas (10,7 ms
cada). Dá cerca de **48 s de planilha**, mais 0,7 s de partida do Python e
menos de 1 s de canal. A ração leva poucos milissegundos de planilha, e a
partida do Python (0,6 s) passa a ser o maior custo.

## Conclusões para a fase 2

1. **A arquitetura de texto está aprovada no Windows.** O ciclo pelo canal
   (0,08 ms) custa menos de 1% de uma avaliação da carteira (10,7 ms). O
   gargalo é o recálculo da planilha, não a comunicação nem o otimizador. A
   extensão abriu o Python externo e achou o SciPy sem configuração.
2. **Bloquear a tela durante o solve é obrigatório.** Sem bloqueio, o
   LibreOffice redesenha a planilha a cada escrita: +12 ms por avaliação na
   ração (52× mais lento) e +23 ms na carteira (3,2×). O progresso deve ser
   mostrado de vez em quando, com a tela travada no resto do tempo.
3. **Modo de recálculo: automático** (`lockControllers` + `addActionLock`,
   sem `calculate()`). É o mais rápido, o mais estável e exato. No Windows,
   com a janela aberta, `calculate()` e `calculateAll()` ficaram 2–2,5× mais
   lentos e oscilaram muito.
4. **Escrever só o que mudou.** O custo da escrita está em marcar como
   "sujas" as fórmulas que dependem de cada célula alterada, não na chamada
   da API. Escrever em bloco ou célula a célula empata: o bloco ganhou no
   Linux e perdeu no Windows (10,7 contra 8,9 ms). Mudar uma variável só
   custa 4,0 ms.
5. **O gradiente deve ser calculado do lado da extensão**, mudando uma
   variável por vez. O protocolo deve ter um comando do tipo "gradiente em x
   com passo h", em vez de o Python externo mandar n+1 pontos completos.
6. **Abrir o Python externo cedo.** A partida mais o `import scipy` leva
   0,6–0,7 s. Isso é desprezível na carteira, mas é 200× o solve da ração.
   O processo deve subir quando a janela do solver abrir, ou ficar vivo
   entre um solve e outro.
7. **Escala do objetivo:** objetivos de razão muito íngremes (como
   Sharpe/(1−R²) da carteira) precisam de transformação. O `asinh` que o
   `optimizer.py` do Portfolio_Optimizer_TKINTER já usa resolveu o caso. O
   solver geral deve oferecer essa opção ou escalar automaticamente.
8. **O evolutivo é caro** neste tamanho: uma geração com população
   15·n = 2.925 pontos leva cerca de 32 s. Ele só serve com população pequena
   ou como complemento do método por gradiente.

## Observações sobre os casos de referência

* **Ração:** os valores salvos na planilha (custo 1,483) violam a restrição
  de energia metabolizável (2755 < 2800). O ótimo viável é **1,487816**, e a
  extração linear e o SLSQP concordam.
* **Carteira:** o modelo salvo no `.xlsx` limita B1:GN1 entre as linhas 3 e
  2. Para B1 (IBOV), as duas são 0, o que obriga B1 = 0. Isso foi confirmado
  como a intenção (B1 é resultado da otimização), então a referência é
  **8191,46**, com o objetivo em `asinh`. Sem o `asinh`, o SLSQP para em
  3937,92. (O 1243,3 da tabela acima era com B1 fixo em −1, caso descartado.)
* As duas planilhas **não estão no repositório**, porque ele é público e a da
  carteira tem dados pessoais. O `.gitignore` bloqueia `*.xlsx` e `*.ods`.
