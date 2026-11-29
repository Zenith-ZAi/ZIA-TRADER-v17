# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-29T18:00Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — B8 decidido, B7 fechado, B3 iniciado
LAST COMPLETED MODULE: `security/credential_vault.py` (interface fail-closed)
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: HEAD da branch após o push desta sessão
CURRENT BRANCH: `fix/ai-model-contracts`
WORKING TREE STATUS: limpo após o commit de documentação
MODIFIED FILES: nenhum pendente
TESTS PASSED: **460** · TESTS FAILED: 0 · TESTS XFAILED: **0** (xfail removido)
TESTS BLOCKED: B1 dataset, B2 exchange, B3 KMS, B4 Redis, B5 Docker, B6 treino,
B8-multi (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **B3** — falta escolher o provedor KMS (AWS KMS, GCP KMS ou
Vault Transit). A opção "arquivo cifrado com chave em env" está recusada.
REMAINING DEPENDENCIES: decisão B3, dataset OHLCV (B1), credenciais (B2)
NEXT IMPLEMENTATION UNIT: **B3 — `EnvelopeVault` + `KmsClient` com `FakeKms`**
EXACT NEXT ACTION: criar `security/kms_client.py` (Protocol `KmsClient`,
`FakeKms` determinístico com auditoria em memória) e `security/envelope_vault.py`
(`EnvelopeVault(CredentialVault)` com AAD = `provider:name`, cache TTL curto,
`rotate(ref)` e invalidação por versão); testes em
`tests/test_envelope_vault.py` cobrindo: decrypt com AAD errado falha, cache
expira, rotação invalida cache, segredo nunca em log/repr, `build_vault`
retornando `EnvelopeVault` apenas quando houver `KmsClient` injetado.

## Decisões registradas

- **B8**: single-tenant explícito; `TENANT_MODE=multi` recusado em Settings e no
  startup. Ver `docs/ENGINEERING_DECISION_B8_TENANCY.md`.
- **B7**: advisory lock simétrico em `mark_rollback`; sem defeito reproduzível —
  defesa em profundidade, documentada como tal.
- **B3**: interface fail-closed pronta; provedor pendente. Opções e desenho
  mínimo em `docs/ENGINEERING_DECISION_B3_VAULT.md`.

## RECOVERY INSTRUCTIONS

1. `git clone https://github.com/Zenith-ZAi/ZIA-TRADER-v17.git && cd ZIA-TRADER-v17`
2. `git checkout fix/ai-model-contracts && git pull`
3. `bash scripts/sandbox/setup_environment.sh`
4. `bash scripts/sandbox/run_tests.sh regression` — esperado: 460 passed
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
