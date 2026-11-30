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
| B2 | Homologação de exchange | Integração pronta; homologação externa pendente | Conta testnet/demo, chaves provisionadas no cofre, janela e critérios assinados (checklist de 8 itens em `docs/ENGINEERING_B2_EXCHANGE_CREDENTIALS.md`) | Credencial resolvida por `security/exchange_credentials.py` (cofre manda, ambiente só em dev, produção recusa ambiente); startup recusa produção sem cofre quando `BINANCE_MODE` é testnet/demo/live |
| B3 | KMS para credenciais | Implementação completa em código, homologação pendente | Teste de integração contra AWS KMS real (conta/credencial), CloudTrail habilitado e plano de rotação assinado | `boto3` no lockfile (hash-pinned), store durável `credential_ciphertext_v1` com migração e downgrade bloqueado. Cofre segue não `APPROVED`; nenhuma credencial real foi provisionada |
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
