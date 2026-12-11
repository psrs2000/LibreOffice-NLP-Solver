# Extensão do Solver NLP

Esta pasta é a extensão de verdade. O arquivo pronto para instalar é
[`dist/solver-nlp.oxt`](../dist/solver-nlp.oxt), gerado por
`python construir_oxt.py`.

A extensão define o modelo numa janela parecida com a do Solver do Excel e
o resolve. O modelo fica gravado na planilha no mesmo formato do Solver do
Excel e do LibreOffice: um modelo feito num deles abre nos outros.

## Como instalar e usar (Windows)

1. O otimizador roda num Python com SciPy. Se o computador já tiver um
   (por exemplo, o do python.org com `py -m pip install scipy`), a extensão
   usa esse. Se não tiver, no primeiro **Resolver** ela oferece instalar um
   sozinha (veja [Instalação automática do Python](#instalação-automática-do-python)).
2. No LibreOffice: **Ferramentas → Gerenciador de extensões → Adicionar** e
   escolha `solver-nlp.oxt`. Feche e abra o LibreOffice.
3. Abra a planilha e use **Ferramentas → Solver NLP...** (logo abaixo do
   **Solver...** do LibreOffice). Abre direto a janela do modelo (veja
   abaixo), já com o modelo que estiver gravado na planilha; o botão
   **Resolver** grava o modelo e resolve, numa janela com progresso (veja
   abaixo). Até a 0.6.4 havia um menu **Solver NLP** próprio, com três
   itens; desde a 0.6.5 é só este item. (O LibreOffice não aceita um item
   clicável direto na barra de menus: um menu próprio teria de abrir uma
   lista.)
4. O relatório completo fica em `%TEMP%\nlpsolver\solve_<nome da planilha>.txt`
   (e um `.json` com os números). O que o Python externo escreve de
   diagnóstico fica em `%TEMP%\nlpsolver\externo_stderr.log`.

### Instalação automática do Python

O Python que vem com o LibreOffice não tem NumPy nem SciPy, e não dá para
instalar o SciPy nele (não tem pip, e a pasta do LibreOffice exige
administrador e é trocada a cada atualização). Por isso, no Windows, quando
não há nenhum Python com SciPy que funcione, o primeiro **Resolver**
pergunta se pode baixar e instalar um, só para o Solver NLP:

* **o que baixa**: o Python 3.14.10 "embeddable" oficial do python.org (um
  `.zip` pronto para uso, sem instalador, que não mexe no registro nem no
  PATH) e as rodas do NumPy 2.5.5 e do SciPy 1.18.1, do PyPI: 63 MB no
  Windows de 64 bits (x64), 48 MB no ARM64. Versões e assinaturas (SHA-256)
  ficam fixas na extensão; um arquivo que não confira não é usado;
* **onde põe**: `%LOCALAPPDATA%\NLPSolver\python` (uns 160 MB), sem
  administrador. Primeiro descompacta numa pasta à parte, testa o import do
  SciPy e só então põe no lugar: se algo falhar ou você clicar em
  **Cancelar**, nada fica pela metade;
* **depois**: o solve começa sozinho. Daí em diante a extensão usa esse
  Python primeiro (o arquivo `nlpsolver_python.json` na pasta diz as
  versões). Para desinstalar, basta apagar a pasta `NLPSolver`; remover a
  extensão não a apaga.

Se você responder **Não**, nada é baixado e a mensagem diz como instalar à
mão. Atrás de um proxy, vale a configuração de proxy do Windows; se o
Python do LibreOffice não conseguir abrir a conexão segura, a extensão
tenta pelo `curl.exe` do Windows. Windows de 32 bits não tem SciPy pronto:
lá só dá para instalar à mão.

No Linux e no macOS não há instalação automática: o Python costuma vir com
o sistema, e o SciPy vem do gerenciador de pacotes. A mensagem diz o
comando (`sudo apt install python3-scipy`, `sudo dnf install
python3-scipy`, `python3 -m pip install scipy`...).

Para **testar a instalação automática num computador que já tem Python**,
abra o LibreOffice com a variável `NLPSOLVER_PYTHON=proprio`, que faz a
extensão usar só o Python instalado por ela (no Prompt de Comando:
`set NLPSOLVER_PYTHON=proprio` e depois
`"C:\Program Files\LibreOffice\program\soffice.exe" --calc`). Depois
do teste, sem a variável, a extensão continua preferindo esse Python; para
voltar ao seu, apague a pasta `%LOCALAPPDATA%\NLPSolver`.

### A janela do modelo

* **Objetivo**: a célula a otimizar, e **Para**: Máximo, Mínimo ou
  "Valor de" um número.
* **Células variáveis**: as células que o solver pode mudar (várias áreas
  separadas por `;`).
* **Restrições**: a lista do modelo. Para incluir uma, preencha **Células**,
  **Relação** (`<=`, `=`, `>=`, inteiro, binário, todos diferentes) e
  **Valor** (um número, células ou um nome definido) e clique em
  **Adicionar**. Clicar numa linha da lista põe essa
  restrição nos campos, para **Alterar** ou **Excluir**.
* **Tornar não negativas as variáveis sem limite inferior**: como no Excel.
* **Método**: GRG Não Linear (SLSQP), LP Simplex (HiGHS) ou Evolutivo
  (evolução diferencial com busca local pelo GRG; veja "Como resolve").
* **Opções...**: as opções do Solver do Excel, gravadas com os mesmos nomes:
  * tempo máximo (segundos) e iterações máximas (vazio = sem limite; no
    Evolutivo as iterações são as gerações). A pausa não conta no tempo;
  * precisão das restrições (padrão 0,000001);
  * do GRG: "partida suave" (desmarcada), "Multistart" (desmarcado) e
    "partidas do Multistart" (10); veja "Como resolve";
  * do Evolutivo: tamanho da população (100), semente aleatória (0 = um
    sorteio diferente a cada solve), tempo máximo sem melhora (30 s),
    convergência (0,0001), "refinar com o GRG durante e no fim" (marcada) e
    "modelo de liga/desliga" (desmarcada; veja "Como resolve").

  Passe o mouse sobre cada opção para ver o que ela faz. **Padrões** volta
  aos valores padrão.
* Os botões **...** servem para escolher as células com o mouse. A janela
  some, você seleciona as células na planilha e, ao soltar o botão do
  mouse, ela volta com a referência no campo. Também dá para digitar
  (`B28`, `C5:C14`, `Folha.A1:B3` ou `$Folha.$A$1`).
* **Resolver** grava o modelo e abre a janela do solve. **Gravar e
  fechar** só grava. **Cancelar** fecha sem mudar nada. O modelo gravado
  só fica no arquivo quando você salvar a planilha.
* Antes de gravar, a janela confere o modelo: referências que não existem,
  objetivo com mais de uma célula, lados de uma restrição com tamanhos
  diferentes, "inteiro" fora das variáveis, fórmulas nas células
  variáveis. Se houver uma restrição nos campos que não foi adicionada à
  lista, a janela pergunta antes de gravar.

### A janela do solve

* **Durante o solve**, a janela mostra a etapa, o objetivo inicial, a
  iteração, o objetivo atual, quantas vezes a planilha foi avaliada e o
  tempo. A planilha atrás dela fica congelada de propósito, porque assim o
  solve é bem mais rápido. Os gráficos também ficam congelados e só são
  redesenhados no fim (não precisa tirá-los da planilha).
* **Parar** pausa o solve (até no meio de um gradiente). A planilha e os
  gráficos passam a mostrar o último ponto que o método aceitou e a janela
  oferece:
  * **Continuar**: o solve segue exatamente de onde parou, sem perder nada
    do que o método já tinha aprendido (no GRG, a aproximação da curvatura;
    no Evolutivo, a população). O tempo parado não conta no tempo máximo;
  * **Encerrar**: termina o solve com esse ponto e vai para a tela do fim.
* **No fim**, a planilha passa a mostrar o ponto encontrado e a janela
  mostra o resumo. Você escolhe:
  * **Manter a solução**: os valores ficam na planilha;
  * **Restaurar os valores originais**: tudo volta como estava antes.

  O botão já selecionado é o recomendado. É "Manter" quando o ponto cumpre
  as restrições e não piora o objetivo; nos outros casos é "Restaurar".

  Se o solve não terminou (encerrado na pausa, tempo ou iterações
  esgotados), aparece também **Continuar**: resolve de novo a partir do
  ponto encontrado. "Restaurar", depois, ainda volta aos valores de antes do
  primeiro solve.
* **Se não houver ponto para mostrar** (modelo com erro, Python não
  encontrado, problema inviável), a janela explica o motivo e só tem
  **Fechar**. Nesse caso a planilha não muda.
* A caixa **Abrir o relatório completo** abre o relatório depois que a
  janela fecha.
* **Enquanto a janela está aberta**, a planilha não pode ser fechada.

Se o Python certo não for encontrado sozinho, defina a variável de ambiente
`NLPSOLVER_PYTHON` com o caminho do `python.exe`. A ordem de busca é:
`NLPSOLVER_PYTHON`, `py -3`, `python` no PATH, as pastas padrão do
python.org e do Anaconda/Miniconda.

## Como resolve

* **Fórmulas traduzidas** (desde a 0.8.0): antes de resolver, a extensão lê
  as fórmulas de que o objetivo e as restrições dependem e as manda ao
  Python externo. Lá, o tradutor (`externo/tradutor.py`, o mesmo do Solver
  NLP do ONLYOFFICE) as converte para NumPy. Cada célula vira um vetor, e
  as fórmulas arrastadas pela coluna viram uma conta só para a coluna toda.
  * **Conferência:** a tradução é comparada com a planilha no ponto inicial
    e num ponto de teste, com todas as variáveis mexidas. O ponto de teste
    é o único pedido à planilha, e a diferença relativa aceita é 1e-8. Se
    bater, o método inteiro (GRG, LP, Evolutivo, Multistart) avalia pela
    tradução; só o progresso passa pelo LibreOffice, no máximo a cada
    0,2 s, para a janela e o Parar.
  * **No fim**, a solução é conferida na própria planilha, como sempre, e
    o relatório mostra a diferença entre a tradução e a planilha ali.
  * **Leitura:** a extensão segue as referências a partir das células do
    modelo e só lê o que ele usa. Numa pasta grande com um modelo pequeno,
    o custo é o do modelo.
  * **Formato das fórmulas:** o LibreOffice devolve as fórmulas no formato
    da API dele (`SUM(A1;B2)`, `$Folha.A1`, `FLOOR.XCL`). A conversão para
    o formato do Excel (`SUM(A1,B2)`, `Folha!A1`, `FLOOR`) é feita no
    texto: os nomes de função são perguntados ao LibreOffice uma vez por
    nome. O que foge do comum (matriz `{…}`, interseção, outra pasta) vai
    pelo caminho exato do LibreOffice (FormulaParser com a gramática
    OOXML), que custa uns 0,2 ms por fórmula.
  * **Quando não traduz:**
    * funções que o tradutor não conhece, desde que mudem com as variáveis;
    * referências de tabela (`Tabela[Coluna]`);
    * fórmulas matriciais de várias células;
    * texto que muda com as variáveis;
    * referência circular;
    * a tradução não bater com a planilha.

    Nesses casos o solve avalia pela planilha, como na 0.7.0, e o relatório
    diz o motivo. A tradução respeita as diferenças do LibreOffice, por
    exemplo `CEILING` de negativo, `FLOOR` com fator 0 e `GEOMEAN` de
    negativos.
  * `{"traduzir": false}` nas opções (por exemplo em
    `rodar_headless.py --opcoes`) desliga a tradução.
* **Modelo linear** (Simplex escolhido no modelo, ou "supor linear"): a
  extensão muda cada variável em 1 e lê a planilha, o que dá os
  coeficientes. Depois confere a linearidade num ponto sorteado e resolve
  com o HiGHS (`scipy.optimize.linprog`), aceitando variáveis inteiras e
  binárias. Se o modelo se diz linear mas não é, cai no método não linear e
  avisa.
* **Inteiras no GRG** (desde a 0.8.1): como o GRG do Excel, que faz branch
  and bound. Se o modelo for linear (conferido como no LP), vai para o LP
  inteiro do HiGHS, que acha o ótimo exato; senão, branch and bound sobre o
  SLSQP: resolve sem exigir inteiros, divide na variável mais fracionária
  (x <= piso e x >= teto), segue em profundidade e descarta os ramos que não
  ganham do melhor ponto inteiro. Num modelo não convexo, como no Excel, o
  resultado pode não ser o ótimo global.
* **Todos diferentes** (desde a 0.8.1): como no Excel, as N células ficam
  com os inteiros de 1 a N, cada um numa célula. No LP vira uma atribuição
  (variáveis 0/1 auxiliares); no branch and bound do GRG, dois valores
  iguais dividem em xi <= xj - 1 e xi >= xj + 1; no Evolutivo, cada ponto é
  consertado pela ordem dos valores (vira uma permutação).
* **Restrição que não depende das variáveis** (como "B3 = 40000" com B3
  fixo): deixava a matriz do SLSQP singular. Desde a 0.8.1, se isso
  acontece, ela sai do GRG (com aviso) quando já está cumprida; se não está,
  o relatório diz que nenhum valor das variáveis resolve.
* **Modelo não linear**: SLSQP (`scipy.optimize.minimize`) com o gradiente
  por diferença finita calculado na planilha, mudando uma variável por vez
  (passo relativo 1e-6). Primeiro tenta com o objetivo em `asinh`, que
  resolve objetivos de razão muito íngremes (como o da carteira). Se não
  convergir, tenta com o objetivo cru e fica com o melhor ponto viável. No
  fim, variáveis que ficaram a 1e-9 de um limite (restos como 3e-21) são
  encostadas no limite, se isso não piorar nada.
* **Evolutivo**: evolução diferencial própria (cada ponto adapta seus
  parâmetros, como no jDE; mutação "current-to-pbest") para modelos não
  suaves (SE, PROCV, ARRED...) ou com variáveis inteiras e binárias num
  modelo não linear. Precisa de limites inferior e superior em todas as
  variáveis (restrições como `B1:B10 <= 100`). A população inicial inclui
  os valores atuais da planilha e metade dela fica perto deles.
  * Restrições **lineares** nas variáveis (como "soma = 1"), de qualquer
    modelo, são percebidas no começo (um gradiente e uma avaliação) e
    cumpridas por conserto: cada ponto é projetado nelas antes de ir à
    planilha, sem gastar avaliações. As outras restrições seguem as regras
    de Deb (ponto viável ganha do inviável; entre inviáveis, a menor
    violação).
  * Com "refinar com o GRG" marcado: quando a evolução empaca (10 gerações
    sem melhora significativa), ou quando a última busca local rendeu mais
    por segundo que a evolução, roda uma **busca local** curta com o GRG a
    partir do melhor ponto (10 iterações, dobrando enquanto render mais que
    a evolução). O ponto achado volta para a população. É o que faz o
    evolutivo andar em objetivos de "crista estreita", como o da carteira,
    em que a evolução sozinha empaca.
  * **Modelo de liga/desliga** (opção, desmarcada por padrão, desde a
    0.6.3): para custo fixo (`SE(x>0; fixo; 0)`) e faixas (`PROCV`), em que
    uma variável precisa ser **exatamente** zero. Marcada, quando a mutação
    passa de um limite, metade das vezes a variável fica exatamente nele
    (desmarcada, fica no meio do caminho, e um 0 vira 0,0000023, que já
    cobra o frete da primeira faixa); e o conserto das restrições lineares
    mexe primeiro só nas variáveis que não estão num limite (desmarcada, a
    diferença de "soma >= 120" é espalhada por todas, e os fornecedores
    desligados voltam a ser ligados). Em 5 sementes: frete por faixas,
    ótimo em 5 de 5 (desmarcada: 1 de 5); custo fixo, 5 de 5 (0 de 5). Numa
    carteira contínua de 32 fundos (11 livres) ela não ajudou e pode deixar
    o evolutivo mais lento, por isso fica desmarcada; desmarcada, o
    evolutivo faz exatamente o que fazia na 0.6.2.
  * Para pelo tempo máximo, pelas gerações, pela convergência ou quando o
    melhor ponto não melhora pelo "tempo máximo sem melhora". No fim, o GRG
    refina o melhor ponto com as inteiras fixas, sem a partida suave (com
    tempo máximo, a evolução usa até 80% dele e deixa o resto para isso).
* **Multistart do GRG** (opção, desmarcada por padrão, desde a 0.6.4; o
  Excel tem a mesma, com o mesmo nome gravado, `solver_msl`): para modelos
  com mais de um ótimo local, em que o GRG para no primeiro que acha.
  * O GRG roda primeiro do ponto atual (o resultado nunca é pior que sem o
    Multistart). Depois sorteia uma amostra entre os limites (do tamanho da
    população, com a semente aleatória; restrições lineares cumpridas por
    conserto), avaliada num pedido só, e roda o GRG a partir do melhor
    ponto de cada região da amostra (nenhum ponto melhor a menos da
    "distância crítica", a mediana da distância ao 3º vizinho), dos
    melhores para os piores, pulando os que estão perto de onde o GRG já
    partiu ou chegou. Se as regiões acabam antes das partidas pedidas,
    sorteia outra amostra (até 10). Fica o melhor resultado; o relatório
    lista cada partida e quantos ótimos diferentes apareceram.
  * Precisa de limites nas variáveis para sortear. Os que faltam são
    tirados das restrições lineares quando dá (em "soma = 1" com x >= 0,
    cada x fica <= 1); se ainda faltar algum, o GRG roda só do ponto atual
    e o relatório avisa.
  * O tempo máximo vale para todas as partidas juntas; o Parar devolve o
    melhor ponto até ali.
  * Numa carteira de 32 fundos (11 livres, soma 1) com dois ótimos, o GRG
    partindo de pesos iguais para em 1,5913 e o melhor é 1,7406. Com 10
    partidas, o Multistart achou 1,7406 em 1 de 3 sementes (17 s); com 30,
    em 2 de 3 (39 a 42 s): o vale do melhor ótimo é pequeno (cerca de 1 em
    25 partidas sorteadas cai nele). Neste modelo, resolver antes com outro
    objetivo (o R² em AS3) e depois voltar ao original, partindo dali, deu
    1,7406 em 6 s: quando se conhece um objetivo auxiliar assim, é o
    caminho mais rápido.
* **Partida suave do GRG** (opção, desmarcada por padrão; a busca local do
  evolutivo sempre usa): o SLSQP começa supondo curvatura 1 na escala do
  objetivo. Com um objetivo na casa dos milhares, o primeiro passo sai
  enorme e joga fora o ponto de partida (na carteira, partindo de 8159,6, a
  primeira iteração caía para 0,4). Marcada, o objetivo e as restrições são
  multiplicados por um fator calculado pelo gradiente no ponto de partida,
  para o primeiro passo andar no máximo 30% da largura dos limites em cada
  variável, e a tolerância também: o objetivo sobe ao longo do solve. É o
  mesmo efeito de dividir o objetivo por 10.000 na planilha, mas calculado
  sozinho. Quando o primeiro passo já é pequeno, nada muda (na ração: as
  mesmas 12 iterações).
  * Na 0.6.1 só o objetivo era multiplicado, e isso afrouxava o teste de
    convergência: o GRG parava antes do ótimo (8191,459 em vez de 8191,463
    no solve; no evolutivo, até 8183,92). Com o teste certo, partindo dos
    valores iniciais da carteira, a partida suave custa 70 iterações contra
    61 (cerca de 15% a mais de tempo) e, partindo de pontos bons, empata
    (46 × 47, 46 × 48, 42 × 44). Por isso ficou desmarcada por padrão.
  * O teste de ótimo do SLSQP usa a curvatura suposta; com a partida suave
    ela fica "dura" e o GRG pode se dar por satisfeito cedo: no polimento do
    evolutivo ele chegou a "convergir" sem sair de 8153,46. Por isso o
    polimento final do evolutivo não usa a partida suave (do mesmo ponto,
    sem ela: 47 iterações até 8191,4628).
  * Se o GRG parar por tempo ou por iterações, fica o melhor ponto
    visitado, não o último.
* **No fim**, a extensão confere a solução na própria planilha (restrições,
  limites e inteiros, tolerância relativa 1e-6, ou a precisão das opções).
  É essa conferência que define o botão recomendado.
* **Abrir o Python externo** (carregar o SciPy) leva de 0,5 s a alguns
  segundos na primeira vez, mais no Windows logo depois de ligar o
  computador (o antivírus confere cada arquivo do SciPy). Por isso o
  Python começa a abrir assim que a janela do modelo aparece, enquanto você
  define o modelo, e fica aberto para os solves seguintes. O relatório
  mostra separados o tempo para ler o modelo e o tempo para abrir o Python
  (e se ele já estava aberto).
* **Gravar o modelo** (botão Resolver ou Gravar da janela do modelo): no
  Windows, com um gráfico à vista, cada nome gravado na planilha custava
  ~0,1 s (2,7 s na carteira, contra 0,13 s com o gráfico fora da tela).
  Desde a 0.5.1 só são gravados os nomes que mudaram, com a tela, os
  gráficos e a lista de nomes travados; o relatório mostra o tempo e
  quantos nomes mudaram.

* **Nomes definidos no modelo** (desde a 0.8.1): os modelos do Excel que usam
  nomes ("Capacidade" ou "Folha1!Capacidade" no lugar de células, inclusive
  um nome que guarda um número) são lidos como as células do nome.
* **Recálculo no início** (desde a 0.8.1): um `.xlsx` abre com os valores que
  o Excel salvou, e o LibreOffice só recalcula uma célula quando algo muda.
  Algumas funções dão um pouco diferente no LibreOffice (DURATION, por
  exemplo, +0,0005 ano), e o ponto de partida ficava com o valor do Excel
  enquanto o resto do solve via o do LibreOffice. Agora a planilha é
  recalculada inteira uma vez antes do solve (0,01 a 0,02 s na carteira e na
  carteira de 32 fundos).

Funções de suplementos do Excel (como QUADPRODUCT, de um suplemento da
Frontline) não existem no LibreOffice: a célula dá erro e o relatório diz qual.

## Estrutura

```
extensao/
  nlpsolver.py               componente UNO (menu) e macros; só repassa
  Addons.xcu                 item "Solver NLP..." no menu Ferramentas do Calc
  description.xml, META-INF/, descricao/
  pythonpath/nlpsolver_lo/   roda no Python do LibreOffice (só biblioteca padrão)
    modelo.py                lê e grava o modelo (nomes solver_*)
    avaliador.py             a planilha como função y = F(x), com gradiente
    canal.py                 acha o Python externo e conversa com ele
    instalador.py            baixa, confere e instala o Python com SciPy (Windows)
    janela_instalador.py     a pergunta e a janela de progresso da instalação
    sessao.py                um solve completo, conferência e relatório
    formulas.py              lê as fórmulas do modelo no formato do Excel (para o tradutor)
    janela.py                a janela do solve (progresso, pausa, manter/restaurar/continuar)
    editor.py                a janela do modelo e a das opções
  externo/nlpsolver_scipy.py roda no Python do usuário, com NumPy e SciPy
  externo/tradutor.py        traduz as fórmulas para NumPy (o mesmo do Solver NLP do ONLYOFFICE)
```

## Protocolo

Uma mensagem JSON por linha, por stdin/stdout do programa externo:

| Quem fala | Mensagem | Resposta |
|---|---|---|
| externo | `{"cmd":"ola","ok":true,"scipy":"…"}` ao iniciar | — |
| extensão | `{"cmd":"resolver","modelo":{…},"opcoes":{…},"planilha":{…}}` | — |
| externo | `{"cmd":"aval","x":[…]}` | `{"ok":true,"y":[…]}` |
| externo | `{"cmd":"grad","x":[…],"h":[…]}` | `{"ok":true,"y":[…],"dy":[[…],…]}` |
| externo | `{"cmd":"progresso","iter":k,"f":…,"x":[…]}` | `{"ok":true,"parar":false}` |
| — | depois do **Encerrar**, o próximo pedido de qualquer tipo | `{"ok":false,"parar":true}` (uma vez só) |
| — | depois de uma pausa (**Parar** e **Continuar**), a resposta seguinte | traz também `"pausado": segundos`, que o externo desconta do tempo máximo |
| externo | `{"cmd":"fim","status":…,"x":[…],"traducao":{…},"y":[…],…}` | `{"ok":true}` |
| extensão | `{"cmd":"sair"}` | — |

`x` são as células variáveis e `y` as células que o modelo precisa ler
(objetivo primeiro, depois o que as restrições usam). Cada restrição vira
linhas `a REL b`, onde `a` e `b` são `["x", j]`, `["y", k]` ou
`["c", constante]`. O processo externo fica vivo entre um solve e outro.

`"planilha"` (desde a 0.8.0; `null` se a leitura não deu) traz as folhas lidas
(`{"folhas": {nome: {"end", "formulas", "valores"}}, "definidos": […]}`, as
fórmulas no formato do Excel), os endereços das variáveis e das saídas e
`"y0"`, as saídas no ponto inicial. Com ela, o externo traduz e confere. O
`"fim"` traz `"traducao"` (o modo, `"traduzido"` ou `"planilha"`, o motivo,
contagens e tempos) e `"y"`, as saídas na solução pela tradução.

O Parar responde o próximo pedido com `"parar": true`. O programa externo
então encerra o método e fica com o último ponto aceito. Depois disso a
extensão volta a responder normalmente, para o externo poder avaliar esse
ponto. Se o externo ficar 15 s sem pedir nada depois do Parar (por exemplo,
no meio de um problema inteiro grande no HiGHS), ele é encerrado.

A janela é um diálogo modal, e o solve roda dentro dele, na thread
principal do LibreOffice. Um `AsyncCallback` dispara o trabalho logo que o
diálogo abre. Até 10 vezes por segundo, o solve chama
`processEventsToIdle()`, que redesenha a janela e atende os cliques. O
`reschedule()` (o "DoEvents" do Basic) não redesenha a janela no Linux, por
isso fica só de reserva.

A janela pode gastar no máximo uns 5% do tempo do solve: se uma
atualização levou `d` segundos, a próxima só vem depois de
`max(0,1 s; d / 0,05)`. O relatório mostra quanto a janela custou (linha
"Janela:").

Durante o solve, o modelo de cada gráfico da planilha fica travado
(`lockControllers`). Sem isso, cada atualização da janela redesenhava os
gráficos que dependem das variáveis. Na carteira, com dois gráficos de
10 mil pontos, isso custava 0,3 a 0,4 s por atualização e deixava o solve
várias vezes mais lento.

## Testes

* `python testes/test_externo.py`: o programa externo e o protocolo contra
  uma "planilha falsa" em Python, sem LibreOffice (LP, inteiro, inviável,
  ilimitado, Rosenbrock com restrição, razão com soma 1, valor desejado,
  modelo dito linear que não é, célula com erro, o Parar: entre
  iterações, no meio do gradiente, no linear, por tempo máximo e com o
  externo mudo; a pausa fora do tempo máximo; e o Evolutivo: função com
  degraus, inteiras num modelo não linear, igualdade com polimento, falta
  de limites, Parar; o Multistart; a tradução das fórmulas: resolve pela
  tradução, tradução que não bate e fórmula não lida voltam à planilha;
  inteiras no GRG (branch and bound, não convexo, modelo linear marcado
  como GRG), restrição que não depende das variáveis; e "todos
  diferentes": quadrado mágico no LP, não linear no GRG e no Evolutivo).
  42 testes.
* `python testes/test_instalador.py`: a instalação automática do Python,
  sem internet (um servidor HTTP local serve pacotes falsos): baixar,
  assinatura errada, arquivo cortado, servidor fora do ar, cancelar,
  descompactar (sem as pastas `tests`), o arquivo `._pth`, nada pela
  metade, a ordem dos candidatos. `NLPSOLVER_TESTE_CMD` (uma lista em JSON)
  faz o `test_externo.py` usar outro Python, por exemplo um que só enxergue
  o NumPy e o SciPy descompactados pelo instalador.
* `python3 ferramentas/rodar_headless.py planilha.ods`: resolve dentro de
  um LibreOffice invisível, com o mesmo código da extensão, e grava o
  relatório ao lado da planilha (ou em `--saida`). Opções: `--metodo`,
  `--escala`, `--passo`, `--max-iter`, `--tempo-max`, `--manter`,
  `--salvar-em`. No Windows, rode com o `python.exe` da pasta `program` do
  LibreOffice.
* `python3 ferramentas/testar_janela.py planilha.ods`: só no Linux. Abre um
  LibreOffice visível numa tela virtual (Xvfb), dispara o menu, tira fotos
  da tela e mexe nas janelas, de verdade com o mouse e o teclado
  (`--clique SEGUNDOS:X,Y`, `--arrastar`, `--digitar`, `--tecla`, precisa
  do `xdotool`) ou por atalhos internos (`--parar-apos`, `--escolha`,
  `--janela` com a escolha na pausa e por rodada, e `--editor` com os passos
  da janela do modelo, inclusive as opções). `--acao definir` abre a
  janela do modelo; `--servico` usa a extensão instalada em vez da cópia
  das macros; `--depois .uno:SolverDialog` abre no fim o Solver do próprio
  LibreOffice (para conferir se ele lê o modelo gravado). Com `--ver
  CELULA`, seleciona a célula antes (para deixar gráficos à vista). No fim
  mostra o modelo gravado e confere o objetivo na planilha.

### Resultados nos casos de referência

| Caso | Onde | Método | Iterações | Avaliações | Tempo | Resultado |
|---|---|---|---|---|---|---|
| Ração | Windows 11, pelo menu | LP (HiGHS) | 7 | 14 | 0,8 s (0,78 s é abrir o Python) | **1,487816**, restrições OK |
| Ração | Linux, linha de comando | LP (HiGHS) | 7 | 14 | 0,4 s | **1,487816** |
| Carteira | Windows 11, pelo menu | SLSQP com `asinh` | 59 | 11.712 | **60 s** (56 s de planilha) | **8191,46**, restrições OK, 38 ativos |
| Carteira | Linux, linha de comando | SLSQP com `asinh` | 61 | 11.912 | 75 s | **8191,46** |
| Carteira | Linux, **com a janela** (tela virtual) | SLSQP com `asinh` | 61 | 11.912 | **59 s** | **8191,46**, mantida |
| Carteira | Windows 11, com a janela, **sem os gráficos** (0.3.0) | SLSQP com `asinh` | 69 | 13.891 | 102 s | **8191,46**, mantida |
| Carteira | Linux, com a janela e os **gráficos à vista** (0.3.1) | SLSQP com `asinh` | 61 | 11.912 | **53 s** | **8191,46**, mantida; janela: 487 atualizações, 0,14 s no total |
| Carteira | Windows 11, com a janela e **os gráficos** (0.3.1), outro ponto inicial | SLSQP com `asinh` | 74 | 14.478 | **75 s** (72 s de planilha) | **8191,46**, mantida; janela: 663 atualizações, 0,37 s no total |
| Ração | Windows 11, modelo montado na **janela do modelo** (0.4.0), método GRG | SLSQP com `asinh` | 12 | 148 | 0,8 s (0,7 s é abrir o Python) | **1,487816**, restrições OK |
| Carteira | Windows 11, pela **janela do modelo** (0.4.0), partindo de 3937,92 | SLSQP com `asinh` | 61 | 11.904 | **65 s** (56 s de planilha) | **8191,46**, mantida |
| Carteira | Linux, com a janela, **0.4.0 × 0.5.0** na mesma máquina, sem pausa | SLSQP com `asinh` | 61 | 11.912 | 0.4.0: 61,1 s e 60,9 s; 0.5.0: 61,4 s | **8191,46** nas duas: a 0.5.0 não ficou mais lenta |
| Carteira | Linux, 0.5.0, **pausa** aos 6 s e **Continuar** | SLSQP com `asinh` | 61 | 11.912 | 67 s (fora os 4 s de pausa) | **8191,46**: a pausa não muda o caminho do método |
| Ração | Linux, 0.5.0, **Evolutivo** (população 100, semente 7, tempo máximo 30 s) | evolução diferencial + SLSQP | 850 gerações + 17 | 94.165 | 24 s | **1,4878155** (o LP dá 1,487816) |
| Carteira | Windows 11, pela janela do modelo (0.5.0), gráfico fora da tela, partindo de 3937,92 | SLSQP com `asinh` | 61 | 11.904 | **59,6 s** (57,2 s de planilha); até começar: 0,16 s (o Python abriu com a janela do modelo) | **8191,46**, mantida |
| Carteira | Windows 11, 0.5.0, **gráfico à vista**, partindo do ótimo | SLSQP com `asinh` | 1 | 204 | 1,0 s, mas **gravar o modelo levou 2,7 s** (0,13 s com o gráfico fora da tela) | 8191,46 |
| Carteira | Windows 11, **0.5.1**, gráfico à vista, **4 pausas** com Continuar (11 s) | SLSQP com `asinh` | 61 | 11.904 | **63 s** (59,8 s de planilha), fora as pausas; gravar o modelo: **0,12 s** (53 nomes) | **8191,46**: mesmo caminho que sem pausa |
| Carteira | Windows 11, 0.5.0, **Evolutivo** (pelo log do externo) | evolução diferencial + SLSQP | 27 gerações + 58 | — | 31 s de evolutivo (30 s sem melhora) + polimento | **8191,46** |
| Carteira | Linux, **0.5.2**, Evolutivo, tempo máximo 40 s, sem polimento | evolução diferencial do SciPy | 29 gerações | — | 40 s | **3937,92**: não sai do ponto inicial (crista estreita) |
| Carteira | Linux, 0.6.0, **Evolutivo**, padrões, semente 7, sem tempo máximo | evolução própria + 3 buscas locais (10, 20 e 38 iter.) + SLSQP | 61 gerações + 69 | 20.364 | **131 s** (8191,46 aos ~100 s; depois, 30 s sem melhora) | **8191,46**: 5042 → 7845 → 8184,6 → 8191,46 |
| Carteira | Linux, 0.6.0, Evolutivo, semente 7, **tempo máximo 100 s** | evolução própria + 3 buscas locais + SLSQP | 31 gerações + 64 | — | 100 s | **8190,54** (cortado pelo tempo) |
| Ração | Linux, 0.6.0, **Evolutivo** (população 100, semente 7, tempo máximo 30 s) | evolução própria + 2 buscas locais + SLSQP | 454 gerações + 17 | — | **19,8 s** (a população convergiu) | **1,4878155**, restrições OK |
| Carteira | Linux, GRG partindo de **8159,59** (ponto bom) | SLSQP com `asinh` | **48** | — | 45,7 s | 8191,46; a **1ª iteração caía para 0,4** |
| Carteira | Linux, 0.6.0, o mesmo com a **partida suave** | SLSQP com `asinh` | **42** | 8.290 | 41,4 s | 8191,46; sobe sempre (3993, 8042, 8047...) |
| Carteira | Linux, 0.6.1, GRG partindo dos valores iniciais, partida suave **marcada × desmarcada** | SLSQP com `asinh` | 61 × 61 | 12.028 × 11.912 | 60,1 s × 60,3 s | 8191,459 × 8191,463 |
| Carteira | **Windows 11, 0.6.1**, GRG com partida suave (fator 0,00215), partindo de 3937,92 | SLSQP com `asinh` | 61 | 12.028 | **59,0 s** (56,8 s de planilha); a 0.5.0 levou 59,6 s do mesmo ponto | **8191,459**, mantida; o objetivo sobe ao longo do solve |
| Carteira | Linux, 0.6.0, com a janela: GRG parado aos 25 s (4181,5) e **Continuar** | SLSQP com `asinh`, partida suave | 43 | — | 25 s + **40,5 s** | **8191,46**, mantida (do zero: 61 iterações, 59 s) |
| Carteira | Windows 11, 0.6.1, **Evolutivo** (relatado) | evolução própria + buscas locais + SLSQP com partida suave | — | — | — | **8183,92**: a busca local e o polimento "convergiram" cedo (teste de convergência afrouxado) |
| Carteira | Linux, SciPy 1.15.3, 0.6.1, Evolutivo, tempo máximo 150 s, sementes 1, 2 e 3 | evolução própria + buscas locais + SLSQP | — | — | 122 s, 126 s | 8191,461; **8191,198** e **8190,671** (polimento "convergiu" em 3 e 7 iterações) |
| Carteira | Linux, 0.6.2 (objetivo **e restrições** escalados), GRG dos valores iniciais, partida suave **marcada × desmarcada**, SciPy 1.15.3 e 1.18 | SLSQP com `asinh` | 70 × 60 e 70 × 61 | 13.801 × 11.708 e 13.801 × 11.912 | 65,0 × 56,7 s e 72,6 × 60,1 s | 8191,4628 em todos |
| Carteira | Linux, 0.6.2, GRG partindo de 8153,46, 8159,59 e 8183,92, partida suave **marcada × desmarcada** | SLSQP com `asinh` | 46 × 47, 46 × 48, 42 × 44 | — | 44,5 × 47,7 s, 47,2 × 50,7 s, 41,5 × 43,7 s | 8191,4628 em todos |
| Carteira | Linux, SciPy 1.15.3, Evolutivo, semente 3: polimento **com × sem** a partida suave | evolução própria + 2 buscas locais + SLSQP | 5 × **47** (polimento) | — | 81 s × 121 s | **8153,46** × **8191,4628** |
| Ração | Linux, **0.6.2**, GRG e Evolutivo (semente 7, tempo máximo 30 s) | SLSQP com `asinh`; evolução própria + 2 buscas locais + SLSQP | 12; 257 gerações + 2 | — | 0,04 s; **10,0 s** (a população convergiu) | **1,487816** nos dois, restrições OK |
| Carteira de 32 fundos (11 livres, soma 1), máx. AS7, partindo de pesos iguais | Linux, 0.6.3, GRG | SLSQP com `asinh` | 5 | 172 | 0,9 s | **1,5913**: ótimo local (o melhor é 1,7406) |
| Carteira de 32 fundos, máx. AS7, Evolutivo, sementes 1 a 5, 10 s sem melhora | Linux, 0.6.2 × liga/desliga marcada × só "encostar no limite" | evolução própria + buscas locais + SLSQP | 21 a 65 gerações | — | 22 a 35 s × 19 a 44 s × 22 a 25 s | 1,7406 em **3 × 2 × 1** de 5 sementes (nas outras, 1,5913) |
| Carteira de 32 fundos, máx. AS3 (R²), Evolutivo, sementes 1 a 5 | Linux, 0.6.2 × liga/desliga marcada × só "encostar no limite" | evolução própria + buscas locais + SLSQP | 21 a 42 gerações | — | média 24,6 s × 25,5 s × 32,1 s | 0,881842 em todas (o GRG dá o mesmo em 3,7 s) |
| Frete por faixas e custo fixo (modelos de teste, 4 e 3 variáveis), sementes 1 a 5 | Linux, 0.6.3, liga/desliga desmarcada × marcada | evolução própria + SLSQP | — | — | 1 a 4 s | frete: ótimo 460 em 1 × **5** de 5; custo fixo: ótimo 480 em 0 × **5** de 5 |
| Carteira de 32 fundos, máx. AS7, pesos iguais | Linux, 0.6.4, GRG × **Multistart** (10 partidas, semente 1) | SLSQP com `asinh` | 5 × 87 | 173 × 3.096 | 0,95 s × 17,3 s | 1,5913 × **1,7406** (achado na partida 4; 2 ótimos diferentes) |
| Carteira de 32 fundos, máx. AS7, Multistart, sementes 2 e 3 (10 partidas) e 2, 3 e 4 (30 partidas) | Linux, 0.6.4 | SLSQP com `asinh` | — | — | 13 a 15 s; 30 a 42 s | 10 partidas: 1,5913 nas duas; 30 partidas: **1,7406** nas sementes 2 e 4, 1,5913 na 3 |
| Carteira de 32 fundos, máx. AS3 (R²), Multistart (10 partidas) | Linux, 0.6.4 | SLSQP com `asinh` | 156 | 5.477 | 33,1 s | 0,8818 (o mesmo do GRG; outro ótimo achado: 0,5884) |
| Carteira de 32 fundos: GRG no AS3, depois GRG no AS7 partindo dali | Linux, 0.6.4 | SLSQP com `asinh` | 17 + 13 | 587 + 427 | 3,4 s + 2,6 s | **1,7406** |
| Ração, Multistart (10 partidas) | Linux, 0.6.4 | SLSQP com `asinh` | — | — | 0,62 s | 1,487816 (1 ótimo; sem o Multistart: 0,04 s) |
| Carteira, GRG, **fórmulas traduzidas × planilha** | Linux, 0.8.0, linha de comando | SLSQP com `asinh` | 59 × 61 | 11.515 pela tradução + 3 na planilha × 11.912 | **4,8 s** × 68 s (leitura das fórmulas 0,21 s; traduzir e conferir 0,4 s) | 8191,4628 nos dois; tradução e planilha diferem 2,2e-13 na solução |
| Carteira, GRG, com a janela | Linux, 0.8.0 | SLSQP com `asinh` | 59 | 11.515 + 3 | **5,2 s** | **8191,46**, mantida |
| Carteira, GRG, **fórmulas traduzidas**, pela janela, partindo de 7553,99 | **Windows 11, 0.8.0** (SciPy 1.15.3), Python já aberto | SLSQP com `asinh` | 52 | 10.130 pela tradução + 3 na planilha | **2,1 s**: ler as fórmulas 0,18 s, traduzir e conferir 0,40 s, avaliar pela tradução 0,17 s (pela planilha, ~4,8 ms cada, seriam ~50 s) | **8191,46**, mantida; tradução e planilha diferem 8,9e-16 na solução |
| Carteira, **Evolutivo**, fórmulas traduzidas, pela janela, partindo de 15,19 | **Windows 11, 0.8.0** (SciPy 1.15.3), Python já aberto | evolução própria + 4 buscas locais (todas melhoraram) + SLSQP | 324 gerações + 1 | 46.416 pela tradução + 3 na planilha | **5,1 s** (avaliar pela tradução 0,80 s; pela planilha seriam ~3,7 min); a população convergiu | **8191,46**, mantida, o mesmo ponto do GRG; tradução e planilha diferem 1,1e-15 |
| Carteira, **Evolutivo**, semente 1, tradução × planilha | Linux, 0.8.0 | evolução própria + 4 buscas locais + SLSQP | 211 × 60 gerações | 37.865 × 21.070 | **8,4 s** × 2 min 21 s | 8191,4628 nos dois |
| Carteira de 32 fundos, GRG, tradução × planilha | Linux, 0.8.0 | SLSQP com `asinh` | 4 | 141 + 3 × 142 | **1,0 s** × 1,2 s (leitura 0,27 s: 3.452 das 10.422 fórmulas) | 1,7406 nos dois |
| Carteira de 32 fundos, máx. AS7, GRG, fórmulas traduzidas (arquivo `.ods`) | **Windows 11, 0.8.0**, pela janela | SLSQP com `asinh` | 6 | 206 pela tradução + 3 na planilha | **0,6 s** (ler 3.452 das 10.422 fórmulas: 0,19 s) | 1,5913 (o ótimo local de sempre) |
| Carteira de 32 fundos, máx. AS7, **Multistart** (10 partidas), fórmulas traduzidas | **Windows 11, 0.8.0**, pela janela | SLSQP com `asinh` | 82 | 2.888 pela tradução + 3 na planilha | **0,7 s** (na 0.6.4, 10 partidas: 13 a 17 s) | **1,7406**, achado na partida 2 (nas outras 9, 1,5913) |
| Carteira de 32 fundos, máx. AS7, **Multistart (50 partidas)**, fórmulas traduzidas | **Windows 11, 0.8.0**, pela janela | SLSQP com `asinh` | 344 | 12.150 pela tradução + 3 na planilha | **1,1 s** (na 0.6.4, 30 partidas: 30 a 42 s) | **1,7406**, achado na partida 3 (nas outras 49, 1,5913: o vale do melhor ótimo é pequeno, mas as regiões mais promissoras vão primeiro) |
| Ração, LP, tradução × planilha | Linux, 0.8.0 | LP (HiGHS) | 7 | 13 + 3 × 14 | 0,07 s × 0,01 s (ler 0,03 s, traduzir e conferir 0,03 s): o único caso mais lento, por 0,06 s | 1,487816 |
| Bateria de funções (planilha sintética, 174 fórmulas, 46 pontos) | Linux, LibreOffice 24.2 | tradutor × LibreOffice | — | — | — | **0 diferenças** (fora 12 que o LibreOffice 24.2 não calcula: `XLOOKUP` e `FLOOR` com fator 0) |
| Exemplos públicos de Solver da Frontline (6 pastas: distribuição, finanças, investimentos, produção, compras e escalas; 41 modelos, cada aba com o seu) | Linux, 0.8.0 × **0.8.1**, linha de comando | LP (HiGHS), SLSQP, GRG + branch and bound | — | — | 0,05 a 0,5 s cada | 0.8.0: **15** de 41 (25 paravam nos nomes definidos no lado direito das restrições, 2 deles com inteiras no GRG; o da QUADPRODUCT dava erro interno em vez de dizer qual célula). 0.8.1: **40** de 41, todos pelas fórmulas traduzidas; os 32 lineares dão o mesmo ótimo que o lp_solve do próprio LibreOffice; o de estoque com inteiras dá 3203,25, o melhor de 390.625 pontos inteiros em volta. Fica de fora o que usa QUADPRODUCT (suplemento da Frontline) |
| Pasta de exemplos com 3 abas (valor desejado, quadrado mágico com "todos diferentes", transporte com nomes) | Linux, 0.8.0 × **0.8.1** | SLSQP; LP inteiro; LP | — | — | 0,04 a 0,1 s | 0.8.0: 1 de 3 (e o GRG parava com "Singular matrix"). 0.8.1: **3 de 3**; o quadrado mágico sai 8 3 4 / 1 5 9 / 6 7 2 |
| Exemplos públicos da Frontline (distribuição, finanças e investimentos: 21 modelos) e a pasta de exemplos com 3 abas | **Windows 11, 0.8.1** (SciPy 1.15.3), pela janela | LP (HiGHS), SLSQP, GRG + branch and bound | — | — | 0,01 a 0,32 s cada | **24 de 24** iguais aos do Linux (o de QUADPRODUCT, com o mesmo erro claro). O estoque com inteiras deu 3203,247 com a mesma árvore (87 nós); os que partiram de outro ponto (valor desejado, quadrado mágico) acharam outra solução igualmente válida |
| Carteira (GRG e Evolutivo), carteira de 32 fundos (GRG, Multistart e Evolutivo) e ração | Linux, 0.8.0 × **0.8.1**, intercalados, 2 vezes | — | — | — | o mesmo tempo (diferenças de ±0,3 s, para os dois lados) | os mesmos resultados |

No Windows, a extensão achou sozinha o Python 3.13 com SciPy 1.15 (pelo
`py -3`) e reaproveitou o processo externo num segundo solve. A cópia `.ods`
da carteira estava salva com o motor linear marcado. A extensão percebeu na
conferência de linearidade que o modelo não é linear e passou sozinha para o
SLSQP.

Na carteira, 95% do tempo é recálculo da planilha (4,8 ms por avaliação no
Windows). Cada iteração do SLSQP precisa de um gradiente, que custa 196
avaliações (uma por variável).

Com os gráficos travados, atualizar a janela quase não custa nada (no
Linux, 3 ms a mais lenta). No Linux, o solve com a janela foi até mais
rápido do que pela linha de comando, porque roda na thread principal do
LibreOffice, como no menu.

Na versão 0.3.0 os gráficos não eram travados. No Windows, com os gráficos
da carteira na planilha, o solve fez só 695 avaliações em 5 minutos
(0,43 s cada) e os números da janela quase não mudavam. Sem os gráficos levou 102 s. O
mesmo efeito apareceu no Linux com os gráficos à vista (`testar_janela.py
--ver HE10`): 0,3 s por atualização. Com a trava, 53 s no Linux e, no
Windows, 4,9 ms por avaliação, o mesmo custo de sem a janela (Fase 2).

No Windows (LibreOffice 26.8), a ração com o modelo montado na janela do
modelo e a carteira resolvida pelo botão Resolver dessa janela chegaram aos
mesmos ótimos. A ração ficou com o método GRG; o SLSQP achou o mesmo ponto
que o HiGHS em 12 iterações.

Testes da janela do modelo no Linux (LibreOffice 24.2), com cliques e
digitação de verdade: numa cópia da ração sem modelo nenhum, o modelo
inteiro foi montado pela janela (variáveis e um lado direito escolhidos
arrastando o mouse na planilha), e o Resolver deu 1,487816. Alterar,
Excluir e os avisos (objetivo com duas células, restrição esquecida nos
campos) funcionaram. O Solver do próprio LibreOffice abriu o modelo gravado
pela janela. Na carteira, abrir a janela e clicar em Resolver deu 8191,46
(56 s). Salvar em `.ods` ou `.xlsx` e abrir de novo mantém o modelo.

Testes da janela do solve no Linux, com cliques de verdade: Parar aos 10 s
interrompeu na hora (iteração 9, objetivo 217,6) e "Restaurar" devolveu o
objetivo original (86,27). "Manter" deixou 8191,46 na planilha. Com uma
planilha sem modelo, a janela explicou o problema e só ofereceu "Fechar".
