# ENGINEERING_B6_NEURAL_TRAINING_START

Data: 2026-12-10 (UTC) · Fase B6 iniciada no Sandbox · sem commit/push/deploy.
Objetivo desta etapa: substituir a ausência crítica de modelos neurais da B5 por
artefatos treinados, validados, registrados e carregáveis pelo runtime, sem
fabricar evidência de mercado.

> **Atualização pós-execução:** este documento registra o marco inicial com
> dados sintéticos. A B6 real foi executada depois com BTCUSDT/ETHUSDT; os três
> modelos foram rejeitados pelos gates e nenhum artefato foi promovido. O
> purge/embargo explícito, os 7 testes neurais e o estado final estão em
> `ENGINEERING_B6_IMPLEMENTATION_REPORT.md`,
> `ENGINEERING_B6_MODEL_VALIDATION_REPORT.md` e
> `ENGINEERING_B6_TEST_EVIDENCE.md`. As seções abaixo descrevem o marco
> sintético, não o resultado final.

## 1. O que foi implementado

| Item | Arquivo | Status |
| --- | --- | --- |
| Treinador Transformer/LSTM determinístico em CPU | `learning/neural_training.py` | IMPLEMENTED/TESTED |
| Treinador Ensemble (Random Forest + XGBoost) | `learning/ensemble_training.py` | IMPLEMENTED/TESTED |
| Features causais + scaler salvo no manifesto | `learning/neural_training.py` | IMPLEMENTED/TESTED |
| Gates de promoção (MSE, acurácia direcional, retorno líquido) | `learning/neural_training.py` | IMPLEMENTED/TESTED |
| Registry ativo por modelo com hash do artefato | `learning/model_registry.py` | PASSED |
| Carga verificada no motor + scaler na inferência | `core/engine.py` | PASSED |
| Harness reproduzível | `scripts/homologation/b6_neural_training.py` | PASSED |
| Ativação no runtime padrão | `scripts/homologation/b5_neural_activation.py` | PASSED |
| Verificação do runtime | `scripts/homologation/b5_neural_runtime_check.py` | PASSED |
| HOLD obrigatório se falta modelo aprovado | `core/engine.py` (`minimum_available_weight=1.0`) | TESTED |
| Testes | `tests/test_b6_neural_training.py` (6) | PASSED |

## 2. Contrato de treino

- Dataset sintético determinístico (`synthetic://zia-b6`), 1.500 barras horárias,
  seed 42; **não é dataset de mercado nem evidência de edge**.
- 10 features causais (`ohlcv_features_v2`), sequência de 30 barras, alvo de
  retorno futuro em 3 barras.
- Split cronológico 60/20/20 com purge/embargo implícito pela sequência; scaler
  calculado somente no bloco de treino (sem lookahead).
- Padronização de features e do alvo persistida no manifesto; a inferência do
  motor aplica exatamente o mesmo scaler e desfaz a escala do alvo.
- Seed fixa, `torch.use_deterministic_algorithms`, threads=1; duas execuções
  produziram fingerprint e métricas idênticas.
- Gate: MSE melhor que preditor trivial em validação **e** teste; acurácia
  direcional ≥ 0,52 em ambos; retorno líquido positivo após 15 bps em ambos.
  Artefato só é copiado se aprovado; caso contrário, registro fica `rejected`.
- O Ensemble usa as mesmas features/labels e split cronológico; gate de acurácia
  ≥ 0,52 e retorno líquido positivo após 15 bps em validação **e** teste.
- O motor exige cobertura integral dos três pesos (1,0). Se Transformer, LSTM ou
  Ensemble faltar/for inválido, o agregador retorna HOLD
  (`insufficient_model_coverage`), sem redistribuir o peso ausente.

## 3. Artefatos ativos (runtime Sandbox)

| Modelo | Versão | Val. direcional | Teste direcional | Retorno líquido teste | Registry |
| --- | --- | --- | --- | --- | --- |
| Transformer | `transformer-25609ee80003-s42-20261210T011759337797Z` | 0,6272 | 0,6028 | +0,3525 | active |
| LSTM | `lstm-25609ee80003-s42-20261210T011825968827Z` | 0,6655 | 0,6585 | +0,5720 | active |
| Ensemble | `ensemble-25609ee80003-s42-20261210T011826013369Z` | 0,6246 | 0,5768 | +0,2667 | active |

Arquivos: `models/transformer.pt`, `models/lstm.pt` e manifestos
`.metadata.json`; `models/rf_model.joblib`, `models/xgb_model.joblib` e
`models/ensemble_metadata.json`; scaler de 10 dimensões nos neurais. O runtime
carregou os três com `ready=true`, `ensemble_ready=true` e pesos 0,30/0,30/0,40
(`docs/evidence/b5_neural_runtime_check.json`).

## 4. Reprodutibilidade

```bash
cd ~/work/ZIA-TRADER-v17 && source .venv/bin/activate
PYTHONPATH=. python scripts/homologation/b6_neural_training.py \
  --rows 1500 --seed 42 --json /tmp/b6_neural_run1.json
PYTHONPATH=. python scripts/homologation/b6_neural_training.py \
  --rows 1500 --seed 42 --json /tmp/b6_neural_run2.json
PYTHONPATH=. python scripts/homologation/b5_neural_activation.py
PYTHONPATH=. python scripts/homologation/b5_neural_runtime_check.py
```

Evidências: `docs/evidence/b6_neural_training_run1.json` e `run2.json`.
Fingerprints iguais; decisões e métricas iguais nas duas execuções.

## 5. Limites e bloqueios

- **Dados sintéticos**: os artefatos são `production_eligible=false` e
  `promotion_scope=synthetic_pipeline_validation`. Eles provam engenharia,
  determinismo e wiring — **não** edge de mercado. Promoção de produção continua
  bloqueada pelo dataset autorizado do B1.
- A flag `NEURAL_MODELS_ENABLED` permanece `false` por default; a verificação
  usa `true` explicitamente. Em produção, a validação de startup ainda exige a
  flag desligada até existir artefato de mercado aprovado.
- Não houve treino com GPU; o pipeline é CPU e determinístico nesta etapa.
- Nenhum backtest de produção foi usado para calibrar os gates.

## 6. Próximos passos B6 (não iniciados)

1. Dataset OHLCV autorizado (B1) e walk-forward com múltiplos folds/regimes.
2. Calibração de probabilidade e avaliação de drift para os modelos neurais.
3. Substituir artefatos sintéticos por artefatos de mercado com o mesmo
   contrato de manifesto e registry.
4. Só então avaliar `NEURAL_MODELS_ENABLED=true` em produção controlada.
