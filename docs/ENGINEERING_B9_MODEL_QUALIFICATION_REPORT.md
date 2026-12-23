# ENGINEERING B9 — MODEL QUALIFICATION REPORT

Data: 2026-12-12 (UTC) · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Resultado executivo

| Modelo | BTCUSDT | ETHUSDT | Produção | Runtime |
| --- | --- | --- | --- | --- |
| Transformer | REJECTED | REJECTED | false | Não promovido |
| LSTM | REJECTED | REJECTED | false | Não promovido |
| Ensemble | REJECTED | REJECTED | false | Não promovido |

**0/6 modelos reais qualificados.** Nenhum artefato foi promovido; nenhum
`production_eligible` foi alterado; o runtime permanece com os artefatos
sintéticos da B5, todos inelegíveis para produção.

## 2. Protocolo herdado da B6

| Item | Valor |
| --- | --- |
| Dataset | B1 Binance Spot 1h, BTCUSDT/ETHUSDT, 2022-01 a 2025-11 |
| Barras | 34.319 por símbolo; cobertura 0,999971 |
| Features | 10 causais, `ohlcv_features_v2` |
| Sequência | 30 barras |
| Horizonte | 3 barras |
| Split | 60/20/20 cronológico com purge/embargo 3 |
| Épocas | 8 |
| Seed | 42 |
| Custo | 15 bps por trade |
| Threshold direcional | 0,52 |
| Validação | métricas OOS em validação e teste |

## 3. Gates de qualificação

Um modelo só é promovido se, em **validação e teste**:

1. acurácia direcional ≥ 0,52;
2. retorno líquido somado > 0 após 15 bps;
3. MSE melhor que o preditor trivial (neurais);
4. sem overfitting acima dos limites;
5. proveniência de mercado real, manifesto, scaler e hash válidos;
6. registry ativo com hash correspondente.

A B9 acrescentou uma barreira independente no `activate`: o registry relê as
métricas OOS e recusa candidato sem validação/teste, abaixo do threshold, com
retorno não positivo, MSE pior ou overfitting.

## 4. Métricas B6 — BTCUSDT

| Modelo | Split | Acurácia | MSE | Retorno | Decisão |
| --- | --- | ---: | ---: | ---: | --- |
| Transformer | validação | 0,5171 | 0,00008435 | −6,0397 | rejeitado |
| Transformer | teste | 0,5107 | 0,00006324 | −7,0257 | rejeitado |
| LSTM | validação | 0,5042 | 0,00008686 | −3,9730 | rejeitado |
| LSTM | teste | 0,4919 | 0,00006531 | −5,3013 | rejeitado |
| Ensemble | validação | 0,4159 dir. | n/a | −9,1062 | rejeitado |
| Ensemble | teste | 0,4002 dir. | n/a | −9,4439 | rejeitado |

## 5. Métricas B6 — ETHUSDT

| Modelo | Split | Acurácia | MSE | Retorno | Decisão |
| --- | --- | ---: | ---: | ---: | --- |
| Transformer | validação | 0,5012 | 0,00015217 | −8,2927 | rejeitado |
| Transformer | teste | 0,4998 | 0,00018130 | −8,2695 | rejeitado |
| LSTM | validação | 0,5098 | 0,00016117 | −6,4946 | rejeitado |
| LSTM | teste | 0,4818 | 0,00019980 | −11,3789 | rejeitado |
| Ensemble | validação | 0,4315 dir. | n/a | −10,3781 | rejeitado |
| Ensemble | teste | 0,4554 dir. | n/a | −10,2340 | rejeitado |

## 6. Diagnóstico

- Acurácia próxima de 0,50 indica ausência de edge em retornos horários.
- O LSTM teve retorno positivo no treino e negativo OOS; é memorização, não
  generalização.
- O Ensemble aprendeu ~99% do treino e caiu para ~44–48% OOS; o diagnóstico de
  memorização foi separado do gate de generalização.
- O custo de 15 bps torna sinais fracos negativos mesmo quando a acurácia fica
  levemente acima de 0,50.
- Não houve seleção de threshold após ver o teste; relaxar 0,52 agora seria
  data snooping.

## 7. Decisão

| Pergunta | Resposta |
| --- | --- |
| Algum modelo é elegível para produção? | Não |
| Algum artefato sintético foi promovido? | Não |
| O runtime autoriza autonomia real? | Não; G4 bloqueia |
| O pipeline é auditável e reproduzível? | Sim |
| O próximo passo correto é promover? | Não; é melhorar features/hipótese e validar em VPS com walk-forward |

## 8. Condições para nova tentativa

1. Nova hipótese de feature/regime, não repetição cega do mesmo treino.
2. Validação walk-forward e teste final intocado.
3. Orçamento de GPU/CPU do VPS; o Sandbox permanece limitado a experimentos
   curtos.
4. Proveniência real certificada, scaler/manifesto/hash e registry ativos.
5. Aprovação explícita; nenhum threshold relaxado sem protocolo pré-registrado.

## 9. Veredito

**Qualificação real: FAILED/BLOCKED (0/6).** **Engenharia de qualificação:
PASSED.** A B9 não fabricou aprovação e não confundiu um motor funcional com um
modelo financeiramente qualificado.
