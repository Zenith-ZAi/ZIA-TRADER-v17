# ENGINEERING B7 — INTEGRATION MATRIX

Data: 2026-12-11 · Sandbox Manus · sem commit/push/deploy.

## 1. Leitura da matriz

Esta matriz relaciona cada componente exigido pela B7 ao código real, ao
contrato exercitado e à evidência obtida. `PASSED` significa que o caminho foi
executado no Sandbox com código real e limite controlado. `PARTIAL` significa
que o componente existe e foi testado, mas uma dependência externa não foi
exercitada nesta execução. `NOT EXERCISED` não é aprovação.

Antes da B7, B1–B6 já haviam consolidado: dataset real certificado, Testnet,
KMS, identidade/RLS, motor de decisão, ledger, risco e treino neural com gates.
A B7 conectou essas peças em um fluxo funcional observável.

## 2. Matriz principal

| Componente | Implementação real | Contrato exercitado | Evidência | Estado |
| --- | --- | --- | --- | --- |
| Runtime da aplicação | `api/application.py`, `api/application_runtime.py` | Lifespan, `DatabaseManager`, `TradingManager`, Redis | `core_runtime_started` 3.487 ms | PASSED |
| Frontend | `web/index.html`, `styles.css`, `app.js` | `/ui`, assets, login, dashboard | `frontend_index_served`, `frontend_asset_served` | PASSED |
| Backend HTTP | FastAPI 0.111.0 | `/healthz`, `/status`, `/market`, `/logs`, `/order` | 25 checks funcionais | PASSED |
| Autenticação | `/token`, JWT, escopo de usuário | Login e 401 sem token | `status_requires_authentication` | PASSED |
| Sessão/token no cliente | `web/app.js` | Token apenas em memória | teste estático de ausência de storage | PASSED |
| Banco relacional | SQLAlchemy 2.0; SQLite no harness; PostgreSQL na suíte | Persistência de ordem, posição e ledger | `position_survives_runtime_restart` | PASSED |
| Migrações | Alembic; heads B4/B5 | Aplicadas no ambiente de teste | suíte de migração existente | PASSED |
| Redis | Redis 7 | Health e backend persistente | `redis_health` `persistent=true` | PASSED |
| Rate limit | Redis Lua atômico, fallback local | Regressão B4-RL | testes B4 | PASSED (regressão) |
| Worker/ingestão | `market_data` collector | `/market-data/collect`, provider `binance_public` | 19 candles persistidos | PASSED |
| Feed público real | Binance Spot REST | BTC/USDT 1h | `b7_data_integrity.json` HTTP 200 | PASSED |
| Dataset B1 | CSV.GZ + manifesto | BTCUSDT/ETHUSDT, hashes canônicos | 34.319 barras, cobertura 0,999971 | PASSED |
| Feature engineering | features causais B5/B6 | Schema `ohlcv_features_v2` | experimento B7 | PASSED (limitado) |
| Transformer | PyTorch CPU | Treino e inferência de validação | 2 épocas, teste 0,4845 | REJECTED |
| LSTM | PyTorch CPU | Treino e inferência de validação | 2 épocas, teste 0,4907 | REJECTED |
| Ensemble | Random Forest + XGBoost | Treino e validação temporal | teste 0,4366; treino 0,9932 | REJECTED |
| Model voting | `decision`/ensemble runtime | Votação com modelos não prontos | HOLD `no_ready_models` | PASSED (fail-closed) |
| Decision Snapshot | Motor de decisão | Ação, confiança, qualidade de dados | HOLD 0,5554; `data_quality.valid=true` | PASSED |
| RiskManager | Limites diário/semanal/mensal | `period_risk` na ordem | `within_limits` | PASSED |
| OrderManager | `execution/order_manager.py` | BUY/SELL pendente, confirmação, dedupe | evidência funcional | PASSED |
| Exchange adapter | `SimulatedExchangeAdapter` | Compra/venda, saldo, taxas | dois fills simulados | PASSED |
| Posições | Persistência + restart | Posição BTC 0,075 | antes/depois do restart = 1 | PASSED |
| Ledger | `position_ledger_v1`/`position_fill_v1` | Equity e fills após fechamento | `complete=true` | PASSED |
| Auditoria/logs | `/logs` + eventos persistidos | Consulta autenticada | `logs_endpoint` 200 | PASSED |
| Kill switch/live gates | Settings + ExecutionEngine | Flags efetivas | `live_kill_switch=true`, live=false | PASSED |
| KMS real | AWS KMS | Integração B4 | 4 testes SKIPPED nesta execução | NOT EXERCISED |
| Binance Testnet real | Adapter Testnet | Integração B4/B5 | 4 testes SKIPPED nesta execução | NOT EXERCISED |
| Browser E2E | Chromium presente | Sem Playwright/Selenium | não executado | NOT EXERCISED |

## 3. Contratos de API relevantes

| Rota | Método | Uso na B7 | Verificação |
| --- | --- | --- | --- |
| `/ui`, `/ui/`, `/ui/{path}` | GET | Servir frontend | 200 e `text/html`; traversal bloqueado |
| `/healthz` | GET | Saúde do runtime | 200, exchange conectada |
| `/token` | POST | Login | token emitido; 401 sem auth |
| `/status` | GET | Dashboard | 200, saldo 10.000 USDT |
| `/market` | GET | Mercado | 200, contrato simulado |
| `/core/analyze` | POST | Análise | HOLD, confiança 0,5554 |
| `/logs` | GET | Auditoria | 200 |
| `/order` | POST | Ordem manual | BUY/SELL pendente, inválida 400 |
| `/order/confirm` | POST | Confirmação | fill, dedupe, token inexistente 400 |
| `/market-data/collect` | POST | Ingestão pública | 19 linhas persistidas |

## 4. Integrações que permanecem parciais

1. **Modelos neurais reais**: a integração de runtime funciona com artefatos
   sintéticos; os candidatos reais B7 foram reprovados e não promovidos.
2. **KMS e Testnet**: código e testes existem, mas as credenciais não foram
   usadas nesta execução; os testes ficaram SKIPPED.
3. **Frontend**: o contrato HTTP foi testado; não houve automação de navegador.
4. **PostgreSQL**: a suíte completa usa PostgreSQL real, mas o harness funcional
   usa SQLite temporário para isolamento e velocidade.
5. **Fill parcial/cancelamento**: cobertos por testes unitários e de integração
   existentes, não reproduzidos como evento real nesta execução.

## 5. Conclusão

A matriz não tem lacuna crítica no caminho funcional simulado. As lacunas são
externas ou deliberadamente limitadas pela B7: credenciais, browser E2E,
qualificação de modelo e eventos de exchange reais. Nenhuma delas autoriza
declarar produção ou edge econômico.
