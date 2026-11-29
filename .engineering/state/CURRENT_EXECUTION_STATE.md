# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-29T17:43Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — prova negativa de isolamento cross-tenant
LAST COMPLETED MODULE: `tests/test_tenant_isolation_api.py` (P0-3, gate executado)
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: HEAD da branch após o push desta sessão
CURRENT BRANCH: `fix/ai-model-contracts`
WORKING TREE STATUS: limpo após o commit da unidade 4
MODIFIED FILES: nenhum pendente
TESTS PASSED: **446** (+2 invariantes de isolamento) · **1 xfailed** documentado
TESTS FAILED: 0
TESTS BLOCKED: B1 dataset, B2 exchange, B3 KMS, B4 Redis, B5 Docker, B6 treino,
B8 isolamento cross-tenant (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **B8** — API não consome `core/client_scope.py`;
`account_id="default_account"` fixo. Desbloquear exige decisão de arquitetura
(JWT `iss`/`sub` → `PrincipalV1`/`TenantMembershipV1` + propagação de
`account_id`), não código improvisado.
REMAINING DEPENDENCIES: decisão B8/B3, dataset OHLCV (B1), credenciais (B2)
NEXT IMPLEMENTATION UNIT: **B7 — simetria de lock no `mark_rollback`** (única
unidade P1 independente e testável sem decisão externa)
EXACT NEXT ACTION: em `learning/model_registry.py::mark_rollback`, adquirir
`pg_advisory_xact_lock(hashtextextended(model_name))` **antes** dos row locks
(como em `activate`), e adicionar em `tests/test_model_registry_concurrency.py`
um teste que dispare `activate(candidate)` e `mark_rollback(active, backup)` em
paralelo, provando que resta exatamente uma versão `active` e nenhuma
`drift_hold` órfã.

## RECOVERY INSTRUCTIONS

1. `git clone https://github.com/Zenith-ZAi/ZIA-TRADER-v17.git && cd ZIA-TRADER-v17`
2. `git checkout fix/ai-model-contracts && git pull`
3. `bash scripts/sandbox/setup_environment.sh`
4. `bash scripts/sandbox/run_tests.sh regression` — esperado: 446 passed, 1 xfailed
5. Ler este arquivo + `ENGINEERING_PHASE_TRACKER.md`; retomar do
   `EXACT NEXT ACTION`.
6. Não reconstruir módulos verificados; não descartar alterações não commitadas.

## Fatos do ambiente (para não redescobrir)

- Instalar com `uv pip sync --torch-backend cpu requirements.lock`
  (`pip install -r requirements.lock` falha por `torch==2.13.0+cpu`).
- `TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test`
- `pg_dump`/`pg_restore` exigem `/usr/lib/postgresql/16/bin` no `PATH`.
- Arquitetura `aarch64`: resultado local não substitui o CI `x86_64`.
- WebSocket: credencial só via header `Authorization: Bearer`; `?token=` recusado
  por default (`WS_ALLOW_QUERY_TOKEN=true` é exceção de transição).
- `xfail(strict=True)` em `test_two_principals_see_only_their_own_account` é
  intencional: NÃO remover sem implementar B8.
