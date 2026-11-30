# ENGINEERING_BLOCKERS

Registro de bloqueios reais, com o pré-requisito exato que falta. Atualizado
2026-11-29T17:09Z.

## Resolvidos

| Bloqueio | Resolução |
| --- | --- |
| Sem PostgreSQL no Sandbox (4 testes `SKIPPED`) | Instalado PostgreSQL 16.15, `zia_test` criado, `TEST_DATABASE_URL` ativo; suíte roda 440 testes com 0 skips |
| `pip install -r requirements.lock` falhava (`torch+cpu`) | Uso de `uv pip sync --torch-backend cpu`, igual ao CI |
| Estado de execução perdido entre sessões | `.engineering/state/` + `ENGINEERING_PHASE_TRACKER.md` versionados |

## Abertos

| ID | Bloqueio | Tipo | Pré-requisito exato | Impacto |
| --- | --- | --- | --- | --- |
| B1 | Dataset OHLCV autorizado | Dependência externa | Fonte aprovada + instrumento, timeframe, timezone, política de gaps e período | Fase 3/5 não avança; nenhuma promoção de modelo |
| B2 | Homologação de exchange | Duas tentativas executadas; bloqueio externo | (A) chave de **Spot Testnet** com leitura/spot e IP `37.142.149.243` liberado — funciona deste Sandbox; ou (B) host em região permitida pela Binance para o **Demo Trading** | Tentativa 1: `account()` 401/-2015 na Testnet (chave). Tentativa 2: `demo-api.binance.com` retorna **HTTP 451** até em endpoint público (bloqueio regional do IP do Sandbox; sem IPv6 e sem segundo ambiente). Nenhuma ordem enviada. Ver `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md` |
| B3 | KMS para credenciais | Código completo; auditoria externa bloqueada | `ZIA_AWS_KMS_KEY_ID` + credencial AWS com `kms:Encrypt/Decrypt/DescribeKey`, CloudTrail de eventos de dados e plano de rotação assinado | Harness `scripts/homologation/aws_kms_audit.py` (5 verificações) e `tests/test_aws_kms_integration.py` (gated, 2 `SKIPPED`) prontos; execução retornou `BLOCKED` por ausência de credencial AWS no Sandbox. Ver `docs/ENGINEERING_B3_KMS_AUDIT.md` |
| B4 | Redis ausente no Sandbox | Ambiente | Serviço Redis ou fakes formalizados | Lease/lock distribuído não validado em serviço real |
| B5 | Docker ausente no Sandbox | Ambiente | Docker daemon | Build de imagem validado apenas no CI |
| B6 | Treino pesado (LSTM/Transformer) | Recurso | VPS/GPU dedicada | Nenhum artefato neural aprovado |
| ~~B7~~ | `mark_rollback` sem advisory lock | Resolvido (defesa em profundidade) | — | Lock adicionado com a mesma ordem de aquisição de `activate` (linha → advisory). **Não há defeito reproduzível**: o teste de concorrência passa com e sem a mudança, porque os row locks já serializam. Registrado como simetria defensiva, não como correção de bug |
| B8-multi | **Multi-tenant** (isolamento por tenant) | Arquitetura | Provisionamento de tenant, backfill de dados legados, contrato de risco/ledger por tenant, revisão humana | Decisão de 2026-11-29: produto é **single-tenant explícito**; `TENANT_MODE=multi` é recusado em Settings e no startup. Multi-tenant segue não implementado e agora é impossível por construção. Ver `docs/ENGINEERING_DECISION_B8_TENANCY.md` |

## Regras mantidas

- Bloqueio não é contornado com fixture, mock de mercado ou relaxamento de gate.
- Teste `SKIPPED` **não** conta como aprovado; por isso B1–B6 permanecem
  explicitamente abertos mesmo com suíte verde.
- Nenhum bloqueio autoriza habilitar live trading, autonomia, ensemble runtime ou
  ordens reais.
