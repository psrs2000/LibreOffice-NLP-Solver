# Extensão do Solver NLP (Fase 2: solver sem janela)

Esta pasta é a extensão de verdade. O arquivo pronto para instalar é
[`dist/solver-nlp.oxt`](../dist/solver-nlp.oxt), gerado por
`python construir_oxt.py`.

Nesta fase ainda não há a janela do solver: a extensão resolve o modelo que
já está **salvo na planilha** (definido pelo Solver do LibreOffice ou do
Excel).

## Como instalar e usar (Windows)

1. Precisa de um Python com SciPy no computador (o mesmo da Fase 1 serve).
   Se ainda não tiver: instale o Python do python.org e rode
   `py -m pip install scipy`.
2. No LibreOffice: **Ferramentas → Gerenciador de extensões → Adicionar** e
   escolha `solver-nlp.oxt`. Feche e abra o LibreOffice.
3. Abra a planilha e use o menu **Solver NLP**:
   * **Resolver o modelo salvo**: resolve e mostra o resultado. Se a solução
     cumpre as restrições e não piora o objetivo, ela fica na planilha; se
     não, os valores originais voltam.
   * **Mostrar o modelo salvo**: só mostra como o modelo foi entendido
     (objetivo, variáveis, restrições).
4. O relatório completo fica em `%TEMP%\nlpsolver\solve_<nome da planilha>.txt`
   (e um `.json` com os números). O que o Python externo escreve de
   diagnóstico fica em `%TEMP%\nlpsolver\externo_stderr.log`.

Durante o solve o LibreOffice fica travado (a tela é bloqueada de
propósito, porque é bem mais rápido assim). A janela com progresso e botão
**Parar** vem na Fase 3.

Se o Python certo não for encontrado sozinho, defina a variável de ambiente
`NLPSOLVER_PYTHON` com o caminho do `python.exe`. A ordem de busca é:
`NLPSOLVER_PYTHON`, `py -3`, `python` no PATH, as pastas padrão do
python.org e do Anaconda/Miniconda.

## Como resolve

* **Modelo linear** (Simplex escolhido no modelo, ou "supor linear"): a
  extensão muda cada variável em 1 e lê a planilha, o que dá os
  coeficientes. Depois confere a linearidade num ponto sorteado e resolve
  com o HiGHS (`scipy.optimize.linprog`), aceitando variáveis inteiras e
  binárias. Se o modelo se diz linear mas não é, cai no método não linear e
  avisa.
* **Modelo não linear**: SLSQP (`scipy.optimize.minimize`) com o gradiente
  por diferença finita calculado na planilha, mudando uma variável por vez
  (passo relativo 1e-6). Primeiro tenta com o objetivo em `asinh`, que
  resolve objetivos de razão muito íngremes (como o da carteira). Se não
  convergir, tenta com o objetivo cru e fica com o melhor ponto viável. No
  fim, variáveis que ficaram a 1e-9 de um limite (restos como 3e-21) são
  encostadas no limite, se isso não piorar nada.
* **No fim**, a extensão confere a solução na própria planilha (restrições,
  limites e inteiros, tolerância relativa 1e-6) antes de decidir se a
  mantém.

Ainda não tem: "todos diferentes", variáveis inteiras no não linear e o
método evolutivo.

## Estrutura

```
extensao/
  nlpsolver.py               componente UNO (menu) e macros; só repassa
  Addons.xcu                 menu "Solver NLP" no Calc
  description.xml, META-INF/, descricao/
  pythonpath/nlpsolver_lo/   roda no Python do LibreOffice (só biblioteca padrão)
    modelo.py                lê o modelo salvo (nomes solver_*)
    avaliador.py             a planilha como função y = F(x), com gradiente
    canal.py                 acha o Python externo e conversa com ele
    sessao.py                um solve completo, conferência e relatório
  externo/nlpsolver_scipy.py roda no Python do usuário, com NumPy e SciPy
```

## Protocolo

Uma mensagem JSON por linha, por stdin/stdout do programa externo:

| Quem fala | Mensagem | Resposta |
|---|---|---|
| externo | `{"cmd":"ola","ok":true,"scipy":"…"}` ao iniciar | — |
| extensão | `{"cmd":"resolver","modelo":{…},"opcoes":{…}}` | — |
| externo | `{"cmd":"aval","x":[…]}` | `{"ok":true,"y":[…]}` |
| externo | `{"cmd":"grad","x":[…],"h":[…]}` | `{"ok":true,"y":[…],"dy":[[…],…]}` |
| externo | `{"cmd":"progresso","iter":k,"f":…}` | `{"ok":true,"parar":false}` |
| externo | `{"cmd":"fim","status":…,"x":[…],…}` | `{"ok":true}` |
| extensão | `{"cmd":"sair"}` | — |

`x` são as células variáveis e `y` as células que o modelo precisa ler
(objetivo primeiro, depois o que as restrições usam). Cada restrição vira
linhas `a REL b`, onde `a` e `b` são `["x", j]`, `["y", k]` ou
`["c", constante]`. O processo externo fica vivo entre um solve e outro.

## Testes

* `python testes/test_externo.py`: o programa externo e o protocolo contra
  uma "planilha falsa" em Python, sem LibreOffice (LP, inteiro, inviável,
  ilimitado, Rosenbrock com restrição, razão com soma 1, valor desejado,
  modelo dito linear que não é, célula com erro). 15 testes.
* `python3 ferramentas/rodar_headless.py planilha.ods`: resolve dentro de
  um LibreOffice invisível, com o mesmo código da extensão, e grava o
  relatório ao lado da planilha (ou em `--saida`). Opções: `--metodo`,
  `--escala`, `--passo`, `--max-iter`, `--tempo-max`, `--manter`,
  `--salvar-em`. No Windows, rode com o `python.exe` da pasta `program` do
  LibreOffice.

### Resultados nos casos de referência

| Caso | Onde | Método | Iterações | Avaliações | Tempo | Resultado |
|---|---|---|---|---|---|---|
| Ração | Windows 11, pelo menu | LP (HiGHS) | 7 | 14 | 0,8 s (0,78 s é abrir o Python) | **1,487816**, restrições OK |
| Ração | Linux, linha de comando | LP (HiGHS) | 7 | 14 | 0,4 s | **1,487816** |
| Carteira | Windows 11, pelo menu | SLSQP com `asinh` | 59 | 11.712 | **60 s** (56 s de planilha) | **8191,46**, restrições OK, 38 ativos |
| Carteira | Linux, linha de comando | SLSQP com `asinh` | 61 | 11.912 | 75 s | **8191,46** |

No Windows, a extensão achou sozinha o Python 3.13 com SciPy 1.15 (pelo
`py -3`) e reaproveitou o processo externo num segundo solve. A cópia `.ods`
da carteira estava salva com o motor linear marcado. A extensão percebeu na
conferência de linearidade que o modelo não é linear e passou sozinha para o
SLSQP.

Na carteira, 95% do tempo é recálculo da planilha (4,8 ms por avaliação no
Windows). Cada iteração do SLSQP precisa de um gradiente, que custa 196
avaliações (uma por variável).
