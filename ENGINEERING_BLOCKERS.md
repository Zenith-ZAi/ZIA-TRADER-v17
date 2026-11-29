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
| B2 | Homologação de exchange | Dependência externa | Credenciais de sandbox/testnet + critérios de homologação assinados | Gate de execução real permanece fechado |
| B3 | KMS para credenciais | Decisão de arquitetura | Provedor escolhido (AWS KMS/Vault/outro) | Vault não pode ser `APPROVED` |
| B4 | Redis ausente no Sandbox | Ambiente | Serviço Redis ou fakes formalizados | Lease/lock distribuído não validado em serviço real |
| B5 | Docker ausente no Sandbox | Ambiente | Docker daemon | Build de imagem validado apenas no CI |
| B6 | Treino pesado (LSTM/Transformer) | Recurso | VPS/GPU dedicada | Nenhum artefato neural aprovado |
| B7 | `mark_rollback` sem advisory lock | Risco residual de código | Teste de estresse que reproduza inconsistência | Nenhuma inconsistência observada; monitorar |
| B8 | **Isolamento cross-tenant nos endpoints de escrita** | Arquitetura | Mapear JWT (`iss`/`sub`) → `PrincipalV1`/`TenantMembershipV1` e propagar `account_id` por `ExecutionEngine`/`OrderManager`/`OCOManager`; decidir modo single-tenant explícito ou multi-tenant | Nenhum endpoint de `api/` consome `core/client_scope.py`; todo o caminho usa `account_id="default_account"` fixo. Qualquer usuário autenticado opera a mesma conta. `tests/test_tenant_isolation_api.py::test_two_principals_see_only_their_own_account` está `xfail(strict=True)` como prova documentada |

## Regras mantidas

- Bloqueio não é contornado com fixture, mock de mercado ou relaxamento de gate.
- Teste `SKIPPED` **não** conta como aprovado; por isso B1–B6 permanecem
  explicitamente abertos mesmo com suíte verde.
- Nenhum bloqueio autoriza habilitar live trading, autonomia, ensemble runtime ou
  ordens reais.
