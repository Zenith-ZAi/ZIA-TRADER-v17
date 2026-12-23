# ENGINEERING B9 — MODEL AUDIT

Data: 2026-12-12 (UTC) · Sandbox Manus
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Escopo e baseline

A B9 audita o pipeline autônomo real sem repetir o treino longo da B6. A B6 já
executou Transformer, LSTM e Ensemble em BTCUSDT/ETHUSDT com dados B1
certificados, split cronológico 60/20/20, purge/embargo de 3 barras, seed 42 e 8
épocas. O resultado foi **0/6 modelos reais qualificados**. A B9 não transforma
esse resultado em aprovação artificial.

Arquitetura auditada:

```
B1 OHLCV certificado
  → FeaturePipeline (10 features causais, schema ohlcv_features_v2)
  → Transformer / LSTM (sequência 30) e Ensemble (RF + XGBoost)
  → métricas OOS: acurácia direcional, MSE, retorno líquido, overfitting
  → ModelRegistryStore.register/activate
  → runtime: _load_neural_weights + EnsembleModel(require_active_registry=True)
  → aggregate_model_votes (pesos 0.30/0.30/0.40, cobertura mínima 1.0)
  → model_vote/approval no market_context
  → TradingGateEvaluator G4/G5
```

## 2. Componentes e contratos

| Componente | Arquivo | Contrato observado |
| --- | --- | --- |
| Transformer | `ai/price_transformer_model.py`, `learning/neural_training.py` | Entrada `input_dim`, sequência `TRANSFORMER_SEQ_LEN`, saída de retorno futuro; scaler ajustado só no treino |
| LSTM | `ai/price_lstm_model.py`, `learning/neural_training.py` | Mesmo contrato de sequência; hidden/camadas configuráveis; determinismo CPU |
| Ensemble | `ai/ensemble_model.py`, `learning/ensemble_training.py` | Classes `{sell:0, hold:1, buy:2}`, schema de features e contrato de inferência versionados; RF + XGBoost |
| Registry | `learning/model_registry.py` | Estados `candidate`, `rejected`, `active`, `superseded`, `drift_hold`; versão/hash únicos; ativação atômica |
| Runtime neural | `core/engine.py` | Manifesto, hash do artefato, dataset, scaler, registry ativo e proveniência quando `production_eligible=true` |
| Runtime Ensemble | `ai/ensemble_model.py` | Rejeita artefato sem registry ativo/hash correspondente; drift força HOLD |
| Votação | `core/model_voting.py` | Determinística, fail-closed, sem neutralizar peso ausente |
| Aprovação de ordem | `execution/trading_gates.py` | G4 exige `approved=true` e três versões; G5 exige voto `ready` coerente |

## 3. Aprovação e revogação

### Antes da B9

`ModelRegistryStore.activate` aceitava qualquer linha `candidate`, sem reler as
métricas OOS. O pipeline de treino só registrava `candidate` quando seus gates
internos aprovavam, mas o registry não era uma barreira independente: uma
chamada externa poderia ativar um candidato reprovado.

### Correção B9

`activate` agora executa `_qualification_error` antes da transição:

- exige `validation` e `test` explícitos;
- exige acurácia direcional (ou `accuracy` do Ensemble) ≥ threshold registrado,
  default 0.52;
- exige `net_return_sum > 0` nos dois splits;
- exige `mse_better_than_zero=true` quando a métrica existir (neurais);
- rejeita `overfitting.overfit=true`;
- ausência de métricas é rejeição, não promoção implícita.

A revogação continua por `mark_rollback` (quarentena `drift_hold` e restauração
de versão comprovada) e `set_status` apenas para rejeitar candidato. A promoção
de um modelo já ativo não é permitida; é preciso criar novo candidato.

## 4. Por que os 6 modelos B6 falharam

| Modelo/símbolo | Validação (dir./retorno) | Teste (dir./retorno) | Diagnóstico |
| --- | --- | --- | --- |
| Transformer BTC | 0,5171 / −6,0397 | 0,5107 / −7,0257 | Perto de ruído; sem edge após 15 bps |
| Transformer ETH | 0,5012 / −8,2927 | 0,4998 / −8,2695 | Sem sinal direcional |
| LSTM BTC | 0,5042 / −3,9730 | 0,4919 / −5,3013 | Memorização de treino; OOS negativo |
| LSTM ETH | 0,5098 / −6,4946 | 0,4818 / −11,3789 | OOS negativo e abaixo do threshold |
| Ensemble BTC | 0,4159 dir. / −9,1062 | 0,4002 dir. / −9,4439 | Memorização severa (~99% treino) |
| Ensemble ETH | 0,4315 dir. / −10,3781 | 0,4554 dir. / −10,2340 | Memorização severa; OOS negativo |

Causas identificadas:

1. **Ausência de edge preditivo** em retornos horários após custo; acurácia
   próxima de 0,50 é compatível com ruído.
2. **Memorização do Ensemble** (RF/XGBoost) no treino, sem generalização OOS.
3. **LSTM com retorno positivo só no treino**, indicando ajuste ao período.
4. **Custo de 15 bps** transforma sinais fracos em retorno líquido negativo.
5. **Threshold 0,52 e horizonte 3 definidos antes**; não foram relaxados depois
   do teste para evitar data snooping.

Não foram encontrados vazamentos de features: os testes causais de
`FeaturePipeline` alteram apenas o futuro e não mudam features passadas. O split
remove o horizonte nas duas fronteiras, evitando que o label de treino invada
validação/teste.

## 5. Runtime e fallback

- `NEURAL_MODELS_ENABLED=false` por padrão; o runtime não carrega pesos.
- Os artefatos sintéticos da B5 são `production_eligible=false`; eles validam o
  contrato de runtime, não edge.
- `_model_approval_report` exige os três modelos carregados, Ensemble treinado,
  versões completas e `production_eligible=true` nos três.
- Enquanto isso não ocorrer, `approved=false`; G4 bloqueia entradas AI e o
  Sniper passa voto ausente/não aprovado.
- Drift do Ensemble força HOLD; registry/hash divergente rejeita o artefato.
- Falha de inferência ou output inválido resulta em HOLD, nunca em voto neutro.

## 6. Defeitos e limitações remanescentes

1. **0/6 modelos reais qualificados** — bloqueio de edge, não de código.
2. **Sem GPU/VPS** — não foi feito treino maior, walk-forward amplo ou tuning
   extensivo; a B6 já usou o orçamento curto do Sandbox.
3. **Registry não recalcula métricas** — ele valida o relatório OOS fornecido;
   a integridade do produtor de métricas continua dependendo do pipeline.
4. **Threshold 0,52** é um gate mínimo, não prova de lucratividade.
5. **Artefatos sintéticos** continuam úteis só para runtime; nunca para
   autorização financeira.

## 7. Veredito

**Auditoria de modelos: PASSED como engenharia; qualificação real: BLOCKED.**
O pipeline é determinístico, versionado, auditável e fail-closed. Nenhum modelo
foi promovido; nenhuma métrica foi fabricada; nenhuma ordem real foi enviada.
