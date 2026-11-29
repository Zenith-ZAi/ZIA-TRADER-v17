# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-29T18:22Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — B8 decidido, B7 fechado, B3 implementado
LAST COMPLETED MODULE: `security/envelope_vault.py` + `security/kms_client.py`
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: `4ae8184` (unidade 8, AWS KMS) — CI verde: test 1m18s,
container 1m22s, CodeRabbit skipping; `mergeable=MERGEABLE`, `mergeStateStatus=CLEAN`
CURRENT BRANCH: `fix/ai-model-contracts`
WORKING TREE STATUS: limpo após o commit da unidade 8
MODIFIED FILES: nenhum pendente
TESTS PASSED: **470** · TESTS FAILED: 0 · TESTS XFAILED: **0**
TESTS BLOCKED: B1 dataset, B2 exchange, B3 homologação (boto3/store durável),
B4 Redis, B5 Docker, B6 treino, B8-multi (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **B3 (parcial)** — provedor decidido (AWS KMS), `KmsClient` e
`EnvelopeVault` implementados; falta `boto3` no lockfile, store durável,
integração com `execution/` e homologação contra KMS real.
REMAINING DEPENDENCIES: regeneração do lock com `boto3`, dataset OHLCV (B1),
credenciais (B2), decisão de merge do PR #39
NEXT IMPLEMENTATION UNIT: **B3-homologação** ou **B2** (credenciais), a critério
do proprietário; o merge do PR #39 aguarda autorização explícita
EXACT NEXT ACTION: aguardar decisão do proprietário entre (a) autorizar o squash
merge do PR #39 (estratégia em `docs/ENGINEERING_MERGE_STRATEGY_PR39.md`),
(b) adicionar `boto3` ao lock com regeneração validada, ou (c) iniciar B2.
Nada deve ser iniciado sem essa escolha.

## Decisões registradas

- **B8**: single-tenant explícito; `TENANT_MODE=multi` recusado em Settings e no
  startup. Ver `docs/ENGINEERING_DECISION_B8_TENANCY.md`.
- **B7**: advisory lock simétrico em `mark_rollback`; sem defeito reproduzível —
  defesa em profundidade, documentada como tal.
- **B3**: provedor **AWS KMS** escolhido; `KmsClient` + `EnvelopeVault`
  implementados e fail-closed. Pendências de homologação em
  `docs/ENGINEERING_DECISION_B3_VAULT.md`.

## RECOVERY INSTRUCTIONS

1. `git clone https://github.com/Zenith-ZAi/ZIA-TRADER-v17.git && cd ZIA-TRADER-v17`
2. `git checkout fix/ai-model-contracts && git pull`
3. `bash scripts/sandbox/setup_environment.sh`
4. `bash scripts/sandbox/run_tests.sh regression` — esperado: 470 passed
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
- `TENANT_MODE` só aceita `single`; não relaxar sem implementar B8-multi.
