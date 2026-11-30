# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-30T05:41Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — B8 decidido, B7 fechado, B3 implementado,
B2 homologado na Spot Testnet, B4 fechado com Redis real
LAST COMPLETED MODULE: B4 — Redis 7.0.15 real no Sandbox, 11 testes de serviço
real e correção do TOCTOU de `renew_lock`/`release_lock` via `EVAL` CAS
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: `256c094` em `master` (squash do PR #43, homologação B2);
tag `v0.2.0-eng-contracts-security` publicada em `2bd5f41`
CURRENT BRANCH: `feat/b4-redis-real` (a partir de `master`)
WORKING TREE STATUS: commit da unidade 10 (B4 Redis real)
MODIFIED FILES: nenhum pendente
TESTS PASSED: **511** · TESTS FAILED: 0 · TESTS XFAILED: **0**
TESTS BLOCKED: B1 dataset, B3 homologação AWS KMS, B5 Docker, B6 treino,
B8-multi (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **B3 (código completo, homologação pendente)** — falta teste de
integração contra AWS KMS real, CloudTrail e plano de rotação assinado.
REMAINING DEPENDENCIES: `ZIA_AWS_KMS_KEY_ID` + credencial AWS (B3), dataset OHLCV
(B1), decisão de escopo de B1
NEXT IMPLEMENTATION UNIT: **B6 pré-requisito leve** (harness de treino com dados
sintéticos determinísticos) ou **B3** se a credencial AWS chegar; B1 depende de decisão
EXACT NEXT ACTION: (1) `bash scripts/sandbox/redis_local.sh start` e depois
`bash scripts/sandbox/run_tests.sh regression` (esperado 511 passed, 2 skipped);
(2) B3 — exportar `ZIA_AWS_KMS_KEY_ID` + credencial AWS e rodar
`python scripts/homologation/aws_kms_audit.py`; (3) B1 — decisão de
fonte/instrumento/timeframe para destravar Fases 3/4/5.

## B4 — Redis real (atualizado)

- Redis **7.0.15** instalado no Sandbox; `scripts/sandbox/redis_local.sh` sobe
  instância efêmera em `127.0.0.1:6379` (loopback, sem systemd).
- `tests/test_redis_real_service.py`: **11 testes**, gated por
  `ZIA_REDIS_TEST_URL` (11 SKIPPED sem serviço, CI intacto).
- Achado corrigido: `renew_lock`/`release_lock` usavam `GET` + `EXPIRE`/`DEL`,
  com janela TOCTOU que podia apagar o lock de outro dono; agora é `EVAL` CAS.
- `run_tests.sh` detecta Redis local e exporta a variável automaticamente.
- Evidência em `docs/ENGINEERING_B4_REDIS_HOMOLOGATION.md`.

## B2 — estado da homologação (atualizado)

- **Spot Testnet: APROVADO** em 2026-11-30T04:43Z — `time()` ok, saldos
  BNB/BTC/ETH/USDT presentes, compra e venda a mercado de 0,001 BTC ambas
  `FILLED`, saldo final `9999.99999 USDT`, posição zerada.
- Caminho de credencial do código validado (10/10 PASS), incluindo recusa em
  produção e fail-closed com cofre configurado.
- Demo Trading (`demo-api.binance.com`) segue **HTTP 451** por região do IP do
  Sandbox; não bloqueia B2, pois a Testnet é o alvo de homologação.
- Evidência completa em `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md` (tentativa 3).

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
