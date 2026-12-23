# B7 working state (updated 2026-12-11)

## Prompt
`/home/ubuntu/upload/FaseB7.txt`: Sandbox development/functional validation;
real code, bounded workloads, no production/soak/heavy stress; frontend,
backend, auth, DB, Redis, workers, ingestion, models, decision, risk/orders,
position/ledger, audit, exchange adapters; B1 real data; bounded model
experiments; actual simulated lifecycle; no real orders; no commit/push/deploy;
7 docs + `docs/evidence/b7_functional_validation.json`.

## Audit
`docs/ENGINEERING_B7_INITIAL_AUDIT.md`: 6 vCPU, 9.2 GiB RAM, 34 GiB free,
Python 3.12.3, PostgreSQL 16, Redis PONG, no GPU, HEAD `649a763`. No frontend
existed. B6: 0/6 real models qualified; runtime has synthetic B5 artifacts.

## Code changes
- `api/frontend.py`: FileResponse `/ui`, `/ui/`, `/ui/{path:path}`, traversal
  blocked, Cache-Control no-store.
- `api/application.py`: includes frontend router.
- `web/index.html`, `web/styles.css`, `web/app.js`: static UI, login, dashboard,
  positions, market, analysis, manual order, confirmation, logs, polling 5s,
  token memory only, no localStorage/sessionStorage usage.
- `execution/order_manager.py`: `submit_exit` allows manual source only when
  manual mode + flag; still requires persisted position, validate_exit, no new
  exposure. `PendingOrder.kind` entry/exit; manual sell of persisted position in
  `submit` becomes pending exit; `/order/confirm` executes reduction through the
  same `_execute`; no alternate route.
- `execution/exchange_connector.py`: simulated OHLCV valid/reproducible
  (`SIMULATED_DATA_SEED=42`), timeframe cadence, high/low invariants.

## Tests/evidence
- `tests/test_b7_frontend_api.py` (4), `tests/test_b7_simulated_feed.py` (2),
  order-manager tests in `tests/test_final_safety_gates.py`.
- Focused: 19 passed.
- Full suite: 734 collected, 726 passed, 8 skipped (4 KMS + 4 Testnet), 0 failed, 123.28s; command with TEST_DATABASE_URL postgres.
- `docs/evidence/b7_data_integrity.json`: BTCUSDT/ETHUSDT 34,319 rows, 1 gap,
  coverage 0.999971, canonical hashes match manifest; public feed HTTP 200.
- `docs/evidence/b7_functional_validation.json`: PASSED 25/25: runtime, Redis,
  UI, auth 401, health, status, market, real public feed ingestion (19 rows),
  core analyze HOLD 0.555, fail-closed vote HOLD, logs, invalid qty, BUY pending,
  dedup, confirm, position, unknown token, restart persistence, manual SELL
  pending kind=exit + confirm, ledger complete, status empty.
- `docs/evidence/b7_model_experiment.json`: 2-epoch BTCUSDT real-data bounded
  experiment, no promotion; Transformer test acc 0.4845, LSTM 0.4907, Ensemble
  train 0.9932/test 0.4366; all rejected, net returns negative.

## Settings effective
LIVE=false, LIVE_MODE=false, KILL=true, SHADOW=true, NEURAL=false,
AUTO_START=false, MANUAL=false, ORDER_MANAGER_MODE=manual,
BINANCE_MODE=simulated, ingestion flags false by default.

## Next
Create 7 B7 docs + update tracker/blockers/state; verify no secrets/commit/deploy;
final answer in pt-BR with detailed consolidated summary and links.
