# ENGINEERING_B6_TEST_EVIDENCE

Data: 2026-12-10 (UTC) · Sandbox Manus · Branch `master` · HEAD `649a763`.
Nenhum commit, push ou deploy foi executado. `SKIPPED` não é tratado como
aprovado; nesta execução não houve testes skipped.

## 1. Resultado da suíte completa

Comando executado:

```bash
cd ~/work/ZIA-TRADER-v17 && source .venv/bin/activate
set -a && . ~/.zia/b4.env && set +a
unset DATABASE_URL
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"
PYTHONPATH=.:tests python -m pytest -q
```

Saída final:

```text
725 passed, 2 warnings in 135.73s (0:02:15)
```

- Passed: **725**
- Failed: **0**
- Skipped: **0**
- Errors: **0**
- Baseline antes da B6: 714 passed; o delta de +11 corresponde aos testes novos
  de proveniência/promoção e ao teste adicional de runtime neural. Os dois
  arquivos B6 somam 17 testes (7 neurais/runtime + 10 de dados reais).

## 2. Testes focados B6

Comando:

```bash
PYTHONPATH=.:tests python -m pytest -q \
  tests/test_b6_neural_training.py tests/test_b6_real_data_pipeline.py
```

Resultado: **17 passed** em 29,86 s.

### 2.1 `tests/test_b6_neural_training.py` (7)

| Teste | O que prova |
| --- | --- |
| `test_neural_training_promotes_and_registers_active_artifacts` | Treino, hash, manifesto e ativação no registry |
| `test_engine_loads_active_neural_artifacts_with_scaler` | Carga do Transformer/LSTM com scaler versionado |
| `test_engine_rejects_tampered_neural_artifact` | Rejeição de artefato adulterado |
| `test_active_neural_inference_is_deterministic_and_weighted` | Inferência determinística e pesos 0,30/0,30/0,40 |
| `test_ensemble_training_promotes_and_registers_active_artifact` | Treino e registro do Ensemble |
| `test_missing_approved_ensemble_forces_hold` | Ausência de modelo aprovado força HOLD |
| `test_engine_rejects_production_artifact_without_versioned_scaler` | `production_eligible=true` sem scaler/proveniência é recusado |

### 2.2 `tests/test_b6_real_data_pipeline.py` (10)

| Teste | O que prova |
| --- | --- |
| `test_b1_dataset_is_certified_and_hash_matches` | Provider, linhas, gaps, cobertura e hash canônico |
| `test_b1_dataset_tamper_is_rejected` | Qualquer alteração de OHLCV quebra o hash |
| `test_synthetic_manifest_is_not_real_market_certification` | Fonte sintética não certifica mercado |
| `test_out_of_order_b1_file_is_rejected_before_sorting` | Ordem cronológica é validada antes de qualquer sort |
| `test_split_purges_horizon_at_both_boundaries` | Purge/embargo de `horizon` nas duas fronteiras |
| `test_overfitting_gate_detects_train_test_divergence` | Gate neural detecta divergência treino/teste |
| `test_ensemble_overfitting_separates_memorization_from_oos_gap` | Memorização de treino é diagnosticada sem confundir com gap OOS |
| `test_promotion_is_atomic_and_publishes_all_three` | Promoção publica os três artefatos juntos |
| `test_promotion_failure_restores_previous_files` | Falha no meio da promoção restaura arquivos antigos |
| `test_promotion_refuses_non_passed_candidate` | Candidato reprovado não é promovido |

## 3. Cobertura dos requisitos B6

| Requisito | Evidência | Status |
| --- | --- | --- |
| Integridade do dataset | 4 testes de proveniência/tamper/ordem + `b6_data_quality.json` | PASSED |
| Prevenção de leakage | Purge/embargo + scaler ajustado só no treino | PASSED (unit/integration) |
| Reprodutibilidade | Seed 42, threads=1, `use_deterministic_algorithms`; hashes de artefato/scaler | PASSED; duas execuções reais com hashes neurais/scaler/métricas idênticos (`b6_reproducibility.json`) |
| Carga de artefatos | `test_engine_loads_active_neural_artifacts_with_scaler` | PASSED |
| Compatibilidade de scaler | Hash/versão no manifesto + rejeição sem scaler | PASSED |
| Consistência do registry | Testes B6 + `test_model_registry*` da suíte | PASSED |
| Rejeição de modelo inválido | Tamper, scaler ausente, candidato reprovado, Ensemble sem proveniência | PASSED |
| Cobertura de decisão | `test_active_neural_inference_is_deterministic_and_weighted` + cenários B5 | PASSED |
| HOLD | `test_missing_approved_ensemble_forces_hold`, cenários B5 de feed/dados | PASSED |
| Restart/recovery | `test_position_survives_restart_and_can_close`, `test_intent_oco_reconcile_and_restart_are_safe` | PASSED |
| Invariantes B5 | Suíte completa, `test_final_safety_gates.py`, `test_b5_*` | PASSED |
| Nenhuma Mainnet | `test_mainnet_adapter_safety.py`, `test_b4_live_execution.py`; execução B6 sem adapter de ordem | PASSED |

## 4. O que os testes não provam

- Não provam edge econômico: os gates reprovaram os seis modelos reais.
- Não substituem um soak de 24–72 h no VPS.
- Não exercitam AWS KMS nesta fase; a B6 não usa credenciais de exchange.
- Não validam fill parcial real; a B5 já documentou essa limitação.

## 5. Reprodutibilidade operacional

O comando da suíte é determinístico em relação ao ambiente: PostgreSQL local
`zia_test`, Redis local e `TEST_DATABASE_URL` explícito. A suíte não requer
Mainnet, credenciais de ordem, GPU ou frontend. Os artefatos sintéticos ativos
continuam com `production_eligible=false`; nenhum candidato real foi promovido.

A verificação de runtime `b5_neural_runtime_check.py` foi executada com
`NEURAL_MODELS_ENABLED=true` e terminou `PASSED` (`docs/evidence/b6_runtime_check.json`):
`neural_ready=true`, `ensemble_ready=true` e pesos 0,30/0,30/0,40. Isso valida o
wiring com os artefatos sintéticos da B5, não edge de mercado.
