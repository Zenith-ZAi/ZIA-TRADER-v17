# CURRENT_EXECUTION_STATE

Atualizado: **2026-12-03T04:20Z** · Sessão: Sandbox Manus (`sandbox:root`)

LAST COMPLETED PHASE: **6 (parcial, P0)** — B8 decidido, B7 fechado, B3 implementado,
B2 homologado na Spot Testnet, B4 fechado com Redis real
LAST COMPLETED MODULE: B1 — ingestão do arquivo público da Binance (94 ZIPs,
34.319 barras/símbolo, manifesto SHA-256) e treino real executado
LAST VERIFIED CHECKPOINT: `.engineering/checkpoints/` (mais recente)
LAST VERIFIED COMMIT: `5589339` em `master` (squash do PR #45, B6 + KMS + B1 spec);
tag `v0.2.0-eng-contracts-security` publicada em `2bd5f41`
CURRENT BRANCH: `feat/b3-closure-bss-gate` (a partir de `master`)
WORKING TREE STATUS: commit da unidade 12 (B1 ingestão)
MODIFIED FILES: nenhum pendente
TESTS PASSED: **545** · TESTS FAILED: 0 · TESTS XFAILED: **0**
TESTS BLOCKED: B5 Docker, B8-multi
(ver `ENGINEERING_BLOCKERS.md`)
CURRENT IMPLEMENTATION: encerrada; nada em andamento
CURRENT BLOCKER: **nenhum bloqueio de engenharia** — B3 fechado (auditoria `PASSED`,
integração real verde). Pendências de operação: migrar credencial para o cofre,
CloudTrail e rotação.
REMAINING DEPENDENCIES: permissões IAM/key policy do KMS (B3) e decisão sobre o
gap de 2023-03-24T13:00Z no dataset
NEXT IMPLEMENTATION UNIT: **B6 etapa 3** — meta-labeling/triple-barrier, rótulo com custo
embutido e walk-forward multi-símbolo (BTCUSDT + ETHUSDT) exigindo consistência por fold
EXACT NEXT ACTION: (1) migrar credencial de exchange para o `EnvelopeVault`
(`CREDENTIAL_VAULT_BACKEND=aws-kms`, `EXCHANGE_CREDENTIAL_SOURCE=vault`) e reexecutar a
sonda `scripts/homologation/b2_credentials_probe.py`;
(2) B6 etapa 3 — walk-forward multi-símbolo com exigência de consistência por fold
(o fold 3 de 2025 reprovou: BSS 0,0108, Sharpe 0,075);
(3) avaliar meta-labeling/triple-barrier como próxima família de modelo.

## B3 — FECHADO (2026-12-03)

- `DescribeKey` ok em `us-east-2`; auditoria `PASSED` (exit 0): encrypt 187 bytes, roundtrip,
  contexto errado rejeitado, store durável v1/v2 sem plaintext.
- `tests/test_aws_kms_integration.py`: 2 passed (antes `SKIPPED`).
- Defeito real corrigido: `AWS_REGION=us-east-1` × CMK `us-east-2` gerava `NotFoundException`;
  `AwsKmsClient.region_from_key_arn` torna o ARN a fonte de verdade (+5 testes).
- Evidência: `docs/ENGINEERING_B3_KMS_CLOSURE.md`.

## B6 — gate de skill ATIVADO (2026-12-03)

- `train_oos(min_brier_skill=0.02)` é o default; `max_brier=None` (registrado, não é gate).
- Walk-forward também avaliado por skill, com priors de treino por fold.
- Treino real: `rejected` com BSS 0,0035 (< 0,02) — reprova pelo motivo certo.
- Walk-forward h12: Sharpe médio 1,118 / pooled 1,379, BSS médio 0,0338, mas fold 3
  (2025) reprova (BSS 0,0108, Sharpe 0,075) → **não promovido**.

## B6 — estudo de calibração em dados reais

- Gate de Brier 0,2 é **matematicamente inatingível** em 3 classes: exige BSS 0,681.
- Baselines no teste: uniforme 0,6667; climatologia 0,6232; modelo 0,6254 → skill ~0,3%.
- Melhor experimento (features estendidas + isotônica): Brier 0,6216, BSS 0,0099, ECE 0,0213.
- Sharpe negativo em todas as 8 regras de posição (atrito de 15 bps × turnover 0,265/barra).
- Hipótese h12/±0,3% + confiança 0,55: Sharpe +0,52 em 1 de 12 configs — **não promovida**.
- Implementado (aditivo): `learning/probability_skill.py`, skill em `probability_metrics`,
  `train_oos(min_brier_skill=None)` e CLI; 8 testes novos.
- Evidência: `docs/ENGINEERING_B6_CALIBRATION_STUDY.md`.

## B1 — dataset ingerido (atualizado)

- 94 ZIPs de `data.binance.vision` (BTCUSDT+ETHUSDT, 1h, 2022-01→2025-11) em 176,7 s.
- 34.319 barras por símbolo, cobertura 0,999971, 1 gap compartilhado em
  `2023-03-24T13:00Z` (falha da exchange; não interpolado).
- Manifesto versionado: `data/manifests/binance_spot_1h_2022-01_2025-11.json`
  (SHA-256 por ZIP, por mês e por consolidado).
- Formato `.csv.gz` (sem `pyarrow` no lock); `load_ohlcv` foi estendido para aceitar.
- `train_oos` nos dados reais → `rejected` (F1 0,366; Sharpe 0,090; Brier 0,625).
- Evidência: `docs/ENGINEERING_B1_INGESTION_RUN.md`.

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
