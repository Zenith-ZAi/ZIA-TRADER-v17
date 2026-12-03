# ENGINEERING_BLOCKERS

Registro de bloqueios reais, com o pré-requisito exato que falta. Atualizado
2026-11-29T17:09Z.

## Resolvidos

| Bloqueio | Resolução |
| --- | --- |
| Sem PostgreSQL no Sandbox (4 testes `SKIPPED`) | Instalado PostgreSQL 16.15, `zia_test` criado, `TEST_DATABASE_URL` ativo; suíte roda 440 testes com 0 skips |
| `pip install -r requirements.lock` falhava (`torch+cpu`) | Uso de `uv pip sync --torch-backend cpu`, igual ao CI |
| Estado de execução perdido entre sessões | `.engineering/state/` + `ENGINEERING_PHASE_TRACKER.md` versionados |
| Sem Redis no Sandbox (B4) | Instalado Redis 7.0.15; `scripts/sandbox/redis_local.sh` sobe instância em loopback; 11 testes de serviço real (`ZIA_REDIS_TEST_URL`, SKIPPED sem serviço) e correção do TOCTOU em `renew_lock`/`release_lock` via `EVAL` CAS |
| Sem dataset OHLCV autorizado (B1) | Ingerido o arquivo público da Binance: BTCUSDT+ETHUSDT, 1h, 2022-01→2025-11, 94 arquivos, 34.319 barras/símbolo, cobertura 0,999971, manifesto com SHA-256; `train_oos` executado nos dados reais (candidato rejeitado pelo gate de calibração) |

## Abertos

| ID | Bloqueio | Tipo | Pré-requisito exato | Impacto |
| --- | --- | --- | --- | --- |
| B2 | Homologação de exchange | **Fechado na Spot Testnet** (2026-11-30T04:43Z); resta migrar a credencial do `.env` para o cofre (B3) | Provedor de cofre ativo (AWS KMS) e `EXCHANGE_CREDENTIAL_SOURCE` sem override de ambiente | Tentativa 3: `time()` ok, saldos presentes, compra `19193747` e venda `19193751` `FILLED` (0,001 BTC), saldo final `9999.99999 USDT`, posição zerada; sonda de credencial 10/10 PASS. Demo Trading segue 451 por região (não bloqueia). Ver `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md` |
| B3 | KMS para credenciais | **FECHADO** (2026-12-03) — auditoria `PASSED` e 2 testes de integração real verdes | Migrar a credencial de exchange para o cofre (`EXCHANGE_CREDENTIAL_SOURCE=vault`) e planejar rotação/CloudTrail | `DescribeKey` ok; encrypt 187 bytes, roundtrip ok, contexto errado rejeitado, store durável v1/v2 sem plaintext; `NotFoundException` era região (`AWS_REGION=us-east-1` × CMK `us-east-2`) — `AwsKmsClient` agora deriva a região do ARN. Ver `docs/ENGINEERING_B3_KMS_CLOSURE.md` |
| B5 | Docker ausente no Sandbox | Ambiente | Docker daemon | Build de imagem validado apenas no CI |
| B6 | Treino sem dataset autorizado | **Pré-requisito leve entregue**; treino real segue bloqueado por B1 | Dataset OHLCV aprovado (B1) + hardware para treino de produção | Harness sintético determinístico (`learning/synthetic_dataset.py` + `scripts/homologation/b6_training_harness.py`) exercita treino/gates/registry; ver `docs/ENGINEERING_B6_TRAINING_HARNESS.md` |
| ~~B7~~ | `mark_rollback` sem advisory lock | Resolvido (defesa em profundidade) | — | Lock adicionado com a mesma ordem de aquisição de `activate` (linha → advisory). **Não há defeito reproduzível**: o teste de concorrência passa com e sem a mudança, porque os row locks já serializam. Registrado como simetria defensiva, não como correção de bug |
| B8-multi | **Multi-tenant** (isolamento por tenant) | Arquitetura | Provisionamento de tenant, backfill de dados legados, contrato de risco/ledger por tenant, revisão humana | Decisão de 2026-11-29: produto é **single-tenant explícito**; `TENANT_MODE=multi` é recusado em Settings e no startup. Multi-tenant segue não implementado e agora é impossível por construção. Ver `docs/ENGINEERING_DECISION_B8_TENANCY.md` |

## Regras mantidas

- Bloqueio não é contornado com fixture, mock de mercado ou relaxamento de gate.
- Teste `SKIPPED` **não** conta como aprovado; por isso B1–B6 permanecem
  explicitamente abertos mesmo com suíte verde.
- Nenhum bloqueio autoriza habilitar live trading, autonomia, ensemble runtime ou
  ordens reais.
