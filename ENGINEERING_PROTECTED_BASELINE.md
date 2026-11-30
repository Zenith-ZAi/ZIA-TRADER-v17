# ENGINEERING_PROTECTED_BASELINE

Baseline de referência: branch `fix/ai-model-contracts`, commit
**`581b9c6ad1722ca139a68ab34a13f2d849ff9926`** (incremento de 2026-11-28,
"fix: harden model feature and artifact contracts"), PR aberto
[#39](https://github.com/Zenith-ZAi/ZIA-TRADER-v17/pull/39), `MERGEABLE`.
Base anterior: `origin/master` em `360073b`.

Cada contrato abaixo foi **verificado no código e nos testes**, não aceito por
relato. Hashes `sha256[:16]` calculados com `git show 581b9c6:<arquivo>`.

## 1. Contrato de features RSI

Arquivo: `ai/feature_pipeline.py` — hash `8fcbdf757db0f8f2`
Teste: `tests/test_model_pipeline.py::test_rsi_handles_monotonic_and_flat_series`

| Série | `rsi_norm` esperado | Implementação |
| --- | --- | --- |
| Estritamente crescente | `+1.0` | `rsi.mask((gain > 0) & (loss == 0), 100.0)` |
| Estritamente decrescente | `-1.0` | `rsi.mask((gain == 0) & (loss > 0), 0.0)` |
| Plana | `0.0` | `rsi.mask((gain == 0) & (loss == 0), 50.0)` → `(50-50)/50` |
| Warm-up insuficiente | `NaN` | `rolling(14, min_periods=14)` sem preenchimento |

Proibido: inicialização neutra artificial, `fillna(50)`, `ffill` de warm-up,
alteração de `MODEL_FEATURE_COLUMNS` sem nova versão de schema.

## 2. Schema de features

`FEATURE_SCHEMA_VERSION = "ohlcv_features_v2"` (10 features ordenadas).
Artefatos `v1` são **rejeitados no carregamento**:
`EnsembleModel.load_status == "rejected_incompatible_or_unapproved"` e
`load_error` contém "schema de features"
(`tests/test_model_pipeline.py`, caso com `ohlcv_features_v1`).
Nenhum `v1` é convertido automaticamente: exige retreino e OOS.

## 3. Bundle de artefatos

Arquivo: `learning/model_registry.py` — hash no baseline `da7d0361e16c7628`
Testes: `tests/test_model_registry.py::test_artifact_hash_rejects_incomplete_bundle`
(3 parametrizações: cada arquivo ausente)

`artifact_sha256()` exige os três arquivos e **falha fechado**:

- `rf_model.joblib`
- `xgb_model.joblib`
- `ensemble_metadata.json`

Ausência de qualquer um ⇒ `FileNotFoundError("artefatos obrigatórios ausentes...")`.
Hash é ordenado (nome + conteúdo), portanto independente de ordem de diretório.

## 4. Validação de regime

Arquivo: `core/regime_detector.py` — hash `35427d1b5d2eff20`
Comportamento verificado no código (`_bad_data`):

- `high < low` ⇒ `status="bad_data"`, `regime="unknown"`
- `close` fora de `[low, high]` ⇒ `status="bad_data"`, `regime="unknown"`
- OHLC ausente/não finito, preço ≤ 0, histórico insuficiente ⇒ `bad_data`

Proibido: alterar thresholds, sinais ou position sizing por conveniência de
teste.

## 5. Infraestrutura de testes

- `.venv` local (fora do Git), `pytest.ini` com `pythonpath = .` (hash
  `b160d82f78115550`) e `testpaths = tests`.
- Dependências fixadas em `requirements.lock` (hash-verificado), instaladas com
  `uv pip sync --torch-backend cpu`, exatamente como no CI.
- Nenhum upgrade de dependência foi introduzido neste incremento.

## 6. O que este incremento alterou no baseline

`learning/model_registry.py` recebeu **apenas** tratamento de corrida em
`register()` (ver `ENGINEERING_COMMIT_LEDGER.md`). O contrato do §3 não mudou:
`artifact_sha256` permanece idêntico e as 3 parametrizações de bundle incompleto
continuam passando. Nenhum limiar, sinal, gate ou permissão de ordem foi tocado.

## 7. Verificação rápida (comandos)

```bash
source .venv/bin/activate
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"

python -m pytest -q tests/test_model_pipeline.py tests/test_model_registry.py \
  tests/test_model_registry_concurrency.py tests/test_analysis_readonly_safety.py
bash scripts/sandbox/run_tests.sh regression   # suíte completa
```

## 8. Limitações conhecidas do baseline

- Nenhum modelo `v2` treinado com dados reais; runtime neural/ensemble segue
  desabilitado por default.
- Gate de concorrência do registry era **não verificado** até este incremento
  (não havia teste; SQLite não reproduz locks).
- `mark_rollback()` não adquire o advisory lock usado por `activate()`; não há
  evidência de inconsistência, mas a assimetria está registrada como risco
  residual em `ENGINEERING_BLOCKERS.md`.
