# Extensão do Solver NLP

Esta pasta é a extensão de verdade. O arquivo pronto para instalar é
[`dist/solver-nlp.oxt`](../dist/solver-nlp.oxt), gerado por
`python construir_oxt.py`.

A extensão resolve o modelo que já está **salvo na planilha** (definido pelo
Solver do LibreOffice ou do Excel). A janela para definir o modelo
(objetivo, variáveis, restrições) é a próxima parte da Fase 3.

## Como instalar e usar (Windows)

1. Precisa de um Python com SciPy no computador (o mesmo da Fase 1 serve).
   Se ainda não tiver: instale o Python do python.org e rode
   `py -m pip install scipy`.
2. No LibreOffice: **Ferramentas → Gerenciador de extensões → Adicionar** e
   escolha `solver-nlp.oxt`. Feche e abra o LibreOffice.
3. Abra a planilha e use o menu **Solver NLP**:
   * **Resolver o modelo salvo**: abre a janela do solve (veja abaixo).
   * **Mostrar o modelo salvo**: só mostra como o modelo foi entendido
     (objetivo, variáveis, restrições).
4. O relatório completo fica em `%TEMP%\nlpsolver\solve_<nome da planilha>.txt`
   (e um `.json` com os números). O que o Python externo escreve de
   diagnóstico fica em `%TEMP%\nlpsolver\externo_stderr.log`.

### A janela do solve

* **Durante o solve**, a janela mostra a etapa, o objetivo inicial, a
  iteração, o objetivo atual, quantas vezes a planilha foi avaliada e o
  tempo. A planilha atrás dela fica congelada de propósito, porque assim o
  solve é bem mais rápido.
* **Parar** interrompe o solve no meio (até no meio de um gradiente) e fica
  com o último ponto que o método aceitou.
* **No fim**, a planilha passa a mostrar o ponto encontrado e a janela
  mostra o resumo. Você escolhe:
  * **Manter a solução**: os valores ficam na planilha;
  * **Restaurar os valores originais**: tudo volta como estava antes.

  O botão já selecionado é o recomendado. É "Manter" quando o ponto cumpre
  as restrições e não piora o objetivo; nos outros casos é "Restaurar".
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
  limites e inteiros, tolerância relativa 1e-6). É essa conferência que
  define o botão recomendado.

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
    janela.py                a janela do solve (progresso, Parar, manter/restaurar)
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
| — | depois do **Parar**, o próximo pedido de qualquer tipo | `{"ok":false,"parar":true}` (uma vez só) |
| externo | `{"cmd":"fim","status":…,"x":[…],…}` | `{"ok":true}` |
| extensão | `{"cmd":"sair"}` | — |

`x` são as células variáveis e `y` as células que o modelo precisa ler
(objetivo primeiro, depois o que as restrições usam). Cada restrição vira
linhas `a REL b`, onde `a` e `b` são `["x", j]`, `["y", k]` ou
`["c", constante]`. O processo externo fica vivo entre um solve e outro.

O Parar responde o próximo pedido com `"parar": true`. O programa externo
então encerra o método e fica com o último ponto aceito. Depois disso a
extensão volta a responder normalmente, para o externo poder avaliar esse
ponto. Se o externo ficar 15 s sem pedir nada depois do Parar (por exemplo,
no meio de um problema inteiro grande no HiGHS), ele é encerrado.

A janela é um diálogo modal, e o solve roda dentro dele, na thread
principal do LibreOffice. Um `AsyncCallback` dispara o trabalho logo que o
diálogo abre. Umas 10 vezes por segundo, o solve chama
`processEventsToIdle()`, que redesenha a janela e atende os cliques. O
`reschedule()` (o "DoEvents" do Basic) não redesenha a janela, por isso
fica só de reserva.

## Testes

* `python testes/test_externo.py`: o programa externo e o protocolo contra
  uma "planilha falsa" em Python, sem LibreOffice (LP, inteiro, inviável,
  ilimitado, Rosenbrock com restrição, razão com soma 1, valor desejado,
  modelo dito linear que não é, célula com erro, e o Parar: entre
  iterações, no meio do gradiente, no linear, por tempo máximo e com o
  externo mudo). 20 testes.
* `python3 ferramentas/rodar_headless.py planilha.ods`: resolve dentro de
  um LibreOffice invisível, com o mesmo código da extensão, e grava o
  relatório ao lado da planilha (ou em `--saida`). Opções: `--metodo`,
  `--escala`, `--passo`, `--max-iter`, `--tempo-max`, `--manter`,
  `--salvar-em`. No Windows, rode com o `python.exe` da pasta `program` do
  LibreOffice.
* `python3 ferramentas/testar_janela.py planilha.ods`: só no Linux. Abre um
  LibreOffice visível numa tela virtual (Xvfb), dispara o menu, tira fotos
  da tela e clica nos botões, de verdade com o mouse (`--clique
  SEGUNDOS:X,Y`, precisa do `xdotool`) ou por atalhos internos
  (`--parar-apos`, `--escolha`). No fim confere o objetivo na planilha.

### Resultados nos casos de referência

| Caso | Onde | Método | Iterações | Avaliações | Tempo | Resultado |
|---|---|---|---|---|---|---|
| Ração | Windows 11, pelo menu | LP (HiGHS) | 7 | 14 | 0,8 s (0,78 s é abrir o Python) | **1,487816**, restrições OK |
| Ração | Linux, linha de comando | LP (HiGHS) | 7 | 14 | 0,4 s | **1,487816** |
| Carteira | Windows 11, pelo menu | SLSQP com `asinh` | 59 | 11.712 | **60 s** (56 s de planilha) | **8191,46**, restrições OK, 38 ativos |
| Carteira | Linux, linha de comando | SLSQP com `asinh` | 61 | 11.912 | 75 s | **8191,46** |
| Carteira | Linux, **com a janela** (tela virtual) | SLSQP com `asinh` | 61 | 11.912 | **59 s** | **8191,46**, mantida |

No Windows, a extensão achou sozinha o Python 3.13 com SciPy 1.15 (pelo
`py -3`) e reaproveitou o processo externo num segundo solve. A cópia `.ods`
da carteira estava salva com o motor linear marcado. A extensão percebeu na
conferência de linearidade que o modelo não é linear e passou sozinha para o
SLSQP.

Na carteira, 95% do tempo é recálculo da planilha (4,8 ms por avaliação no
Windows). Cada iteração do SLSQP precisa de um gradiente, que custa 196
avaliações (uma por variável).

Atualizar a janela 10 vezes por segundo não custou nada. No Linux, o solve
com a janela foi até mais rápido do que pela linha de comando, porque roda
na thread principal do LibreOffice, como no menu.

Testes da janela no Linux, com cliques de verdade: Parar aos 10 s
interrompeu na hora (iteração 9, objetivo 217,6) e "Restaurar" devolveu o
objetivo original (86,27). "Manter" deixou 8191,46 na planilha. Com uma
planilha sem modelo, a janela explicou o problema e só ofereceu "Fechar".
