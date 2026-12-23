# ENGINEERING B7 — TEST EVIDENCE

Data: 2026-12-11 · Sandbox Manus · sem commit/push/deploy.

## 1. Resumo executivo

| Execução | Resultado |
| --- | --- |
| Regressão completa final | **726 passed, 8 skipped, 0 failed** em 123,28 s |
| Testes focados B7 | **19 passed** |
| Smoke funcional B7 | **25 PASSED, 0 FAILED, 0 SKIPPED; PASSED** |
| Integridade de dados B1 + feed público | **3 PASSED, 0 FAILED, 0 SKIPPED; PASSED** |
| Experimento neural limitado | `PARTIALLY_COMPLETED`; nenhum modelo promovido |

Os 8 skips são condicionais por credenciais e não contam como aprovação. Não
houve falha, erro de coleta ou teste interrompido.

## 2. Regressão completa

Comando:

```bash
cd /home/ubuntu/work/ZIA-TRADER-v17
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/python -m pytest -q -rs
```

Resultado final:

```
726 passed, 8 skipped, 2 warnings in 123.28s (0:02:03)
```

A suíte usa PostgreSQL 16 real para os testes que exigem banco relacional. O
harness funcional B7 usa SQLite temporário deliberadamente para isolamento.

### 2.1 Skips

| Grupo | Quantidade | Motivo |
| --- | ---: | --- |
| AWS KMS | 4 | Exigem `ZIA_AWS_KMS_KEY_ID` e credencial AWS real; nenhuma chamada sem isso |
| Binance Testnet | 4 | Exigem `BINANCE_TESTNET_KEY`/`SECRET`; nenhuma chamada sem isso |

Os arquivos afetados são `tests/test_aws_kms_integration.py`,
`tests/test_b4_real_integrations.py` e `tests/test_b4_user_data_stream.py`.
Não há como inferir sucesso de KMS ou Testnet a partir de um skip; por isso
esses caminhos permanecem “não exercitados nesta execução”.

### 2.2 Warnings

Duas advertências não bloqueantes: `python_multipart` em depreciação pelo
Starlette e uso de `cookies=` por requisição no TestClient. Nenhuma altera o
resultado funcional.

## 3. Testes focados

Comando:

```bash
.venv/bin/python -m pytest -q \
  tests/test_final_safety_gates.py \
  tests/test_b7_frontend_api.py \
  tests/test_b7_simulated_feed.py
```

Resultado: **19 passed**.

| Arquivo | Cobertura |
| --- | --- |
| `tests/test_b7_frontend_api.py` | HTML/CSS/JS, path traversal, login/status/logs, ausência de storage |
| `tests/test_b7_simulated_feed.py` | OHLCV válido/reprodutível e `/core/analyze` com feed sintético |
| `tests/test_final_safety_gates.py` | Saída manual autorizada/bloqueada e venda com confirmação |

## 4. Smoke funcional B7

Script: `scripts/homologation/b7_functional_validation.py`.

Configuração: `TestClient`, runtime real, SQLite temporário, exchange simulada,
Redis real, autenticação gerada em runtime, ledger de equity semeado,
`MANUAL_TRADING_ENABLED=true`, `ORDER_MANAGER_MODE=manual`, live=false,
kill=true, shadow=true, neural=false.

Evidência: `docs/evidence/b7_functional_validation.json`.

Resultado: **25/25 PASSED**, duração 7,43 s, veredito `PASSED`.

### 4.1 Checks

| # | Check | Resultado |
| ---: | --- | --- |
| 1 | `core_runtime_started` | PASSED, 3.487,52 ms |
| 2 | `simulated_exchange_connected` | PASSED |
| 3 | `redis_health` | PASSED, persistente |
| 4 | `frontend_index_served` | PASSED, 200 HTML |
| 5 | `frontend_asset_served` | PASSED, 200 |
| 6 | `status_requires_authentication` | PASSED, 401 |
| 7 | `frontend_login_contract` | PASSED |
| 8 | `verified_equity_ledger_seeded` | PASSED |
| 9 | `health_endpoint` | PASSED, 200 |
| 10 | `status_endpoint` | PASSED, saldo 10.000 |
| 11 | `real_market_contract` | PASSED |
| 12 | `public_real_feed_ingested` | PASSED, 19 linhas |
| 13 | `core_analysis_executed` | PASSED, HOLD 0,5554 |
| 14 | `model_voting_fail_closed_hold` | PASSED, HOLD |
| 15 | `logs_endpoint` | PASSED |
| 16 | `invalid_quantity_rejected` | PASSED, 400 |
| 17 | `buy_requires_confirmation` | PASSED |
| 18 | `duplicate_pending_order_deduplicated` | PASSED |
| 19 | `buy_confirmed_and_position_persisted` | PASSED |
| 20 | `unknown_confirmation_rejected` | PASSED, 400 |
| 21 | `position_survives_runtime_restart` | PASSED |
| 22 | `manual_sell_requires_confirmation` | PASSED, `kind=exit` |
| 23 | `manual_sell_reduces_position` | PASSED |
| 24 | `ledger_complete_after_close` | PASSED |
| 25 | `status_after_lifecycle` | PASSED, sem posições |

Nenhum check obrigatório ficou pendente. O único check opcional
(`public_real_feed_ingested`) passou com provider `binance_public`.

## 5. Integridade de dados

Script: `scripts/homologation/b7_data_integrity.py`.
Evidência: `docs/evidence/b7_data_integrity.json`.

Resultado: **3/3 PASSED**, veredito `PASSED`.

| Símbolo | Barras | Esperadas | Cobertura | Duplicatas | Gaps | Hash canônico | Manifesto |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| BTCUSDT | 34.319 | 34.320 | 0,9999708625 | 0 | 1 | `ea0a3382...a6a10766` | igual |
| ETHUSDT | 34.319 | 34.320 | 0,9999708625 | 0 | 1 | `90a7afa5...fd17950` | igual |

O probe público Binance retornou HTTP 200 para BTCUSDT, preço
`46587.96000000` em `2026-12-11T03:23:03Z`. O dataset permanece a fonte
certificada B1; o probe é apenas conectividade.

## 6. Experimento neural

Evidência: `docs/evidence/b7_model_experiment.json`.
Status: `PARTIALLY_COMPLETED`; nenhum artefato promovido.

| Modelo | Acurácia teste | Retorno líquido teste | Decisão |
| --- | ---: | ---: | --- |
| Transformer | 0,4845 | −6,5145 | REJECTED |
| LSTM | 0,4907 | −4,1031 | REJECTED |
| Ensemble | 0,4366 (acc.) / 0,4002 (dir.) | −9,4439 | REJECTED |

O experimento usou BTCUSDT, 2 épocas, seed 42, 15 bps, sem promoção. A B6 já
havia reprovado 0/6 com 8 épocas em dois símbolos.

## 7. Cobertura por área

| Área | Evidência |
| --- | --- |
| Unitários | Suíte completa, 726 passed |
| Integração de API | Smoke 25/25 |
| Banco relacional | PostgreSQL na suíte; SQLite no harness |
| Redis | Health e testes B4-RL |
| Lifecycle | Smoke 25/25 |
| Frontend/backend | 4 testes B7 + checks de UI |
| Dados | 3/3 integridade B1 + probe público |
| Modelos | Experimento limitado, sem promoção |
| Falhas/restart | 400/401, dedupe, token inválido, restart |
| Regressão B1–B6 | 726 passed, 0 failed |

## 8. Conclusão

A evidência é suficiente para declarar **B7 funcional PASSED no Sandbox**. Ela
não é suficiente para declarar edge econômico, produção, Mainnet, KMS/Testnet
nesta execução ou validação de browser E2E. Essas lacunas estão explicitamente
registradas em `ENGINEERING_B7_BLOCKERS.md`.
