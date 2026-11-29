# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-29T17:10Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **2 — Registry e PostgreSQL** (unidade de concorrência)
LAST COMPLETED MODULE: `learning/model_registry.py` (idempotência sob corrida)
LAST VERIFIED CHECKPOINT: ver `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: `581b9c6` (baseline herdado) + commits desta sessão
CURRENT BRANCH: `fix/ai-model-contracts`
WORKING TREE STATUS: ver `git status` — docs e scripts novos + registry alterado
MODIFIED FILES: `learning/model_registry.py`,
`tests/test_model_registry_concurrency.py` (novo), `scripts/sandbox/*` (novo),
`*.md` de engenharia (novos), `.gitignore`
TESTS PASSED: **440** (suíte completa com PostgreSQL 16.15)
TESTS FAILED: 0
TESTS BLOCKED: integrações que exigem dataset autorizado, exchange real, Redis e
Docker (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada a unidade do registry; próxima é P0-1
CURRENT BLOCKER: nenhum para a próxima unidade (WS auth é independente)
REMAINING DEPENDENCIES: KMS (B3), dataset OHLCV (B1), credenciais de exchange (B2)
NEXT IMPLEMENTATION UNIT: **P0-1 — autenticação de WebSocket sem token em query**
EXACT NEXT ACTION: editar `api/dependencies.py::authenticate_websocket` para
aceitar `Authorization: Bearer`, recusar `?token=` por default; ajustar
`tests/test_api.py` e adicionar teste negativo de query token.

## RECOVERY INSTRUCTIONS

1. `git clone https://github.com/Zenith-ZAi/ZIA-TRADER-v17.git && cd ZIA-TRADER-v17`
2. `git checkout fix/ai-model-contracts && git pull`
3. `bash scripts/sandbox/setup_environment.sh` (recria `.venv`, dependências e
   PostgreSQL; idempotente)
4. `bash scripts/sandbox/run_tests.sh regression` — esperado: 440 passed
5. Ler este arquivo e `ENGINEERING_PHASE_TRACKER.md`; retomar do
   `EXACT NEXT ACTION`.
6. Não reconstruir módulos já verificados; não descartar alterações não
   commitadas.

## Fatos do ambiente (para não redescobrir)

- Instalar com `uv pip sync --torch-backend cpu requirements.lock`
  (`pip install -r requirements.lock` falha por `torch==2.13.0+cpu`).
- `TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test`
- `pg_dump`/`pg_restore` exigem `/usr/lib/postgresql/16/bin` no `PATH`.
- Arquitetura `aarch64`: resultado local não substitui o CI `x86_64`.
