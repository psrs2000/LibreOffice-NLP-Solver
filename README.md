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

## Ambiente-alvo

* Windows com LibreOffice 25.8.3.1
* Casos de referência: planilha de ração de poedeiras (`.ods`, linear) e
  planilha de carteira de ações (`.xlsx`, não linear, 195 variáveis). As
  planilhas ficam fora do repositório.

## Fases

| Fase | Situação | Conteúdo |
|---|---|---|
| [1](fase1/README.md) | feita (falta medir no Windows) | Medição do custo de recálculo e do canal de texto, antes de construir a janela |
| 2 | próxima | Protocolo de texto e solver sem janela: avaliação, gradiente do lado da extensão, LP por extração de coeficientes, NLP com SciPy |
| 3 | — | Janela do solver e opções |
