# ENGINEERING_DEPENDENCY_MAP

Mapa das dependências que governam a ordem de implementação. Baseado na árvore
real do repositório (232 arquivos `.py`) e nos testes existentes.

## Cadeia principal

```
Settings (config/settings.py)
  └─ DatabaseManager (database_manager.py)
       ├─ ModelRegistryStore (learning/model_registry.py)
       │    ├─ EnsembleModel (ai/ensemble_model.py)
       │    ├─ ModelDrift / model_drift_scheduler (learning/)
       │    └─ training_pipeline (learning/training_pipeline.py)
       ├─ EquityLedger (core/…)           ← writer financeiro autoritativo (P0/P1)
       ├─ FeedQuality / DataGap            ← observer contínuo (P1)
       └─ migrations/versions (Alembic)
  └─ API app factory (api/application.py)
       ├─ routers: auth, market, engines, operations, health
       ├─ dependencies: get_current_user, authenticate_websocket  ← P0
       └─ middleware: rate limit, CORS, request id
  └─ ExecutionEngine (execution/execution_engine.py)
       ├─ order_manager, oco_manager, live_authorization (gates)
       └─ adapters: binance, mt5, forex, fix, mainnet (fail-closed)
```

## Módulos e requisitos

| Módulo | Upstream | Downstream | Requisito externo | Estado |
| --- | --- | --- | --- | --- |
| `learning/model_registry.py` | `DatabaseManager`, `database.Model*` | ensemble runtime, drift, training | PostgreSQL para locks | `TESTED` (concorrência coberta) |
| `ai/feature_pipeline.py` | pandas/numpy | ensemble, training, dataset | nenhum | `VERIFIED` (contrato RSI/schema) |
| `core/regime_detector.py` | pandas | engine, model voting | dados OHLC válidos | `VERIFIED` (validação), OOS `BLOCKED` |
| `learning/training_pipeline.py` | features, dataset, registry | aprovação de modelo | **dataset OHLCV autorizado** | `BLOCKED` |
| `ai/price_lstm_model.py`, `price_transformer_model.py` | torch | ensemble | GPU/VPS para treino | `BLOCKED` (runtime) |
| `api/dependencies.py::authenticate_websocket` | `security/jwt_utils`, Settings | `/ws/dashboard` | nenhum | **`CRITICAL_SECURITY_GAP`** (token em query) |
| `api/routers/auth.py` | users store, JWT | toda a API | nenhum | `TESTED` |
| `core/client_scope.py` | JWT claims | routers/consultas | nenhum | `TESTED` |
| `execution/live_authorization.py` | Settings, risk | ExecutionEngine | aprovação humana | `TESTED` (gates) |
| `execution/binance_adapter.py` | ccxt | ExecutionEngine | credenciais + homologação | `BLOCKED` (homologação) |
| `core/reconciliation.py` | DB, exchange | ledger | exchange real | `PARTIALLY_IMPLEMENTED` |
| `security/` (vault KMS) | — | exchange adapters | KMS | **`MISSING`** |
| `monitoring/` | prometheus, OTEL | operação | coletor | `TESTED` |
| `migrations/` | Alembic | DB | PostgreSQL | `TESTED` (round-trip validado) |

## Sequência obrigatória

1. Settings e `DatabaseManager` (contrato de sessão/engine).
2. Migrations + registry (integridade transacional) — **feito nesta sessão**.
3. Features/schema e regime (contratos causais) — feito em 2026-11-28.
4. Dataset autorizado → treino → OOS → aprovação (bloqueado).
5. Segurança (JWT/WS/vault/tenant) antes de qualquer execução real.
6. Execution/adapters por último; gates permanecem fechados.

## Regras de bloqueio

- Nenhum módulo downstream é implementado sobre contrato instável.
- Segurança (Fase 6) tem precedência P0 mesmo estando listada depois.
- Ausência de dataset autorizado **não** é contornada com fixtures.
- Ausência de PostgreSQL era bloqueio; **resolvida** localmente em 2026-11-29.
