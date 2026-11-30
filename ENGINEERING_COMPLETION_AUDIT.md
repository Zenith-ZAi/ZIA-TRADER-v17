# ENGINEERING_COMPLETION_AUDIT

Auditoria de 2026-11-29 sobre `fix/ai-model-contracts` (baseline `581b9c6`),
232 arquivos `.py`, 71 arquivos de teste, suíte **444 passed / 0 skipped / 1
warning** com PostgreSQL 16.15 local.

Regra aplicada: **existir arquivo não significa módulo completo**. Cada
classificação abaixo cita a evidência usada.

## Resumo executivo

| Status | Quantidade | Módulos |
| --- | --- | --- |
| `COMPLETE_VERIFIED` | 5 | features/schema, artifact bundle, registry transacional, gates de segurança de execução, auth de WebSocket |
| `COMPLETE_NOT_FULLY_VERIFIED` | 5 | API auth/RBAC, client scope, migrations, monitoring, equity ledger (audit-only) |
| `PARTIALLY_IMPLEMENTED` | 4 | regime OOS, observer contínuo, reconciliação, adapters de exchange |
| `MISSING` | 3 | vault KMS, ponte multi-ativo, writer financeiro autoritativo completo |
| `BLOCKED_BY_DEPENDENCY` | 3 | treino OOS (dataset), LSTM/Transformer runtime (artefato aprovado), homologação de exchange (credenciais) |
| `CRITICAL_SECURITY_GAP` | 0 | — (P0-1 resolvido em 2026-11-29) |
| `REGRESSION_DETECTED` | 0 | nenhuma regressão observada |

## P0 — Segurança e integridade

### P0-1 · WebSocket auth sem token em query string — `COMPLETE_VERIFIED`

- Arquivos: `api/dependencies.py::authenticate_websocket` (+ `_bearer_token`),
  `api/routers/engines.py:38` (`/ws/dashboard`), `config/settings.py`
  (`WS_ALLOW_QUERY_TOKEN`, default `false`).
- Comportamento agora: credencial lida de `Authorization: Bearer <jwt>`;
  `?token=` é **recusado por default** com 401 e fechamento 1008; a exceção de
  compatibilidade exige `WS_ALLOW_QUERY_TOKEN=true` explícito.
- Validação preservada: JWT verificado com `SECRET_KEY`/`ALGORITHM`, `sub`
  obrigatório, role de trader exigida, conexão fechada com código 1008.
- Evidência: `tests/test_websocket_auth.py` (4 casos: header aceito, query
  recusada, ausência/header inválido/scheme errado recusados, opt-in explícito)
  e `tests/test_api.py` migrado para header. Suíte: 444 passed.
- Risco residual: clientes externos que ainda usam `?token=` precisam migrar
  para o header; o opt-in existe apenas para transição auditada.

### P0-2 · Vault de credenciais com KMS — `PARTIALLY_IMPLEMENTED` (B3 aberto)

- `security/credential_vault.py` (novo): contrato `CredentialVault`,
  `CredentialRef`, `VaultUnavailable`/`VaultAccessDenied`, `UnavailableVault`,
  `InMemoryVault` (teste, com opt-in e proibido em produção) e `build_vault`.
- Postura verificada por 10 testes: default `none` recusa toda resolução;
  `kms` recusa com mensagem de não homologado; backend desconhecido recusa;
  `memory-test` exige opt-in explícito e é proibido em produção/staging; nenhum
  valor aparece em `repr`, `status()` ou exceção.
- **Ainda bloqueado (B3):** backend KMS real, envelope encryption, rotação,
  auditoria de acesso e integração com `execution/`/`data/`. Credenciais de
  exchange continuam vindo de Settings/env.

### P0-3 · Isolamento de tenant/usuário — `COMPLETE_VERIFIED` (single-tenant explícito)

Prova negativa executada em 2026-11-29 (`tests/test_tenant_isolation_api.py`):

- **Vale hoje:** escrita sem autenticação é 401 (`/order`, `/core/sync`,
  `/market-data/collect`, `/trading/start`); payload de `/order` **não** troca a
  conta efetiva (`trading_engine`, `execution_engine` e `order_manager` seguem em
  `default_account`; nenhuma posição/estado é criado na conta estrangeira
  informada no payload).
- **Decisão (2026-11-29):** single-tenant explícito. `TENANT_MODE` aceita apenas
  `single`; `multi`/`shared` falham na validação de Settings **e** em
  `validate_startup_configuration` (defesa em profundidade). Ver
  `docs/ENGINEERING_DECISION_B8_TENANCY.md`.
- Contrato documentado e testado: em single-tenant, todos os principais
  autenticados compartilham a conta da implantação (RBAC continua valendo). O
  `xfail` anterior foi substituído por testes desse contrato e da recusa de
  `multi` — não há mais falha esperada na suíte.
- Multi-tenant permanece não implementado (B8-multi) e agora é impossível por
  construção, não por disciplina operacional.

### P0-4 · Writer financeiro autoritativo — `PARTIALLY_IMPLEMENTED`

- Existe `EquityLedger` (audit-only) em `database.py`/`database_manager.py`, com
  `tests/test_equity_ledger.py` e `test_equity_ledger_migrations.py`.
- Falta: produtores homologados, completude/reconciliação, fees/funding e
  recuperação concorrente sob carga. Não é fonte autoritativa de P&L.

## Fase 2 — Registry e PostgreSQL

### Registry de modelos — `COMPLETE_VERIFIED` (integridade transacional)

- `learning/model_registry.py`: `register`, `activate`, `set_status`,
  `mark_rollback`, `verify_active_artifact`.
- Evidência nova (2026-11-29): 5 testes de concorrência em
  `tests/test_model_registry_concurrency.py` contra PostgreSQL 16 real —
  ativação concorrente mantém **uma** versão ativa; registro concorrente é
  idempotente; conflito de hash falha com `ValueError`; corrida perdida é
  determinística.
- Defeito corrigido: `IntegrityError` bruto substituído por resultado
  determinístico (ver `ENGINEERING_COMMIT_LEDGER.md`).
- Risco residual: `mark_rollback()` não usa o advisory lock de `activate()`
  (assimetria, sem evidência de inconsistência).

### Migrations e backup/rollback — `COMPLETE_NOT_FULLY_VERIFIED`

- `tests/test_database_migrations.py` e `tests/test_postgres_backup_restore.py`
  executaram com PostgreSQL real (antes `SKIPPED`): round-trip `pg_dump` →
  `pg_restore` com contagem e checksum por tabela.
- Falta: ensaio de restauração em base vazia a partir de dump de produção e
  política de retenção documentada.

## Fase 3 — Dataset, features e ensemble

| Item | Status | Evidência |
| --- | --- | --- |
| Contrato RSI | `COMPLETE_VERIFIED` | monotônica/plana + warm-up NaN, `tests/test_model_pipeline.py` |
| Schema `ohlcv_features_v2` e rejeição de `v1` | `COMPLETE_VERIFIED` | `load_status="rejected_incompatible_or_unapproved"` |
| Bundle de artefatos fail-closed | `COMPLETE_VERIFIED` | 3 parametrizações de arquivo ausente |
| Dataset OHLCV autorizado (proveniência/timezone/gaps) | `MISSING` | nenhum dataset versionado no repo |
| Treino walk-forward OOS com purge/embargo | `BLOCKED_BY_DEPENDENCY` | exige dataset acima |
| Calibração e aprovação independente | `BLOCKED_BY_DEPENDENCY` | depende do OOS |

Fixtures **não** substituem evidência de mercado real: nenhuma promoção de
modelo ocorreu e o runtime neural/ensemble segue desabilitado.

## Fase 4 — Detector de regime

`PARTIALLY_IMPLEMENTED`: validação OHLC completa (`bad_data` para `high<low`,
`close` fora da faixa, NaN, preço ≤ 0, histórico insuficiente) e
`tests/test_phase4_parity.py`. Falta avaliação causal/OOS em dados autorizados e
relatório de estabilidade de regime. Thresholds não foram alterados.

## Fase 5 — LSTM e Transformer

`BLOCKED_BY_DEPENDENCY`: `ai/price_lstm_model.py` e
`ai/price_transformer_model.py` existem, sem artefato `v2` aprovado, sem
serialização/restauração validada para produção e sem contrato de inferência
determinística homologado. 6 vCPU/7 GiB não comportam treino; requer VPS.

## Fase 6 — Módulos críticos

| # | Módulo | Status | Observação |
| --- | --- | --- | --- |
| 1 | Ponte multi-ativo | `MISSING` | nenhum módulo `multiasset`/`multi_asset` no código de aplicação |
| 2 | Observer contínuo | `PARTIALLY_IMPLEMENTED` | `core/manager.py`, `scripts/run_continuous_protocol.py`; sem garantia de retomada/lease |
| 3 | Writer financeiro autoritativo | `PARTIALLY_IMPLEMENTED` | ver P0-4 |
| 4 | JWT completo | `COMPLETE_NOT_FULLY_VERIFIED` | `security/jwt_utils.py`, `api/routers/auth.py`, `tests/test_auth_defaults.py` |
| 5 | Isolamento usuário/tenant | `COMPLETE_NOT_FULLY_VERIFIED` | ver P0-3 |
| 6 | Vault KMS | `MISSING` | ver P0-2 |
| 7 | Gateway de exchange homologado | `BLOCKED_BY_DEPENDENCY` | adapters existem; homologação exige credenciais e ambiente real |
| 8 | WebSocket sem token em query | `COMPLETE_VERIFIED` | ver P0-1 |

## Fase 7 — Integração

`BLOCKED`: depende dos itens P0 e de serviços externos (exchange, Redis, VPS).
O que **já** é verificável localmente passa: frontend/backend via `TestClient`,
contratos de API, migrations, persistência de execução, reconexão de WS.

## Backlog priorizado

1. **P0-2** Vault com interface KMS + backend local, produção `BLOCKED`.
2. **P0-3** Teste negativo cross-tenant em endpoints de escrita.
3. **P0-4** Writer autoritativo + reconciliação.
4. **P1** Observer contínuo com lease/retomada.
5. **P1** Ponte multi-ativo sobre `client_scope` e ledger estáveis.
6. **P2** Drift/monitoramento estendido.
7. **Fase 3/5** somente com dataset autorizado e VPS de treino.
