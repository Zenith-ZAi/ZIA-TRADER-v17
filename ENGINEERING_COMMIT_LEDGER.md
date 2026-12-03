# ENGINEERING_COMMIT_LEDGER

Registro de commits por unidade lógica validada. SHA preenchido após o push.

## Baseline herdado

| SHA | Escopo | Testes |
| --- | --- | --- |
| `a77d96f` | `test: configure pytest import path` | infra de descoberta |
| `581b9c6` | `fix: harden model feature and artifact contracts` (RSI, schema `v2`, bundle fail-closed, regime OHLC) | 435 passed com PostgreSQL local |

PR [#39](https://github.com/Zenith-ZAi/ZIA-TRADER-v17/pull/39) — `OPEN`,
`MERGEABLE`, base `master` `360073b`.

## Unidade 1 — 2026-11-29 — Harness de sandbox e estado persistente

**Escopo:** `scripts/sandbox/setup_environment.sh`, `scripts/sandbox/run_tests.sh`,
`scripts/sandbox/checkpoint.py`, `.engineering/` (state/checkpoints/logs),
`SANDBOX_ENVIRONMENT_REPORT.md`, `ENGINEERING_PHASE_TRACKER.md`,
`ENGINEERING_PROTECTED_BASELINE.md`, `ENGINEERING_COMPLETION_AUDIT.md`,
`ENGINEERING_DEPENDENCY_MAP.md`, `ENGINEERING_BLOCKERS.md`, este ledger.

**Por que:** cada sessão do Sandbox era reconstruída do zero, consumindo tokens
em redescoberta. O harness torna o ambiente reproduzível em um comando e o
estado auditável no Git.

**Validação:** `setup_environment.sh` executado (venv + `uv pip sync` + `uv pip
check` 119 pacotes + PostgreSQL); `run_tests.sh regression` executado;
`checkpoint.py` gerou checkpoint com hashes de arquivos protegidos.

## Unidade 2 — 2026-11-29 — Concorrência e idempotência do registry

**Arquivos:** `learning/model_registry.py`,
`tests/test_model_registry_concurrency.py`.

**Defeito:** na corrida entre dois `register()` da mesma versão, o perdedor
recebia `IntegrityError` cru (`duplicate key value violates unique constraint
"model_registry_version_key"`), vazando detalhe de schema e quebrando a
idempotência esperada.

**Correção:** captura `IntegrityError`, faz rollback e reconsulta a versão:
hashes iguais ⇒ devolve a linha vencedora (idempotente, sem duplicar métricas);
hashes diferentes ⇒ `ValueError("versão já registrada com hashes diferentes")`.
Se a linha não existir, re-levanta (fail-closed).

**Testes:** 5 casos contra PostgreSQL real — ativação concorrente com uma única
`active`, registro idêntico concorrente idempotente, conflito de hash, e dois
testes determinísticos de corrida perdida (hook em `Session.flush`).

**Regressão:** suíte completa **440 passed, 1 warning** (era 435).

**Contratos protegidos:** `artifact_sha256` inalterado; 3 parametrizações de
bundle incompleto continuam passando; nenhum limiar/sinal/permissão tocado.

## Unidade 3 — 2026-11-29 — WebSocket sem credencial em query string (P0)

**Arquivos:** `api/dependencies.py`, `config/settings.py`,
`tests/test_websocket_auth.py` (novo), `tests/test_api.py`.

**Gap:** `authenticate_websocket` aceitava o JWT apenas via `?token=` na URL —
credencial vaza em logs de proxy, histórico, Referer e telemetria.

**Correção:** header `Authorization: Bearer` como única via default; `?token=`
recusado com 401 e fechamento 1008; opt-in explícito via
`WS_ALLOW_QUERY_TOKEN=true` (default `false`). Validação JWT, `sub` e role de
trader preservadas.

**Testes:** 4 casos novos (header aceito; query recusada; sem header/header
inválido/scheme errado recusados; opt-in explícito aceito) + `tests/test_api.py`
migrado para header. Suíte completa: **444 passed, 1 warning**.

**Contratos preservados:** nenhum gate, limiar, risco, sizing ou permissão de
ordem alterado; live/autonomia/ensemble runtime seguem desabilitados.

## Unidade 4 — 2026-11-29 — Prova negativa de isolamento cross-tenant (P0-3)

**Arquivos:** `tests/test_tenant_isolation_api.py` (novo),
`scripts/sandbox/setup_environment.sh` (compileall sem `.venv`), documentos de
engenharia.

**Objetivo:** provar por teste se um principal autenticado consegue ler/escrever
dados de outro tenant nos endpoints de escrita.

**Resultado — o gate NÃO passa, e isso é o achado:**

- Passam (invariantes reais): escrita sem autenticação é 401 em `/order`,
  `/core/sync`, `/market-data/collect` e `/trading/start`; o payload de `/order`
  não altera `account_id` de `trading_engine`/`execution_engine`/`order_manager`
  nem cria estado em conta estrangeira.
- Falha (gap documentado): dois principais distintos leem a mesma conta. Teste
  `test_two_principals_see_only_their_own_account` marcado
  `xfail(strict=True)` — quando o isolamento existir, o XPASS obrigará revisão.
- Causa raiz: `api/` não consome `core/client_scope.py`; `account_id` é
  `"default_account"` fixo em `core/engine.py`, `execution/execution_engine.py`,
  `execution/order_manager.py`, `execution/oco_manager.py`, `core/manager.py` e
  `api/routers/operations.py`.

**Decisão:** não improvisar isolamento sobre o caminho de ordens. Registrado
como bloqueio **B8** com pré-requisito de arquitetura. Nenhum gate, limiar,
risco ou permissão alterado.

**Ambiente:** `scripts/sandbox/setup_environment.sh` reexecutado com EXIT 0
(4/4 etapas, 119 pacotes compatíveis, PostgreSQL operante).

## Unidade 5 — 2026-11-29 — Decisão B8: single-tenant explícito

**Arquivos:** `config/settings.py` (`TENANT_MODE`), `config/startup_validation.py`,
`tests/test_tenant_isolation_api.py`, `docs/ENGINEERING_DECISION_B8_TENANCY.md`.

**Decisão:** uma implantação por tenant. `TENANT_MODE` aceita apenas `single`;
`multi`/`shared` falham na validação de Settings e em
`validate_startup_configuration` (defesa em profundidade). O contrato de conta
compartilhada em single-tenant fica documentado e testado; o `xfail` anterior foi
removido, então a suíte não tem mais falha esperada.

**Por que não multi-tenant agora:** o motor híbrido (regras + ML) converge em um
único `OrderManager`/`ExecutionEngine`/`RiskGuard`/`EquityLedger`; introduzir
dimensão de tenant exigiria provisionamento, backfill de posições/ledger e
contrato de risco por tenant. Fazer isso por conveniência arriscaria misturar
P&L entre tenants — o dano que o isolamento deve evitar.

## Unidade 6 — 2026-11-29 — B7: simetria de lock no `mark_rollback`

**Arquivos:** `learning/model_registry.py`, `tests/test_model_registry_concurrency.py`.

**Mudança:** `mark_rollback` passa a adquirir `pg_advisory_xact_lock` na mesma
ordem de `activate` (linha → advisory). Teste novo dispara `activate(candidate)`
e `mark_rollback(active, backup)` em paralelo e exige exatamente uma versão
`active`, sem estado órfão.

**Honestidade técnica:** o teste **passa também sem a mudança** — os row locks já
serializam o caso. Não há defeito reproduzível; a mudança é defesa em
profundidade e consistência de ordem de aquisição, registrada como tal (não como
correção de bug).

## Unidade 7 — 2026-11-29 — B3: interface de cofre fail-closed

**Arquivos:** `security/credential_vault.py` (novo), `config/settings.py`
(`CREDENTIAL_VAULT_*`), `tests/test_credential_vault.py` (novo).

**Escopo entregue:** contrato `CredentialVault`/`CredentialRef`, erros sem valor
de segredo, `UnavailableVault` (default), `InMemoryVault` (somente teste, com
opt-in explícito e proibido em produção/staging) e `build_vault` fail-closed para
`none`, `kms` e backend desconhecido.

**Não entregue (B3 aberto):** backend KMS real, envelope encryption, rotação,
auditoria de acesso e integração com `execution/`. Credenciais de exchange
continuam vindo de Settings/env; nenhuma delas foi movida ou logada.


## Unidade 8 — 2026-11-29 — B3: AWS KMS + EnvelopeVault

**Arquivos:** `security/kms_client.py` (novo), `security/envelope_vault.py` (novo),
`security/credential_vault.py` (`build_vault` → `aws-kms`), `config/settings.py`
(`CREDENTIAL_VAULT_KMS_REGION`, `CREDENTIAL_VAULT_CACHE_TTL_SECONDS`),
`tests/test_envelope_vault.py` (novo), `tests/test_credential_vault.py`.

**Provedor:** AWS KMS (opção A da decisão B3).

**Entregue:** `KmsClient` (Protocol), `FakeKms` determinístico com amarração de
contexto via HMAC, `AwsKmsClient` com import tardio de `boto3` e erros
normalizados sem vazar plaintext; `EnvelopeVault` com `EncryptionContext` =
`provider`/`credential`, cache com TTL e invalidação por versão, `put`/`rotate`/
`resolve`/`status` sem expor segredo, e store de ciphertext plugável.

**Testes (10):** roundtrip com contexto correto; falha com contexto trocado;
blob movido entre credenciais falha; cache evita decrypt repetido e expira por
TTL; rotação incrementa versão e invalida cache; `rotate` exige credencial
existente; `build_vault` falha fechado sem chave e sem `boto3`; `kms` genérico
aponta para `aws-kms`; wrapper AWS envia `EncryptionContext` e não vaza erro.

**Ainda aberto (B3):** `boto3` não está no lockfile (mudança de dependência
exige regeneração validada), store de ciphertext é de processo (não durável),
sem teste de integração com KMS real e sem integração com `execution/`.
Suíte: **470 passed, 0 failed, 0 xfail**.

## Unidade 9 — 2026-11-29 — B3: boto3 no lock e store durável

**Arquivos:** `requirements.txt`, `requirements.lock` (regenerado com o comando
documentado no cabeçalho), `database.py` (`CredentialCiphertextV1`),
`migrations/versions/d4b8f1c7a2e5_credential_ciphertext_v1.py`,
`security/envelope_vault.py` (`SqlCiphertextStore`,
`build_sql_ciphertext_store`, normalização de erro de store),
`security/kms_client.py` (cliente boto3 com falha fechada),
`security/credential_vault.py` (store por configuração), `config/settings.py`
(`CREDENTIAL_VAULT_STORE_BACKEND`), `tests/test_ciphertext_store.py` (12),
`tests/test_envelope_vault.py`, `tests/test_client_scope.py`.

**Dependência:** `boto3==1.43.62` já constava em `requirements.constraints.txt`;
passou a ser declarado em `requirements.txt`. Lock regenerado com
`uv pip compile requirements.txt -c requirements.constraints.txt --python-version 3.12
--torch-backend cpu --universal --emit-index-url --generate-hashes`, +28 linhas
(boto3, botocore, s3transfer, jmespath) e uma reflow cosmética de marker do
`uvloop` (semanticamente idêntica). Instalado com `uv pip sync --torch-backend cpu`.

**Store durável:** tabela `credential_ciphertext_v1` sem coluna de plaintext,
unique `(provider, credential)`, `version >= 1`, ciphertext não vazio. `put` usa
`SELECT ... FOR UPDATE` e incrementa versão; corrida de inserção inicial é
resolvida por retry em `IntegrityError`. Downgrade recusa tabela com linhas.

**Achados de auditoria:** (1) erro de banco vazava como `OperationalError` cru —
agora normalizado em `VaultError`; (2) o teste herdado
`test_build_vault_aws_kms_is_fail_closed_without_key_or_boto3` passava por
acidente (backend default `none`) e foi reescrito para exercitar AWS KMS;
(3) `Settings` resolve `os.getenv` no import, então testes devem injetar
configuração explicitamente.

Suíte: **483 passed, 0 failed, 0 xfail**.

## Unidade 10 — 2026-11-30 — B2: credencial de exchange via cofre

**Arquivos:** `security/exchange_credentials.py` (novo),
`execution/binance_adapter.py`, `execution/market_connector.py` (`CCXTAdapter`),
`config/settings.py` (`EXCHANGE_CREDENTIAL_SOURCE`, `EXCHANGE_CREDENTIAL_PROVIDER`),
`config/startup_validation.py` (gate de produção),
`tests/test_exchange_credentials.py` (17), `docs/ENGINEERING_B2_EXCHANGE_CREDENTIALS.md`.

**Regra:** cofre configurado manda e erro de cofre nunca cai para ambiente;
ambiente só em desenvolvimento e rotulado `source="environment"`; produção/
staging sem cofre recusa; `required=False` mantém leitura pública sem relaxar
as regras. Erros traduzidos para `BinanceAdapterError`/`MarketConnectorError`,
sem valor de segredo em mensagem.

**Gate de startup:** em produção/staging com `BINANCE_MODE` em testnet/demo/live,
`CREDENTIAL_VAULT_BACKEND` é obrigatório e `EXCHANGE_CREDENTIAL_SOURCE=environment`
é recusado. `BINANCE_MODE=simulated` não exige cofre.

**Pendente (externo):** checklist de 8 itens de homologação, incluindo conta
testnet, chaves no cofre, janela, limites de risco, reconciliação, observabilidade,
rollback e assinatura do proprietário. Gate de execução real permanece fechado.

Suíte: **500 passed, 0 failed, 0 xfail**.

## Unidade 11 — 2026-11-30 — Squash merge do PR #39

**PR:** #39 `fix/ai-model-contracts` → `master`, 14 commits, 50 arquivos,
+3942/−23. Checks finais no head `f1cd3f8`: `test` 1m31s, `container` 1m18s,
CodeRabbit `skipping`; `mergeable=MERGEABLE`, `mergeStateStatus=CLEAN`.

**Merge:** squash em 2026-11-30T01:25:25Z, commit `2bd5f41`
(`feat: contratos de modelo, harness de engenharia e hardening de seguranca (#39)`).
Branch `fix/ai-model-contracts` **mantida** (`delete_branch_on_merge=false`),
como decidido na estratégia. Tag `v0.2.0-eng-contracts-security` publicada no
commit do merge.

**Pós-merge verificado:** CI em `master` no SHA `2bd5f41` = `success`
(run 46334797829). Nenhum gate de execução foi aberto pelo merge: live trading,
autonomia, neural/ensemble runtime, ordens reais e multi-tenant seguem fechados.

**Observação:** este registro é documentação; o código já está em `master`.

## Unidade 12 — 2026-11-30 — Harness de homologação (B2/B3) e revisão de backlog

**Arquivos:** `teste_testnet.py`, `scripts/homologation/aws_kms_audit.py`,
`tests/test_aws_kms_integration.py` (gated), `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md`,
`docs/ENGINEERING_B3_KMS_AUDIT.md`, `docs/ENGINEERING_BACKLOG_PRIORITY.md`.

**B2 (tentativa 1):** guarda de endpoint e `time()` ok; `account()` recusado com
401/-2015. Diagnóstico: assinatura própria reproduz a recusa (não é o conector),
offset de relógio −277 ms, IP de saída `37.142.149.243`, demo/mainnet com HTTP
451. Nenhuma ordem enviada; B2 permanece aberto.

**B3 (auditoria):** harness com 5 verificações (DescribeKey, roundtrip, contexto
errado, store durável com rotação, ausência de plaintext no banco) e teste de
integração gated. Execução retornou `BLOCKED` (`exit=2`) porque o Sandbox não tem
credencial AWS; testes ficam `SKIPPED` com razão explícita — pular não aprova.

**Backlog:** B1 é o gargalo de valor (trava Fases 3/4/5); B4 é o melhor retorno
por esforço (Redis no próprio Sandbox, sem credencial); B6 depende de B1 +
hardware; B8-multi segue fechado por decisão de produto.

Suíte: 500 passed + 2 skipped (gated por credencial AWS).

## Unidade 13 — 2026-11-30 — B2 tentativa 2 (Demo Trading) e bundle portátil

**Arquivos:** `teste_testnet.py` (guarda aceita Spot Testnet e Demo Trading,
nunca `api.binance.com`), `scripts/homologation/run_smoke.sh` (venv isolado),
`docs/ENGINEERING_B2_HOMOLOGATION_RUN.md` (tentativa 2).

**Resultado:** `demo-api.binance.com` responde **HTTP 451** inclusive em
`/api/v3/time` público — bloqueio por IP/região, independente de User-Agent, sem
IPv6 disponível e sem segundo ambiente autorizado (`manus-device` lista apenas o
Sandbox). As chaves novas, testadas contra a Testnet, retornam 401/-2015 (são do
ambiente demo). Nenhuma ordem enviada; B2 aberto.

**Caminhos:** (A) chaves de Spot Testnet com permissões e IP liberados; (B)
executar `run_smoke.sh` em host de região permitida.

Suíte: 500 passed, 2 skipped (inalterada; apenas script e docs).

## Unidade 9 — 2026-11-30 — B2 homologado na Spot Testnet (tentativa 3)
**Arquivos:** `scripts/homologation/b2_credentials_probe.py` (sonda de credencial
e de endpoint, somente leitura), `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md`
(tentativa 3), `.engineering/state/CURRENT_EXECUTION_STATE.md`,
`ENGINEERING_BLOCKERS.md`.
**Credencial:** chaves de Spot Testnet (64/64) importadas para `.env` (modo 600,
ignorado pelo Git) por `.engineering/import_testnet_env.py`, que valida host
(`testnet.binance.vision`), esquema HTTPS e tamanho — sem eco de valores.
**Resultado:** `time()` ok (`serverTime=1796013776047`); saldos BNB=1, BTC=1,
ETH=1, USDT=10000; compra a mercado 0,001 BTC `FILLED` (`orderId=19193747`,
`quoteQty=60.27401000`); venda a mercado 0,001 BTC `FILLED`
(`orderId=19193751`, `quoteQty=60.27400000`); saldo final `9999.99999 USDT`;
posição zerada. Sonda de credencial: 10/10 PASS, incluindo recusa em produção,
fail-closed com cofre configurado e `repr`/`describe` sem segredo.
**Decisão:** B2 fechado na Testnet; a pendência restante é operacional
(credencial no cofre B3), não de código.
Suíte: 500 passed, 2 skipped.

## Unidade 10 — 2026-11-30 — B4: Redis real e correção TOCTOU dos locks
**Arquivos:** `scripts/sandbox/redis_local.sh` (start/stop/status/url),
`tests/test_redis_real_service.py` (11 testes gated por `ZIA_REDIS_TEST_URL`),
`infra/redis_cache.py` (`EVAL` compare-and-swap em `renew_lock`/`release_lock`),
`scripts/sandbox/run_tests.sh` (detecção automática do Redis local),
`docs/ENGINEERING_B4_REDIS_HOMOLOGATION.md`.
**Ambiente:** Redis 7.0.15 instalado via apt no Sandbox, instância efêmera em
`127.0.0.1:6379` (loopback, sem systemd, dados em `/tmp/zia-redis`).
**Achado:** `GET` + `EXPIRE`/`DEL` abria janela em que o TTL expirava e o `DEL`
do dono antigo apagava o lock recém-adquirido por outro dono. Corrigido com
compare-and-swap atômico no servidor; fallback em memória mantém o caminho
antigo, e falha de `EVAL` é fail-closed (nunca cai para o caminho não atômico).
**Resultado:** 11 passed no arquivo isolado (11 skipped sem a variável);
suíte completa **511 passed, 2 skipped** com Redis e PostgreSQL reais.

## Unidade 11 — 2026-11-30 — B3 (credencial real, bloqueio de política) + B6 (harness sintético) + B1 (spec)
**Arquivos:** `scripts/homologation/aws_kms_audit.py` (região derivada do ARN e
código de erro na falha), `tests/test_kms_audit_region.py` (3 testes),
`learning/synthetic_dataset.py`, `scripts/homologation/b6_training_harness.py`,
`tests/test_b6_synthetic_harness.py` (5 testes),
`docs/ENGINEERING_B3_KMS_ACCESS_FIX.md`, `docs/ENGINEERING_B6_TRAINING_HARNESS.md`,
`docs/ENGINEERING_B1_DATASET_SPEC.md`.
**B3:** credencial AWS carregada em `~/.aws` e `/home/ubuntu/.zia/aws-kms.env`
(modo 600, fora do repositório). `sts:GetCallerIdentity` ok (conta `034926093592`,
usuário `Manus-ZiaV17`); `DescribeKey`/`Encrypt`/`GenerateDataKey` retornam
`AccessDeniedException` na região correta (`us-east-2`, derivada do ARN). Bloqueio
é de política, não de código; políticas exatas (key policy + IAM) documentadas.
**B6:** gerador sintético determinístico (fingerprint SHA-256, invariantes OHLCV,
grade UTC sem gaps) e harness que roda `train_oos` real com registry SQLite;
duas execuções com seed 42 produzem fingerprint, decisão e F1 idênticos
(`deterministic=true`, `gates_consistent=true`); três seeds independentes são
rejeitadas pelo gate de calibração, mostrando que o gate não é carimbo.
**B1:** spec proposta com evidência de acesso — `data.binance.vision` responde 200
e o download real de `BTCUSDT-1h-2025-01.zip` trouxe 744 barras, enquanto
`api.binance.com` segue 451. Aguarda confirmação de fonte/instrumentos/timeframe/período.
Suíte: 519 passed, 2 skipped.

## Unidade 12 — 2026-11-30 — B1: ingestão do arquivo público da Binance
**Arquivos:** `scripts/dataset/fetch_binance_archive.py`, `tests/test_b1_archive_fetcher.py`
(11 testes), `ai/train_ensemble.py` (loader aceita `.csv.gz`), `.gitignore`
(`data/raw/`), `docs/ENGINEERING_B1_INGESTION_RUN.md`,
`docs/ENGINEERING_B1_DATASET_SPEC.md` (status executado),
`data/manifests/binance_spot_1h_2022-01_2025-11.json`.
**Execução:** 94 ZIPs (2 símbolos × 47 meses) em 176,7 s; BTCUSDT e ETHUSDT com
34.319 barras cada, cobertura 0,999971 e 1 gap compartilhado
(`2023-03-24T13:00Z`, falha da exchange, documentada e não interpolada);
`dataset_sha256` por símbolo no manifesto.
**Achado:** `load_ohlcv` só aceitava `.csv`/`.parquet` — o dataset ingerido em
`.csv.gz` (formato padrão, pois `pyarrow` não está no lock) não era consumível;
loader estendido e coberto por teste.
**Aceitação:** `train_oos` sobre BTCUSDT (34.319 barras) → `rejected`
(F1 0,366; Sharpe 0,090; Brier 0,625; ECE 0,035), sem artefato persistido.
O gate barra candidato descalibrado em dados reais.
**Validação Testnet (repetida):** compra `19512358` e venda `19512375` `FILLED`
(0,001 BTC), saldo final `9999.99998 USDT`; sonda de credencial 10/10 PASS.
**B3:** auditoria reexecutada — segue `AccessDeniedException` em `us-east-2`
(políticas ainda não aplicadas na AWS).
Suíte: 530 passed, 2 skipped.

## Unidade 13 — segurança da conexão e estudo de calibração (2026-12-01)

**Escopo:** laudo de segurança da conexão com a exchange, estudo de calibração/features
no BTCUSDT real e métrica de skill de Brier (aditiva).
**Segurança:** 0 ocorrências dos segredos em 13,66 MB de histórico Git; `.env` `600` e
ignorado (rastreado apenas em `a074b02`, com placeholders, removido em `a020497`);
sem `verify=False`; host fixado; mainnet atrás de gate duplo. Repositório é **público**
e o IP de egresso é dinâmico — ambos registrados como risco operacional.
**Achado B6:** gate `brier < 0,2` exige BSS 0,681 em 3 classes (inatingível). Baselines:
uniforme 0,6667; climatologia 0,6232; modelo 0,6254 (skill ~0,3%). Melhor experimento
(features estendidas + isotônica): Brier 0,6216, BSS 0,0099, ECE 0,0213.
**Sharpe:** negativo em todas as 8 regras de posição testadas (atrito 15 bps × turnover
0,265/barra). Hipótese h12/±0,3% + confiança 0,55 dá +0,52 em 1 de 12 configs, sem
walk-forward — registrada, **não promovida**.
**Código:** `learning/probability_skill.py` (novo), skill em `probability_metrics`
(`reference_priors` sem vazamento), `train_oos(min_brier_skill=None)` + CLI, evidência
do B1 com BSS; 8 testes novos. Nenhum gate foi afrouxado.
**B3:** auditoria reexecutada — segue `AccessDeniedException` em `us-east-2`.
Suíte: 538 passed, 2 skipped.

## Unidade 14 — B3 fechado e gate de skill ativado (2026-12-03)

**B3 FECHADO:** `DescribeKey` responde em `us-east-2`; `aws_kms_audit.py` retorna `PASSED`
(exit 0) com encrypt 187 bytes, roundtrip, contexto errado rejeitado e store durável v1/v2
sem plaintext; `tests/test_aws_kms_integration.py` 2 passed (antes `SKIPPED`).
**Defeito real:** `AWS_REGION=us-east-1` contra CMK em `us-east-2` produzia
`NotFoundException`; `AwsKmsClient.region_from_key_arn` faz o ARN vencer o ambiente
(+5 testes de regressão em `tests/test_kms_region_resolution.py`).
**Gate:** aprovado pelo usuário; `min_brier_skill=0.02` passa a ser default e
`max_brier=None` (Brier registrado, não gate); walk-forward também medido por skill.
Treino real: `rejected` com BSS 0,0035.
**Walk-forward h12:** Sharpe médio 1,118 e pooled 1,379, BSS médio 0,0338, 3/3 folds
positivos, mas apenas o fold 2 tem p<0,05 e o fold 3 (2025) reprova em BSS (0,0108) e
Sharpe (0,075) → **não promovido**. Erro de anualização (sqrt(8760) em amostragem de 12 h)
detectado e corrigido: inflava o Sharpe em 3,46×.
Suíte: 545 passed, 2 skipped.
