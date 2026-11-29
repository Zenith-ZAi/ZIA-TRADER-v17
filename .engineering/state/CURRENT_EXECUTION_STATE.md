# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-29T17:12Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — WebSocket auth sem token em query
LAST COMPLETED MODULE: `api/dependencies.py::authenticate_websocket`
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: ver `git log -3` na branch (HEAD após push desta sessão)
CURRENT BRANCH: `fix/ai-model-contracts`
WORKING TREE STATUS: limpo após o commit da unidade 3
MODIFIED FILES: nenhum pendente
TESTS PASSED: **444** (suíte completa com PostgreSQL 16.15)
TESTS FAILED: 0
TESTS BLOCKED: dataset autorizado, exchange real, Redis, Docker (ver
`ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: nenhum para a próxima unidade; vault KMS depende de decisão de
provedor (B3)
REMAINING DEPENDENCIES: KMS (B3), dataset OHLCV (B1), credenciais de exchange (B2)
NEXT IMPLEMENTATION UNIT: **P0-3 — prova negativa de isolamento cross-tenant em
endpoints de escrita** (`core/client_scope.py`, `api/routers/*`)
EXACT NEXT ACTION: adicionar `tests/test_client_scope_isolation.py` com dois
tenants reais (SQLite + PostgreSQL via `TEST_DATABASE_URL`), provando que escrita
e leitura cruzadas falham com 403/404 e que nenhuma linha vaza entre escopos;
corrigir qualquer consulta que não aplique `client_scope`.

## RECOVERY INSTRUCTIONS

1. `git clone https://github.com/Zenith-ZAi/ZIA-TRADER-v17.git && cd ZIA-TRADER-v17`
2. `git checkout fix/ai-model-contracts && git pull`
3. `bash scripts/sandbox/setup_environment.sh`
4. `bash scripts/sandbox/run_tests.sh regression` — esperado: 444 passed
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
