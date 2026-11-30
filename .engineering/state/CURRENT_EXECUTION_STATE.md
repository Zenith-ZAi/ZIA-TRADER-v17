# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-30T03:03Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — B8 decidido, B7 fechado, B3 implementado
LAST COMPLETED MODULE: `security/exchange_credentials.py` (B2) e cofre B3 durável
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: `2bd5f41` em `master` (squash do PR #39) — CI de `master`
verde; tag `v0.2.0-eng-contracts-security` publicada
CURRENT BRANCH: `feat/homologation-harness` (a partir de `master`)
WORKING TREE STATUS: limpo após o commit da unidade 8
MODIFIED FILES: nenhum pendente
TESTS PASSED: **500** · TESTS FAILED: 0 · TESTS XFAILED: **0**
TESTS BLOCKED: B1 dataset, B2 exchange, B3 homologação (boto3/store durável),
B4 Redis, B5 Docker, B6 treino, B8-multi (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **B3 (código completo, homologação pendente)** — falta teste de
integração contra AWS KMS real, CloudTrail e plano de rotação assinado.
REMAINING DEPENDENCIES: regeneração do lock com `boto3`, dataset OHLCV (B1),
credenciais (B2), decisão de merge do PR #39
NEXT IMPLEMENTATION UNIT: **B4** (Redis real no Sandbox) — prioridade recomendada
em `docs/ENGINEERING_BACKLOG_PRIORITY.md`; B2/B3 aguardam ação do proprietário
EXACT NEXT ACTION: (1) B2 — corrigir permissão/IP da chave de Testnet e reexecutar
`python teste_testnet.py`; (2) B3 — exportar `ZIA_AWS_KMS_KEY_ID` + credencial AWS e
rodar `python scripts/homologation/aws_kms_audit.py`; (3) B4 — instalar Redis e
trocar fakes por serviço real nos testes de lease/lock.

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
4. `bash scripts/sandbox/run_tests.sh regression` — esperado: 500 passed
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
