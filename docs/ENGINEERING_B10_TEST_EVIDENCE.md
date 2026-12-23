# ENGINEERING B10 — EVIDÊNCIA DE TESTES

Data: 2026-12-12 (UTC) · Ambiente: Manus Sandbox
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem real.

## 1. Comandos executados

```bash
# Regressão completa com PostgreSQL real
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/python -m pytest -q -rs

# Matriz de aceite B10 (216 testes)
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/python -m pytest -q -rs \
  tests/test_startup_validation.py \
  tests/test_b4_identity.py tests/test_b4_sessions.py tests/test_websocket_auth.py \
  tests/test_b1_archive_fetcher.py tests/test_market_data_collector.py \
  tests/test_market_candle_upsert.py tests/test_b5_market_scenarios.py \
  tests/test_final_safety_gates.py tests/test_b8_trading_gates.py \
  tests/test_b9_ai_pipeline.py tests/test_model_voting.py tests/test_model_registry.py \
  tests/test_risk_*.py \
  tests/test_b5_position_ledger.py tests/test_equity_ledger.py \
  tests/test_equity_ledger_migrations.py tests/test_portfolio_optimization.py \
  tests/test_position_cycle_guards.py \
  tests/test_execution_persistence.py tests/test_phase5_broker_resilience.py \
  tests/test_p1_observability.py tests/test_control_plane_safety.py \
  tests/test_b7_frontend_api.py tests/test_api.py

# Segurança e startup
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/python -m pytest -q \
  tests/test_security_audit.py tests/test_p1_observability.py \
  tests/test_control_plane_safety.py tests/test_settings_secrets.py \
  tests/test_startup_validation.py

# Dependências, migração e preflight
.venv/bin/pip check
.venv/bin/alembic heads
DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/alembic current
DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
REDIS_URL=redis://127.0.0.1:6379/0 REQUIRE_ALEMBIC_HEAD=true \
  .venv/bin/python scripts/vps_preflight.py --strict
docker compose --env-file <temporário> -f docker-compose.vps.yml config -q
```

## 2. Resultados reais

| Execução | Resultado | Falhas | Skips | Duração |
| --- | --- | --- | --- | --- |
| Regressão completa | **761 passed** | 0 | 8 | 126,76 s |
| Matriz de aceite B10 | **216 passed** | 0 | 0 | 24,32 s |
| Segurança + startup | **46 passed** | 0 | 0 | 4,39 s |
| B8 dedicada | **19 passed** | 0 | 0 | — |
| B9 dedicada | **16 passed** | 0 | 0 | — |
| Ledger/posição | **21 passed** | 0 | 0 | — |
| Restart/recuperação | **21 passed** | 0 | 0 | — |

O `pip check` retornou `No broken requirements found.` O `alembic heads`
retornou `b5a1c3e5f7d9 (head)`. O `alembic current` no PostgreSQL retornou
`b5a1c3e5f7d9 (head)`. O preflight estrito retornou `status=passed`, exit 0,
com 12/12 checks aprovados. O compose `config -q` terminou sem erro.

## 3. Matriz dos 15 critérios de aceite

| # | Critério | Testes representativos | Coletados | Resultado |
| --- | --- | --- | --- | --- |
| 1 | Startup/lifespan | `test_startup_validation.py` | 11 | PASS |
| 2 | Autenticação/sessões | `test_b4_identity.py`, `test_b4_sessions.py`, `test_websocket_auth.py` | 24 | PASS |
| 3 | Market data | B1 archive, collector, candle upsert, B5 scenarios | 33 | PASS |
| 4 | Decisão | `test_final_safety_gates.py`, `test_b8_trading_gates.py` | 32 | PASS |
| 5 | Modelo/aprovação | `test_b9_ai_pipeline.py`, `test_model_voting.py`, `test_model_registry.py` | 31 | PASS |
| 6 | Risco | `tests/test_risk_*.py` | 11 | PASS |
| 7 | BUY | B8 entry + B9 AI buy | incluído em 4/5 | PASS |
| 8 | SELL/redução | B8 exit + B9 position reduction | incluído em 4/5 | PASS |
| 9 | HOLD | B9 disagreement/hold vote | incluído em 5 | PASS |
| 10 | Posição | `test_b5_position_ledger.py`, `test_position_cycle_guards.py` | 21 (grupo) | PASS |
| 11 | Ledger | `test_equity_ledger*.py`, migrações | 21 (grupo) | PASS |
| 12 | Auditoria/logs | `test_p1_observability.py`, `test_b8_trading_gates.py` | 24 (grupo) | PASS |
| 13 | Kill switch/live gate | `test_control_plane_safety.py` | 22 | PASS |
| 14 | Restart/recovery | `test_execution_persistence.py`, `test_phase5_broker_resilience.py` | 21 | PASS |
| 15 | Frontend/API | `test_b7_frontend_api.py`, `test_api.py`, factory | 8 | PASS |

Os critérios 7–9 são cenários dentro das suítes B8/B9 e não somam linhas
independentes na matriz de 216; a tabela marca isso explicitamente para não
inflar contagens. O critério 10/11 compartilha o grupo de 21 testes de
posição/ledger; o critério 12 compartilha o grupo de 24 de auditoria/kill
switch. A soma dos grupos disjuntos é 216.

## 4. Skips condicionais

Os oito skips da regressão completa são:

| Origem | Quantidade | Condição |
| --- | --- | --- |
| `tests/test_aws_kms_integration.py` | 2 | `ZIA_AWS_KMS_KEY_ID` e credencial AWS reais |
| `tests/test_b4_real_integrations.py` (AWS) | 2 | KMS real |
| `tests/test_b4_real_integrations.py` (Binance) | 3 | `BINANCE_TESTNET_KEY/SECRET` |
| `tests/test_b4_user_data_stream.py` | 1 | `BINANCE_TESTNET_KEY/SECRET` |
| **Total** | **8** | Nenhum convertido em PASSED |

A ausência de credenciais reais nesta execução não é falha funcional, mas
impede declarar as integrações KMS/Testnet como revalidadas na B10. A B4 já as
validou em 2026-12-06/08; a B10 preserva essa evidência histórica e registra a
limitação atual.

## 5. Evidência de segurança

A varredura de segredos encontrou 13 correspondências, todas fixtures de teste
ou scripts de sandbox (`secret-1234567890`, `testnet-secret-123456`,
`N3w-Str0ng-Passw0rd!` e similares). Não foram encontrados PEM, `AKIA...`,
token de produção ou senha real. O `.env` real não está versionado.

A validação de startup rejeita placeholder/segredo curto, autenticação demo,
senha fraca, flags de execução ligadas, ausência de PostgreSQL/Redis
persistentes, ausência de Alembic head, rate limit não-Redis e
`BINANCE_MODE=live/mainnet`. Os testes confirmam que a mensagem de erro não
ecoa o valor sensível.

## 6. Evidência operacional

O preflight local validou `startup_security_configuration`, `trading_disabled`,
`alembic_head`, `database_reachable`, `database_schema`,
`database_persistent`, `redis_reachable`, `redis_persistent`,
`alert_rules_file` e os diretórios `data`, `models`, `logs`. O resultado
completo está em `docs/evidence/b10_readiness.json`.

O compose foi validado com um arquivo de ambiente temporário contendo apenas
valores de validação, sem segredo real. Nenhum container foi iniciado, nenhuma
VPS foi provisionada e nenhum deploy foi executado.

## 7. Limitações da evidência

A matriz de 216 é uma seleção de testes existentes e não substitui a
regressão completa de 761. O preflight rodou contra PostgreSQL/Redis locais, não
contra uma VPS. Não houve medição de latência, throughput, soak de 24–72 h,
caos de rede, browser E2E, backup/restore em VPS, Mainnet ou ordem real. Os
testes de KMS/Testnet permanecem skipped sem credenciais. Nenhum resultado foi
fabricado ou inferido.

## 8. Veredito

**B10 engenharia: PASSED.** **Produção: BLOCKED** pelos limites operacionais e
pela ausência de modelo real qualificado. A evidência estruturada está em
`docs/evidence/b10_readiness.json`.
