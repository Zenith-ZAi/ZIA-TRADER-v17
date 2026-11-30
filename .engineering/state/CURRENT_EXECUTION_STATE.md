# CURRENT_EXECUTION_STATE

Atualizado: **2026-11-30T19:28Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — B8 decidido, B7 fechado, B3 implementado,
B2 homologado na Spot Testnet, B4 fechado com Redis real
LAST COMPLETED MODULE: B6 — harness de treino sintético determinístico; B3 com
credencial real (bloqueado por política IAM); spec do B1 proposta
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: `8b78c21` em `master` (squash do PR #44, B4 Redis);
tag `v0.2.0-eng-contracts-security` publicada em `2bd5f41`
CURRENT BRANCH: `feat/b6-harness-b1-spec` (a partir de `master`)
WORKING TREE STATUS: commit da unidade 11 (B6 + B3 política + B1 spec)
MODIFIED FILES: nenhum pendente
TESTS PASSED: **519** · TESTS FAILED: 0 · TESTS XFAILED: **0**
TESTS BLOCKED: B1 dataset, B3 homologação AWS KMS (política), B5 Docker,
B6 treino real, B8-multi (ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **B3 (código completo, homologação pendente)** — falta teste de
integração contra AWS KMS real, CloudTrail e plano de rotação assinado.
REMAINING DEPENDENCIES: permissões IAM/key policy do KMS (B3), confirmação da spec
B1 (fonte/instrumentos/timeframe/período)
NEXT IMPLEMENTATION UNIT: **B1 ingestão** (`scripts/dataset/fetch_binance_archive.py`
+ manifesto SHA-256) após confirmação da spec; B3 fecha ao aplicar as políticas
EXACT NEXT ACTION: (1) B3 — aplicar key policy + IAM policy de
`docs/ENGINEERING_B3_KMS_ACCESS_FIX.md` e rodar
`python scripts/homologation/aws_kms_audit.py` (esperado status PASSED, exit 0);
(2) B1 — confirmar a spec de `docs/ENGINEERING_B1_DATASET_SPEC.md` e implementar o
fetcher; (3) B6 — reexecutar o harness com o dataset real após B1.

## B3 — credencial real recebida (atualizado)

- Credencial AWS válida: conta `034926093592`, usuário `Manus-ZiaV17`, CMK em
  **us-east-2** (`AWS_REGION` do arquivo dizia us-east-1 — harness agora deriva
  a região do ARN).
- `DescribeKey`, `Encrypt`, `GenerateDataKey` → `AccessDeniedException`:
  falta permissão na key policy e/ou na IAM policy.
- Políticas exatas prontas em `docs/ENGINEERING_B3_KMS_ACCESS_FIX.md`.
- Credenciais em `~/.aws/credentials` e `/home/ubuntu/.zia/aws-kms.env` (600,
  fora do repositório). Nunca versionar.

## B6 — harness sintético (atualizado)

- `learning/synthetic_dataset.py`: gerador determinístico (seed → fingerprint
  SHA-256), invariantes OHLCV, grade UTC sem gaps.
- `scripts/homologation/b6_training_harness.py`: roda `train_oos` real com
  registry SQLite; `--repeat` compara fingerprint, decisão e F1.
- Evidência: seed 42 determinística (`PASSED`); seeds 1/2/3 rejeitadas pelo gate
  de calibração. Ver `docs/ENGINEERING_B6_TRAINING_HARNESS.md`.

## B1 — spec proposta (atualizado)

- `docs/ENGINEERING_B1_DATASET_SPEC.md`: Binance archive (`data.binance.vision`,
  HTTP 200 e download real validado), BTCUSDT+ETHUSDT, 1h, 2022-01→2025-11, UTC.
- Aguarda confirmação para implementar o fetcher e a ingestão.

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
