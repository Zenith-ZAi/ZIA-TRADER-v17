# ENGINEERING B7 — MODEL EXPERIMENTS

Data: 2026-12-11 · Sandbox Manus · CPU · sem promoção · sem commit.

## 1. Base herdada da B6

A B6 executou o protocolo completo em BTCUSDT e ETHUSDT, com 8 épocas, seed 42,
split cronológico 60/20/20, purge/embargo de 3 barras, sequência de 30 barras,
horizonte de 3 barras, 10 features causais e custo de 15 bps. O scaler foi
ajustado apenas no treino. Os gates exigiam MSE melhor que o preditor trivial,
acurácia direcional ≥ 0,52, retorno líquido positivo e ausência de overfitting.

Resultado B6: **0/6 modelos qualificados**.

| Símbolo | Modelo | Acurácia direcional teste | Retorno líquido teste | Decisão |
| --- | --- | ---: | ---: | --- |
| BTCUSDT | Transformer | 0,5107 | −7,0257 | REJECTED |
| BTCUSDT | LSTM | 0,4919 | −5,3013 | REJECTED |
| BTCUSDT | Ensemble | 0,4002 (dir.) / 0,4366 (acc.) | −9,4439 | REJECTED |
| ETHUSDT | Transformer | 0,4998 | −8,2695 | REJECTED |
| ETHUSDT | LSTM | 0,4818 | −11,3789 | REJECTED |
| ETHUSDT | Ensemble | 0,4554 (dir.) / 0,4798 (acc.) | −10,2340 | REJECTED |

O Ensemble aprendeu cerca de 99% do treino e caiu para 44–48% fora da amostra,
sinal claro de memorização. O LSTM teve retorno positivo no treino e negativo
no teste. Nenhum artefato real foi copiado para `models/`; o runtime continuou
com os três artefatos sintéticos da B5, todos `production_eligible=false`.

## 2. Objetivo do experimento B7

A B7 não tentou “salvar” os modelos reprovados nem relaxar gates. O objetivo foi
executar um experimento **limitado e auditável** para confirmar que o pipeline
de treino real continua funcional no Sandbox, registrar a direção dos erros e
preparar o protocolo multi-fold do VPS.

Restrições: CPU, 2 épocas, BTCUSDT, seed 42, sem promoção, candidatos em
`/tmp/b7_candidates`, staging em `/tmp/b7_staging.db` e target em
`/tmp/b7_target.db`. O experimento não é comparável em duração à B6; ele testa
o caminho de engenharia, não a hipótese econômica completa.

## 3. Protocolo efetivo

| Item | Valor |
| --- | --- |
| Símbolo | BTCUSDT |
| Fonte | Binance Spot monthly klines, dataset B1 certificado |
| Timeframe | 1h |
| Período | 2022-01-01T00:00Z → 2025-11-30T23:00Z |
| Barras | 34.319 (34.320 esperadas; 1 gap) |
| Cobertura | 0,9999708625 |
| Hash canônico | `ea0a3382086f8fba...a6a10766` |
| Amostras de sequência | 34.254 |
| Sequência | 30 barras |
| Split | 20.549 treino / 6.848 validação / 6.851 teste |
| Épocas | 2 |
| Seed | 42 |
| Custo | 15 bps |
| Device | CPU, threads=1, determinismo PyTorch |
| Promoção | desabilitada; nenhum artefato promovido |

O scaler registrado foi `scaler-2e5867623177d7cb`. O Transformer e o LSTM
usaram o mesmo pipeline neural da B6; o Ensemble usou Random Forest + XGBoost
com as mesmas features/labels e split.

## 4. Resultados

### 4.1 Transformer

| Split | MSE | MSE vs zero | Acurácia direcional | Cobertura | Retorno líquido | Sharpe proxy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Treino | 0,00010125 | pior | 0,4954 | 0,6797 | −19,0335 | −13,7496 |
| Validação | 0,00008474 | pior | 0,4857 | 0,6777 | −7,9087 | −18,6148 |
| Teste | 0,00006302 | pior | **0,4845** | 0,6592 | **−6,5145** | −16,8066 |

Decisão: `REJECTED`. Overfitting não foi o critério de reprovação (gap
direcional 0,0110; razão MSE 0,837); o modelo simplesmente não superou o
preditor trivial e perdeu dinheiro após custos.

### 4.2 LSTM

| Split | MSE | MSE vs zero | Acurácia direcional | Cobertura | Retorno líquido | Sharpe proxy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Treino | 0,00010041 | melhor | 0,5018 | 0,3708 | −5,6295 | −6,0769 |
| Validação | 0,00008408 | melhor | 0,4985 | 0,3779 | −3,5270 | −12,6990 |
| Teste | 0,00006284 | pior | **0,4907** | 0,3754 | **−4,1031** | −17,0301 |

Decisão: `REJECTED`. O MSE de validação foi marginalmente melhor que zero, mas
isso não se sustentou no teste e a acurácia direcional ficou abaixo de 0,52. O
gap direcional foi 0,0111 e a razão MSE 0,837, sem overfit pelo gate.

### 4.3 Ensemble

| Split | Acurácia | Acurácia direcional | BUY/SELL/HOLD | Retorno líquido | Profit factor |
| --- | ---: | ---: | --- | ---: | ---: |
| Treino | 0,9932 | 0,9002 | 8.744 / 8.408 / 3.414 | +99,9620 | 169,12 |
| Validação | 0,4486 | 0,4159 | 3.477 / 3.173 / 204 | −9,1062 | 0,643 |
| Teste | **0,4366** | **0,4002** | 3.508 / 2.991 / 358 | **−9,4439** | 0,579 |

Decisão: `REJECTED`. O diagnóstico separou `out_of_sample_overfit=false`
(gap validação-teste 0,0120) de `memorization_warning=true` (gap
treino-validação 0,5445). A memorização severa e a queda OOS confirmam que o
modelo não generaliza; o gate de acurácia e retorno já era suficiente para
rejeitá-lo.

## 5. Diagnóstico

1. **Acurácia próxima de 0,50**: retornos horários são ruidosos; os modelos não
   encontraram sinal direcional consistente.
2. **Retorno negativo após 15 bps**: mesmo sinais levemente positivos seriam
   consumidos por custos; não há evidência de edge líquido.
3. **Ensemble memoriza**: árvores ajustam o treino quase perfeitamente; a queda
   para ~44% no teste mostra que a capacidade não se traduz em generalização.
4. **Duas épocas são insuficientes para concluir sobre capacidade neural**: o
   experimento B7 é de engenharia; a B6, com 8 épocas, já havia reprovado os
   mesmos modelos. Reduzir épocas não foi usado como desculpa para promover.
5. **Features e horizonte**: as 10 features causais e o horizonte de 3 barras
   podem não capturar o regime; isso é hipótese para pesquisa no VPS, não
   autorização para relaxar gates.
6. **Sem data snooping**: threshold, horizonte e custo foram definidos antes da
   execução; nenhum ajuste foi feito após ver o teste.

## 6. Decisão e promoção

| Modelo | Decisão | `production_eligible` | Runtime |
| --- | --- | --- | --- |
| Transformer | REJECTED | false | Não promovido |
| LSTM | REJECTED | false | Não promovido |
| Ensemble | REJECTED | false | Não promovido |

O veredito do experimento é `PARTIALLY_COMPLETED`: o pipeline executou e
produziu métricas, mas nenhum modelo passou. Nenhum artefato B7 foi promovido;
os três artefatos sintéticos da B5 continuam ativos e `NEURAL_MODELS_ENABLED`
permanece `false`.

## 7. Protocolo recomendado para o VPS

1. Walk-forward multi-fold, com janelas de treino/validação/teste rolantes e
   purge/embargo por horizonte.
2. Múltiplos símbolos e regimes (tendência, lateral, alta volatilidade), sem
   misturar períodos futuros.
3. GPU para aumentar épocas e busca controlada de arquitetura, mantendo seed e
   orçamento de experimentos.
4. Calibração de probabilidade e análise de confiança por regime.
5. Labels e custos realistas: taxas, slippage, funding quando aplicável.
6. Critérios de promoção pré-registrados; nenhum gate relaxado após o teste.
7. Registry versionado com scaler, hash do dataset, hash do artefato e métricas.
8. Só promover após validação OOS consistente em múltiplas janelas; caso
   contrário, manter HOLD fail-closed.

## 8. Veredito

**Nenhum modelo B7 é elegível para produção.** O experimento confirma que o
Sandbox executa o pipeline real, mas também confirma o resultado da B6: não há
edge demonstrável. A decisão correta é preparar o treino multi-fold no VPS, não
promover candidatos reprovados.
