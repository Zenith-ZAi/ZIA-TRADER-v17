# ENGINEERING_B6_MODEL_VALIDATION_REPORT

Data: 2026-12-10 (UTC) · Sandbox Manus · sem commit/push/deploy.
Fonte: `docs/evidence/b6_real_market_training.json` (execução completa
BTCUSDT+ETHUSDT, 8 épocas, seed 42). Dataset B1 certificado; nenhum dado
sintético foi usado nesta validação.

## 1. Protocolo

| Item | Valor |
| --- | --- |
| Símbolos | BTCUSDT, ETHUSDT |
| Timeframe | 1h |
| Período | 2022-01-01T00:00Z → 2025-11-30T23:00Z |
| Barras por símbolo | 34.319 (34.320 esperadas; 1 gap) |
| Cobertura | 0,999971 |
| Features | 10 features causais, schema `ohlcv_features_v2` |
| Sequência | 30 barras |
| Horizonte do alvo | 3 barras |
| Split | 60% treino / 20% validação / 20% teste, cronológico |
| Purge/embargo | 3 barras nas duas fronteiras |
| Amostras de sequência | 34.254 por símbolo |
| Amostras treino/val/teste | 20.549 / 6.848 / 6.851 |
| Custo por trade | 15 bps |
| Épocas | 8 |
| Seed | 42 |
| Transformer | d_model=32, 4 heads, 1 camada |
| LSTM | hidden=64, 1 camada |
| Ensemble | Random Forest + XGBoost, mesmas features/labels |
| Device | CPU, threads=1, `torch.use_deterministic_algorithms` |

O scaler é ajustado **somente** no bloco de treino. A validação e o teste usam a
média/desvio do treino; o alvo é desescalado antes do cálculo de retorno. Cada
modelo neural rejeitado tem `scaler_version` registrado (`scaler-2e5867623177d7cb`
para BTC; `scaler-295b2db5f6d5c3fd` para ETH). O Ensemble usa
`scaler_version=not_applicable` porque as árvores não dependem de padronização.

## 2. Gates aplicados

Um modelo só seria `production_eligible=true` e promovido se **todos** os itens
fossem verdadeiros em validação **e** teste:

1. MSE melhor que o preditor trivial (`mse_better_than_zero`).
2. Acurácia direcional ≥ 0,52.
3. Retorno líquido somado > 0 após 15 bps.
4. Sem overfitting: gap direcional treino-teste ≤ 0,20 e razão MSE ≤ 3,0 nos
   neurais; gap validação-teste ≤ 0,20 no Ensemble.
5. Proveniência de mercado real certificada, manifesto e scaler versionados.

O Ensemble registra separadamente `out_of_sample_overfit` (gate) e
`memorization_warning` (diagnóstico treino-validação). A memorização de árvores
não é usada sozinha para aprovar ou reprovar; a generalização OOS é o gate.

## 3. Métricas reais — BTCUSDT

| Modelo | Split | Acurácia direcional | MSE | Retorno líquido | Decisão |
| --- | --- | ---: | ---: | ---: | --- |
| Transformer | treino | 0,5130 | 0,00010064 | −13,0524 | — |
| Transformer | validação | 0,5171 | 0,00008435 | −6,0397 | rejeitado |
| Transformer | teste | 0,5107 | 0,00006324 | −7,0257 | rejeitado |
| LSTM | treino | 0,5319 | 0,00009281 | +5,4977 | — |
| LSTM | validação | 0,5042 | 0,00008686 | −3,9730 | rejeitado |
| LSTM | teste | 0,4919 | 0,00006531 | −5,3013 | rejeitado |
| Ensemble | treino | 0,9002 (dir.) / 0,9932 (acc.) | n/a | +99,9620 | — |
| Ensemble | validação | 0,4159 (dir.) / 0,4486 (acc.) | n/a | −9,1062 | rejeitado |
| Ensemble | teste | 0,4002 (dir.) / 0,4366 (acc.) | n/a | −9,4439 | rejeitado |

Overfitting neural: Transformer gap 0,0023 e razão MSE 0,838; LSTM gap 0,0400 e
razão 0,936; ambos abaixo dos limites. Ensemble: gap validação-teste 0,0120
(sem overfit OOS), mas gap treino-validação 0,5445 — **memorização severa**,
registrada como alerta. Apesar disso, o Ensemble foi reprovado por acurácia
OOS < 0,52 e retorno negativo.

## 4. Métricas reais — ETHUSDT

| Modelo | Split | Acurácia direcional | MSE | Retorno líquido | Decisão |
| --- | --- | ---: | ---: | ---: | --- |
| Transformer | treino | 0,5094 | 0,00015516 | −14,1122 | — |
| Transformer | validação | 0,5012 | 0,00015217 | −8,2927 | rejeitado |
| Transformer | teste | 0,4998 | 0,00018130 | −8,2695 | rejeitado |
| LSTM | treino | 0,5324 | 0,00014104 | +12,3830 | — |
| LSTM | validação | 0,5098 | 0,00016117 | −6,4946 | rejeitado |
| LSTM | teste | 0,4818 | 0,00019980 | −11,3789 | rejeitado |
| Ensemble | treino | 0,9187 (dir.) / 0,9936 (acc.) | n/a | +132,6486 | — |
| Ensemble | validação | 0,4315 (dir.) / 0,4584 (acc.) | n/a | −10,3781 | rejeitado |
| Ensemble | teste | 0,4554 (dir.) / 0,4798 (acc.) | n/a | −10,2340 | rejeitado |

Overfitting neural: Transformer gap 0,0096 e razão MSE 1,168; LSTM gap 0,0506 e
razão 1,417; ambos abaixo dos limites. Ensemble: gap validação-teste 0,0214
(sem overfit OOS), mas gap treino-validação 0,5352 — **memorização severa**.
Novamente, a reprovação veio de acurácia OOS < 0,52 e retorno negativo.

## 5. Decisão por modelo

| Modelo | BTCUSDT | ETHUSDT | `production_eligible` | Runtime |
| --- | --- | --- | --- | --- |
| Transformer | REJECTED | REJECTED | false | Não promovido |
| LSTM | REJECTED | REJECTED | false | Não promovido |
| Ensemble | REJECTED | REJECTED | false | Não promovido |

Nenhum artefato real foi copiado para `models/`; o registry principal não ganhou
versões B6. Os candidatos ficaram em staging e os artefatos neurais rejeitados
foram descartados pelo pipeline (apenas métricas/hashes ficaram registrados).
O runtime continua com os três artefatos sintéticos da B5, todos
`production_eligible=false`.

## 6. Leitura correta dos resultados

- A acurácia direcional ficou próxima de 0,50, o que é compatível com ruído em
  retornos horários; não há evidência de edge.
- O LSTM teve retorno positivo no **treino** e negativo fora da amostra,
  indicando memorização, mas sem overfit além dos limites configurados.
- O Ensemble aprendeu quase perfeitamente o treino (~99%) e caiu para ~44–48%
  fora da amostra; o diagnóstico novo separa essa memorização do gap OOS.
- O retorno líquido é negativo em todos os testes após 15 bps; aumentar o
  número de trades não resolve ausência de sinal.
- Não foi feita seleção de threshold após ver o teste. O threshold 0,52 e o
  horizonte 3 foram definidos antes da execução; relaxá-los agora seria
  data snooping.

## 7. Reprodutibilidade

Configuração fixa (seed 42, threads=1, determinismo PyTorch) e scaler calculado
só no treino. A execução completa foi repetida após a correção do diagnóstico de
overfitting do Ensemble. Resultado da comparação
(`docs/evidence/b6_reproducibility.json`):

| Símbolo | Modelo | Hash do artefato | Scaler | Métricas val/teste |
| --- | --- | --- | --- | --- |
| BTCUSDT | Transformer | igual | igual | iguais |
| BTCUSDT | LSTM | igual | igual | iguais |
| ETHUSDT | Transformer | igual | igual | iguais |
| ETHUSDT | LSTM | igual | igual | iguais |
| BTCUSDT | Ensemble | difere | n/a | iguais |
| ETHUSDT | Ensemble | difere | n/a | iguais |

Os hashes neurais idênticos provam que o treino é reprodutível. O hash do
Ensemble difere apenas porque `ensemble_metadata.json` passou a conter os campos
`out_of_sample_overfit`, `memorization_warning` e `criterion`; as métricas de
validação e teste são idênticas. O runtime ativo continua carregando os três
artefatos sintéticos, com `ready=true`, `ensemble_ready=true` e pesos
0,30/0,30/0,40 (`docs/evidence/b6_runtime_check.json`).

## 8. Veredito

`MODEL VALIDATION FAILED` para elegibilidade de produção: **0/6** modelos
passaram. A implementação e a validação são auditáveis, mas não há base para
substituir os artefatos sintéticos nem para habilitar `NEURAL_MODELS_ENABLED`.
O próximo passo correto é B7 no VPS (mais dados/regimes, GPU, walk-forward e
calibração), não promover estes candidatos.
