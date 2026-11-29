# ENGINEERING_PHASE_TRACKER

Fonte autoritativa de progresso. Última atualização: **2026-11-29T17:08Z**.
Branch: `fix/ai-model-contracts` · HEAD de baseline: `581b9c6`.

Legenda de status (não intercambiáveis): `IMPLEMENTED` · `TESTED` · `VERIFIED` ·
`INTEGRATED` · `APPROVED` · `BLOCKED`.

| Fase | Escopo | Status | Evidência |
| --- | --- | --- | --- |
| **0** | Auditoria e baseline protegido | `VERIFIED` | `ENGINEERING_PROTECTED_BASELINE.md`, `ENGINEERING_COMPLETION_AUDIT.md`; contratos conferidos no código |
| **1** | Sandbox e infraestrutura de teste | `VERIFIED` | `SANDBOX_ENVIRONMENT_REPORT.md`; `uv pip sync` + `uv pip check` (119 pacotes); `compileall`; suíte completa reproduzível |
| **2** | Registry e PostgreSQL | `TESTED` (integração) / parcialmente `VERIFIED` | PostgreSQL 16.15 local; 440 testes passam; concorrência do registry coberta por 5 testes novos; backup/rollback `pg_dump`↔`pg_restore` executado |
| **3** | Dataset, features e ensemble ML | `BLOCKED` (dados) | Features/schema `v2` `VERIFIED`; treino OOS real exige dataset autorizado — ausente |
| **4** | Detector de regime | `TESTED` / `BLOCKED` (OOS real) | Validação OHLC `VERIFIED` no código; avaliação OOS com dados autorizados pendente |
| **5** | LSTM e Transformer | `IMPLEMENTED` / `BLOCKED` | Treinadores presentes; sem artefato `v2` aprovado; runtime desabilitado |
| **6** | Módulos críticos ausentes | `PARTIALLY_IMPLEMENTED` | 8 itens; ver `ENGINEERING_COMPLETION_AUDIT.md` §Fase 6 |
| **7** | Integração completa | `BLOCKED` | Depende de Fase 6 e de serviços externos (exchange, Redis, VPS) |

## Entregas verificadas nesta sessão (2026-11-29)

1. **Ambiente reprodutível**: `.venv` + `uv pip sync --torch-backend cpu`
   (idêntico ao CI), `uv pip check` sem conflitos.
2. **PostgreSQL local operante** (16.15) — desbloqueia 4 integrações antes
   `SKIPPED`. Suíte: **435 passed, 0 skipped** antes do novo unit; **440 passed**
   depois.
3. **Harness de sandbox versionado**: `scripts/sandbox/setup_environment.sh`,
   `run_tests.sh`, `checkpoint.py`.
4. **Integridade de concorrência do registry**: 5 testes novos em
   `tests/test_model_registry_concurrency.py` (ativação concorrente, registro
   idempotente, conflito de hash, e corrida perdida determinística).
5. **Correção de defeito real**: `register()` vazava `IntegrityError` bruto na
   corrida perdida; agora devolve a linha vencedora (hashes iguais) ou
   `ValueError` determinístico (hashes diferentes), sem duplicar métricas.
6. **P0-1 resolvido — WebSocket sem token em query**: `authenticate_websocket`
   aceita `Authorization: Bearer`, recusa `?token=` por default (401 + close
   1008) e só permite com `WS_ALLOW_QUERY_TOKEN=true` explícito. 4 testes novos;
   suíte **444 passed**.
7. **P0-3 executado e bloqueado (B8) — isolamento cross-tenant**: prova negativa
   em `tests/test_tenant_isolation_api.py`. Escrita sem autenticação é 401 e o
   payload de `/order` não troca a conta efetiva (invariantes que passam). A
   propriedade de isolamento **não** existe: `api/` não consome
   `core/client_scope.py` e todo o caminho usa `default_account` fixo; o teste
   correspondente é `xfail(strict=True)`. Bloqueio B8 registrado em
   `ENGINEERING_BLOCKERS.md` com pré-requisito de arquitetura.

## Próximas unidades (ordem recomendada)

1. **P0 — Vault de credenciais com KMS** (hoje inexistente em `security/`).
2. **P0 — Desbloquear B8**: decidir vínculo JWT → `PrincipalV1`/tenant e
   propagar `account_id` pela cadeia de execução (ou declarar modo single-tenant
   explícito e remover o `xfail`). Requer decisão do responsável.
3. **P1 — Writer financeiro autoritativo** e reconciliação multi-ativo.
4. **P2 — Observer contínuo e ponte multi-ativo.**
5. **Fase 3** só com dataset autorizado + proveniência + timezone/gaps.
