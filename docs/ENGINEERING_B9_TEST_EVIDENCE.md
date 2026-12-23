# ENGINEERING B9 — TEST EVIDENCE

Data: 2026-12-12 (UTC) · Ambiente: Manus Sandbox
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Comandos

```bash
# Suíte dedicada B9
.venv/bin/python -m pytest -q -rs tests/test_b9_ai_pipeline.py

# Registry + inferência + votação + treino B6
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/python -m pytest -q -rs \
  tests/test_b9_ai_pipeline.py \
  tests/test_model_registry.py \
  tests/test_model_registry_concurrency.py \
  tests/test_model_pipeline.py \
  tests/test_model_voting.py \
  tests/test_b6_neural_training.py

# Recuperação, resiliência e persistência
.venv/bin/python -m pytest -q -rs \
  tests/test_e2e_resilience.py \
  tests/test_phase5_broker_resilience.py \
  tests/test_execution_persistence.py
```

## 2. Resultados reais

| Execução | Resultado | Falhas | Skips |
| --- | --- | --- | --- |
| Suíte B9 | **16 passed** | 0 | 0 |
| Registry/inferência/votação/B6 | **58 passed** | 0 | 0 |
| Resiliência/persistência | **22 passed** | 0 | 0 |

A suíte de 58 inclui os 16 testes B9 e 42 testes existentes de registry,
concorrência PostgreSQL, Ensemble, votação e treino B6. A suíte de 22 usa o
reconciler e a persistência reais com falhas simuladas; não é soak nem caos de
rede.

## 3. Cobertura B9

| Teste | Dimensão | Resultado |
| --- | --- | --- |
| `test_registry_refuses_activation_without_oos_metrics` | promoção sem métricas | PASS |
| `test_registry_refuses_low_accuracy_candidate` | threshold 0.52 | PASS |
| `test_registry_refuses_negative_net_return_candidate` | retorno líquido | PASS |
| `test_registry_refuses_overfit_candidate` | overfitting | PASS |
| `test_registry_activates_only_qualified_candidate` | promoção qualificada | PASS |
| `test_runtime_approval_rejects_synthetic_non_production_models` | modelo sintético | PASS |
| `test_runtime_approval_accepts_complete_production_versions` | três modelos/versões | PASS |
| `test_runtime_approval_rejects_incomplete_version_set` | versões incompletas | PASS |
| `test_voting_buy_is_deterministic_and_versioned` | BUY | PASS |
| `test_voting_disagreement_returns_hold` | conflito → HOLD | PASS |
| `test_voting_missing_ensemble_never_neutralizes_missing_weight` | cobertura | PASS |
| `test_ai_buy_passes_with_qualified_vote_and_trend` | BUY AI | PASS |
| `test_ai_hold_vote_blocks_entry_deterministically` | HOLD | PASS |
| `test_ai_unapproved_model_blocks_entry` | G4 | PASS |
| `test_ai_sell_requires_persisted_position` | G10 | PASS |
| `test_position_reduction_uses_exit_gate_without_new_model_vote` | SELL/redução | PASS |

## 4. Evidência existente preservada

- `tests/test_model_pipeline.py`: schema causal, reprodutibilidade do Ensemble,
  rejeição de schema legado, registry/hash ativo, drift HOLD.
- `tests/test_model_voting.py`: pesos inválidos, voto duplicado, conflito,
  cobertura e confiança.
- `tests/test_b6_neural_training.py`: split cronológico, purge/embargo, scaler
  somente no treino, manifesto/hash e gate de qualificação.
- `tests/test_e2e_resilience.py`, `test_phase5_broker_resilience.py` e
  `test_execution_persistence.py`: timeout, duplicata, restart, execução parcial
  e reconciliação.

## 5. Limitações

- Nenhum treino novo foi executado na B9; a B6 já usou os datasets B1 com
  orçamento curto e reprovou 0/6. Repetir sem nova hipótese não seria evidência.
- Não há modelo real `production_eligible`; a autonomia financeira permanece
  BLOCKED.
- Recovery é simulado; não substitui caos de rede/VPS.
- Nenhum skip foi convertido em PASSED.

## 6. Veredito

**B9 engenharia: PASSED.** O registry recusa candidatos não qualificados, o
runtime distingue artefato sintético de produção, a votação é determinística e
os cenários BUY/SELL/HOLD/BLOCKED/RECOVERY/POSITION foram cobertos. **Produção:
BLOCKED por ausência de modelo real qualificado.**
