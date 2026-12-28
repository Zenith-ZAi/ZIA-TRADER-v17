"""B14 controlled integration tests: real replay data, virtual financial state."""
from __future__ import annotations
import asyncio
import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from fastapi import WebSocketDisconnect

from ai.preflight import ModelPreflight
from api.application import create_app
from api.dependencies import auth_users
from api.runtime_services import authoritative_operations_status
from config.settings import Settings
from core.historical_replay import ReplayDataError, load_ohlcv_csv, replay_events, replay_file
from database_manager import DatabaseManager
from execution.execution_engine import ExecutionEngine
from execution.order_manager import OrderManager
from execution.simulated_execution import SimulatedExecutionBroker
from execution.trading_gates import TradingGateEvaluator


ROOT = Path(__file__).resolve().parents[1]
API_CSV = ROOT / "data/replay/b14/btc_usd_60m_api_raw.csv"
BINANCE_CSV = ROOT / "data/replay/b14/binance_btcusdt_60m_last120.csv"
B12_CANDIDATE_ROOT = ROOT / "models/b12_candidates"
needs_b12_candidates = pytest.mark.skipif(
    not B12_CANDIDATE_ROOT.is_dir(),
    reason="B12: candidatos (~374 MB) são artefatos locais sintéticos fora do Git; rodam no Sandbox/VPS",
)
NOW = datetime.now(timezone.utc)
PASSWORD = "b14-test-password"


class MemoryState:
    is_persistent = True  # Controlled test double; NOT production evidence.
    def __init__(self): self.values = {}
    async def set_state(self, key, value): self.values[key] = value
    async def get_state(self, key): return self.values.get(key)
    async def delete_state(self, key): self.values.pop(key, None)
    def health(self): return {"ok": True, "persistent": True, "mode": "test_memory"}


class ControlledRisk:
    def __init__(self): self.valid = True; self.exit_valid = True
    def validate_order(self, order, balance, context):
        if not self.valid: return {"valid": False, "reason": "B14 controlled risk limit violation"}
        return {"valid": True, "quantity": float(order["quantity"]), "price": order["price"], "stop_loss": 95.0, "take_profit": 110.0, "period_risk": {"required": True, "allowed": True}}
    def validate_exit(self, position, price, context):
        return {"valid": self.exit_valid, "reason": "B14 controlled exit risk"}
    def quote_equivalent_balance(self, balances, symbol, price):
        return float(balances.get("USDT", 0.0)) + float(balances.get(symbol.split("/")[0], 0)) * price


def make_harness(tmp_path, **overrides):
    values = dict(
        ENVIRONMENT="development", AUTH_MODE="env", AUTH_USERNAME="b14",
        AUTH_PASSWORD=PASSWORD, SECRET_KEY="b14-" + "x" * 40,
        AUTO_START_ENGINES=False, LIVE_TRADING_ENABLED=False, LIVE_MODE=False,
        LIVE_KILL_SWITCH=True, AUTONOMOUS_TRADING_ENABLED=False,
        NEURAL_MODELS_ENABLED=False, MANUAL_TRADING_ENABLED=True,
        ORDER_MANAGER_MODE="manual", ORDER_CONFIRMATION_REQUIRED=False,
        MARKET_ADAPTER="binance", BINANCE_MODE="simulated", TENANT_MODE="single",
        OCO_ENABLED=True, EXECUTION_EMERGENCY_DISABLE=False,
        RECONCILIATION_MAX_ATTEMPTS=1, RECONCILIATION_BASE_DELAY_SECONDS=0,
        RECONCILIATION_MAX_DELAY_SECONDS=0,
    )
    values.update(overrides)
    settings = Settings(**values)
    broker = SimulatedExecutionBroker(initial_cash=10000, fee_rate=0.001)
    asyncio.run(broker.connect())
    broker.advance_market("BTC/USDT", 100, NOW.isoformat())
    db = DatabaseManager(f"sqlite:///{tmp_path / 'b14.sqlite'}")
    db.create_tables(); db.create_or_update_account_state("default_account", 10000, 10000)
    cache = MemoryState()
    engine = ExecutionEngine(settings, broker, cache, db)
    manager = OrderManager(settings, broker, engine)
    manager.risk_ai = ControlledRisk(); manager.gates.risk_ai = manager.risk_ai
    async def reconcile(): return await engine.reconciler.reconcile()
    trading = SimpleNamespace(
        order_manager=manager, execution_engine=engine, exchange_connector=broker,
        redis_cache=cache, reconcile=reconcile,
        runtime_status=lambda: {"kill_switch": True, "live": False, "shadow": True, "models": {"status": "neural_disabled"}},
        news_processor=SimpleNamespace(health=lambda: {}),
    )
    runtime = SimpleNamespace(db_manager=db, trading_manager=trading)
    app = create_app(settings); app.state.runtime = runtime
    app.state.auth_service = None
    client = TestClient(app)
    token = client.post("/token", data={"username": "b14", "password": PASSWORD}).json()["access_token"]
    return SimpleNamespace(settings=settings, broker=broker, db=db, engine=engine, manager=manager, trading=trading, runtime=runtime, app=app, client=client, headers={"Authorization": f"Bearer {token}"}, token=token, cache=cache)


def order(manager, **overrides):
    payload = {"symbol": "BTC/USDT", "action": "buy", "quantity": 0.1, "price": 100, "order_type": "limit"}
    payload.update(overrides)
    return asyncio.run(manager.submit(payload, source="manual", user_id="b14"))


# A. Preflight
@pytest.mark.local_model_artifacts
@needs_b12_candidates
def test_a_real_preflight_candidates_valid_neural_regressions_not_classifiers():
    report = ModelPreflight(ROOT).report(include_candidates=True)
    assert report["production_eligible"] is False
    neural = [item for item in report["models"] if item["model_id"] in {"transformer", "lstm"}]
    assert len(neural) == 2
    for item in neural:
        assert item["result"] == "PENDING_VPS_TRAINING", item
        assert item["actual"]["model_class"] == "synthetic_price_return_regression"
        assert item["actual"]["deterministic_repeat"] is True
        assert np.isfinite(item["actual"]["prediction"])
    candidates = [item for item in report["models"] if item["model_id"] == "ensemble" and item["actual"].get("calibration_method") == "isotonic"]
    assert len(candidates) == 2
    for item in candidates:
        assert item["result"] == "READY_FOR_SANDBOX_INFERENCE"
        assert item["actual"]["output_dimensions"] == [2, 3]
        assert item["actual"]["production_eligible"] is False


@pytest.mark.local_model_artifacts
@needs_b12_candidates
def test_a_invalid_calibration_and_incompatible_artifact_fail_safe(tmp_path):
    candidate = ROOT / "models/b12_candidates/20261214T200534198483Z/BTCUSDT"
    card = json.loads((candidate / "b12_model_card.json").read_text()); card["artifact_sha256"] = "0" * 64
    bad_card = tmp_path / "card.json"; bad_card.write_text(json.dumps(card))
    result = ModelPreflight(ROOT).ensemble(candidate, candidate / "calibration.json", bad_card)
    assert result["result"] == "PRODUCTION_BLOCKED"
    assert any("INVALID_ARTIFACT" in item for item in result["errors"])
    missing = ModelPreflight(ROOT).ensemble(tmp_path / "missing")
    assert missing["result"] == "PRODUCTION_BLOCKED"
    assert missing["actual"]["production_eligible"] is False


# B. Real replay / chronology / causal features / integrity
@pytest.mark.parametrize("path,expected_result", [(API_CSV, "PARTIAL"), (BINANCE_CSV, "PASSED")])
def test_b_real_dataset_replay_uses_closed_utc_causal_features(path, expected_result):
    frame, _ = load_ohlcv_csv(path)
    closed = min(120, int((frame.index <= NOW).sum()))
    replay = replay_file(path, symbol="BTC/USDT", limit=120, as_of=NOW)
    assert replay["result"] == expected_result
    assert replay["actual"]["rows_closed_visible"] == closed
    assert replay["actual"]["future_data_used"] is False
    assert replay["actual"]["duplicates"] == 0
    assert replay["actual"]["utc_consistent"] is True
    assert replay["actual"]["feature_valid_rows"] > 0
    assert replay["execution_mode"] == "real_market_replay_only"
    assert all(event["observed_at"] <= event["candle_closed_at"] <= NOW.isoformat() for event in replay["events"])
    assert all(event["spread"] is None for event in replay["events"])


@pytest.mark.parametrize("fault", ["duplicate", "reverse", "nan", "ohlc", "hash"])
def test_b_invalid_dataset_is_rejected(tmp_path, fault):
    frame = pd.read_csv(API_CSV).head(70)
    if fault == "duplicate": frame = pd.concat([frame, frame.tail(1)])
    elif fault == "reverse": frame = frame.iloc[::-1].reset_index(drop=True)
    elif fault == "nan": frame.loc[0, "close"] = np.nan
    elif fault == "ohlc": frame.loc[0, "high"] = 0
    path = tmp_path / "invalid.csv"; frame.to_csv(path, index=False)
    with pytest.raises(ReplayDataError):
        load_ohlcv_csv(path, expected_sha256="0" * 64 if fault == "hash" else None)


def test_b_future_candles_do_not_change_prior_features():
    frame, _ = load_ohlcv_csv(BINANCE_CSV)
    baseline = replay_events(frame, symbol="BTC/USDT", dataset_id="original", limit=120, as_of=NOW)
    changed = frame.copy(); changed.iloc[60:, changed.columns.get_indexer(["open", "high", "low", "close"])] *= 4
    replay = replay_events(changed, symbol="BTC/USDT", dataset_id="future_perturbation", limit=120, as_of=NOW)
    assert [event["features"] for event in baseline["events"][:60]] == [event["features"] for event in replay["events"][:60]]


# C/D. Decisions and all actual Gate contract IDs
def evaluator(manager):
    return manager.gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100, "source": "manual"}, source="manual", mode="manual", account_balance=10000, market_context={}, user_id="b14", reconciliation_error=None)


def test_c_d_invalid_and_missing_manual_conditions_fail_closed():
    db = SimpleNamespace(get_account_state=lambda account: SimpleNamespace(balance=10000, initial_capital=10000), get_daily_pnl=lambda account, now: None, get_open_runtime_positions=lambda account: [])
    base = SimpleNamespace(settings=SimpleNamespace(MANUAL_TRADING_ENABLED=True, LIVE_TRADING_ENABLED=False, LIVE_MODE=False, EXECUTION_EMERGENCY_DISABLE=False), db_manager=db, account_id="default_account", market_connector=SimpleNamespace(is_connected=True), risk_ai=ControlledRisk(), execution_engine=SimpleNamespace())
    gates = TradingGateEvaluator(base.settings, base.db_manager, base.account_id, base.market_connector, base.risk_ai, base.execution_engine)
    kwargs = dict(source="manual", mode="manual", account_balance=10000, market_context={}, user_id="b14", reconciliation_error=None)
    for payload, failed in [({"symbol": "BTC/USDT", "action": "buy", "quantity": 0, "price": 100}, "G3"), ({"symbol": "BTC/USDT", "action": "sell", "quantity": 1, "price": 100}, "G10")]:
        report = gates.evaluate_entry(payload, **kwargs)
        assert report.allowed is False and report.effective_action == "hold"
        assert failed in {item.gate_id for item in report.gates if not item.passed}
    gates.market_connector.is_connected = False
    report = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100}, **kwargs)
    assert not report.allowed and report.failed_gate == "G1"
    assert [item.gate_id for item in report.gates] == [f"G{i}" for i in range(1, 13)]
    gates.market_connector.is_connected = True
    stale = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100, "quote_observed_at": "2020-01-01T00:00:00+00:00"}, **kwargs)
    assert not stale.allowed and stale.failed_gate == "G2"
    gates.market_connector.is_connected = True
    invalid_price = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": -1}, **kwargs)
    assert not invalid_price.allowed and invalid_price.failed_gate == "G2"
    gates.risk_ai.valid = False
    risk_limit = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100}, **kwargs)
    assert not risk_limit.allowed and "G7" in {item.gate_id for item in risk_limit.gates if not item.passed}
    gates.risk_ai.valid = True
    kill = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100}, **kwargs)
    gates.settings.EXECUTION_EMERGENCY_DISABLE = True
    blocked = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100}, **kwargs)
    assert kill.allowed and not blocked.allowed and blocked.failed_gate == "G11"
    unauthorized = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100}, **{**kwargs, "mode": "auto"})
    assert not unauthorized.allowed and unauthorized.failed_gate == "G9"
    gates.settings.EXECUTION_EMERGENCY_DISABLE = False
    ledger = gates.evaluate_entry({"symbol": "BTC/USDT", "action": "buy", "quantity": 1, "price": 100}, **{**kwargs, "reconciliation_error": "divergent"})
    assert not ledger.allowed and ledger.failed_gate == "G12"


def test_d_ai_model_disagreement_and_low_confidence_never_reach_broker(tmp_path):
    env = make_harness(tmp_path, AUTONOMOUS_TRADING_ENABLED=True, ORDER_MANAGER_MODE="auto", MANUAL_TRADING_ENABLED=False)
    vote = {"status": "ready", "approved": True, "action": "buy", "confidence": .8, "model_versions": {name: "v1" for name in ("transformer", "lstm", "ensemble")}}
    result = asyncio.run(env.manager.submit({"symbol": "BTC/USDT", "action": "buy", "quantity": .1, "price": 100, "signal_validated": True, "confidence": .8}, source="ai", market_context={"trend_alignment": {"passed": True}, "model_vote": vote, "decision_snapshot": {"action": "sell"}}))
    assert result["status"] == "rejected" and result["failed_gate"] == "G6"
    assert env.broker.orders == {} and env.db.get_open_position_ledger("default_account") == []
    vote["action"] = "sell"
    result = asyncio.run(env.manager.submit({"symbol": "BTC/USDT", "action": "buy", "quantity": .1, "price": 100, "signal_validated": True, "confidence": .8}, source="ai", market_context={"trend_alignment": {"passed": True}, "model_vote": vote}))
    assert result["failed_gate"] == "G5"
    assert env.broker.orders == {}


# E/F. Real virtual broker and B13 ledger through the actual manager
def test_e_f_full_virtual_lifecycle_ledger_cash_reconciliation(tmp_path):
    env = make_harness(tmp_path)
    initial = env.broker.balances["USDT"]
    result = order(env.manager)
    assert result["status"] == "success"
    execution = result["execution"]
    assert execution["simulated"] is True and execution["filled_quantity"] == pytest.approx(.1)
    assert execution["ledger_cash_synced"] is True
    position = env.db.get_open_runtime_positions("default_account")[0]
    assert position.quantity == pytest.approx(.1)
    assert env.db.get_account_state("default_account").balance == pytest.approx(initial - 10.01)
    assert asyncio.run(env.engine.reconciler.reconcile())["status"] == "ok"
    # A higher mark is a PnL scenario, not a new virtual fill or cash movement.
    # Reconcile while the broker still uses the confirmed entry price.
    summary = env.engine.position_manager.pnl_summary({"BTC/USDT": 110})
    assert summary["unrealized_pnl"] == pytest.approx(1.0)
    env.broker.advance_market("BTC/USDT", 105, NOW.isoformat())
    exit_result = asyncio.run(env.manager.submit_exit({"symbol": "BTC/USDT", "price": 105, "quantity": .1, "order_type": "market"}, source="manual", user_id="b14"))
    assert exit_result["status"] == "success", exit_result
    assert env.db.get_open_runtime_positions("default_account") == []
    assert env.broker.balances["BTC"] == pytest.approx(0)
    assert env.db.get_account_state("default_account").balance == pytest.approx(env.broker.balances["USDT"])
    assert env.broker.balances["USDT"] == pytest.approx(10000.4795)
    assert env.engine.position_manager.realized_pnl_total() == pytest.approx(.4795)
    assert asyncio.run(env.engine.reconciler.reconcile())["status"] == "ok"
    assert asyncio.run(env.broker.get_open_orders()) == []


def test_e_ledger_divergence_blocks_new_entries(tmp_path):
    env = make_harness(tmp_path)
    env.engine.position_manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=1, price=100, order_id="manual-divergence")
    result = order(env.manager)
    assert result["status"] == "rejected" and result["failed_gate"] == "G12"
    assert env.broker.orders == {}


def test_e_risk_limit_and_no_short_block_broker(tmp_path):
    env = make_harness(tmp_path); env.manager.risk_ai.valid = False
    result = order(env.manager)
    assert result["status"] == "rejected" and result["failed_gate"] == "G7"
    assert env.broker.orders == {}
    env.manager.risk_ai.valid = True
    result = order(env.manager, action="sell")
    assert result["status"] == "rejected" and result["failed_gate"] == "G10"
    assert env.broker.orders == {}


# G/H/I. Frontend contracts, synchronization and authentication/ownership
def test_g_h_i_status_api_and_websocket_share_same_backend_snapshot(tmp_path):
    env = make_harness(tmp_path)
    assert env.client.get("/system/status").status_code == 401
    assert env.client.get("/system/status", headers={"Authorization": "Bearer invalid"}).status_code == 401
    response = env.client.get("/system/status", headers=env.headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["authoritative"] is True and payload["production_eligible"] is False
    assert payload["account_scope"]["mode"] == "single"
    assert len(payload["gate_status"]["gates"]) == 12
    assert payload["broker"]["balances_verified_remotely"] is False
    assert payload["ledger"]["real_exchange_fills"] is False
    assert PASSWORD not in response.text and env.token not in response.text
    with env.client.websocket_connect("/ws/dashboard", headers=env.headers) as socket:
        message = socket.receive_json()
        assert message["type"] == "snapshot" and message["schema_version"] == "b14_operations_ws_v1"
        assert message["status"]["broker"] == payload["broker"]
        socket.send_json({"type": "ping"}); assert socket.receive_json()["type"] == "snapshot"
    rejecting_client = TestClient(env.app)
    with pytest.raises(WebSocketDisconnect) as exc:
        with rejecting_client.websocket_connect("/ws/dashboard?token=exposed") as socket: socket.receive_json()
    assert exc.value.code == 1008
    rejecting_client.close()
    # Direct ASGI first-frame auth avoids TestClient busy-spin before __enter__
    # can send the browser's initial authentication frame.
    async def first_frame_auth():
        incoming = asyncio.Queue()
        outgoing = asyncio.Queue()

        async def receive():
            return await incoming.get()

        async def send(message):
            await outgoing.put(message)

        incoming.put_nowait({"type": "websocket.connect"})
        incoming.put_nowait({"type": "websocket.receive", "text": json.dumps(
            {"type": "auth", "schema_version": "b14_ws_auth_v1", "access_token": env.token}
        )})
        scope = {"type": "websocket", "scheme": "ws", "path": "/ws/dashboard", "query_string": b"",
                 "headers": [], "client": ("test", 1), "server": ("test", 80),
                 "subprotocols": [], "app": env.app, "root_path": "", "state": {}}
        task = asyncio.create_task(env.app(scope, receive, send))
        try:
            first = await asyncio.wait_for(outgoing.get(), 5)
            second = await asyncio.wait_for(outgoing.get(), 5)
            assert first["type"] == "websocket.accept"
            assert json.loads(second["text"])["type"] == "snapshot"
        finally:
            incoming.put_nowait({"type": "websocket.disconnect", "code": 1000, "reason": ""})
            await asyncio.wait_for(task, 5)

    asyncio.run(first_frame_auth())


def test_g_state_contract_rejects_non_authoritative_payload(tmp_path):
    env = make_harness(tmp_path)
    import subprocess
    script = 'const fs=require("fs"),vm=require("vm");const context={};vm.runInNewContext(fs.readFileSync("web/state.js","utf8"),context);const d=' + json.dumps(authoritative_operations_status(env.app)) + ';const s=context.ZIAState;if(s.validateStatus(d).production_eligible!==false)throw Error("production");for(const bad of [{authoritative:false},{authoritative:true,account_scope:{mode:"single"},gate_status:{authoritative_backend:true,gates:[]}}]){let failed=false;try{s.validateStatus(bad)}catch{failed=true}if(!failed)throw Error("invalid accepted")};console.log(JSON.stringify({reconnect:[0,1,5,99].map(n=>s.reconnectDelay(n,()=>0)),contract:"PASSED"}))'
    result = subprocess.run(["node", "-e", script], cwd=ROOT, check=True, capture_output=True, text=True)
    decoded = json.loads(result.stdout)
    assert decoded["reconnect"] == [500, 1000, 16000, 16000]


def test_g_i_api_owner_duplicate_and_cancel_lifecycle(tmp_path, monkeypatch):
    env = make_harness(tmp_path, ORDER_CONFIRMATION_REQUIRED=True)
    users = auth_users(env.settings)
    users["bob"] = {"username": "bob", "password": "unused", "roles": ["trader"]}
    monkeypatch.setattr("api.dependencies.auth_users", lambda settings: users)
    from security.jwt_utils import create_access_token
    bob_token = create_access_token({"sub": "bob"}, secret_key=env.settings.SECRET_KEY, algorithm=env.settings.ALGORITHM)
    payload = {"symbol": "BTC/USDT", "action": "buy", "quantity": .1, "price": 90, "order_type": "limit", "source": "manual"}
    payload["client_order_id"] = "b14-api-idempotent"
    first = env.client.post("/order", json=payload, headers=env.headers).json()
    second = env.client.post("/order", json=payload, headers=env.headers).json()
    assert first["status"] == "pending_confirmation" and second["deduplicated"] is True
    assert first["confirmation_token"] == second["confirmation_token"]
    confirmed = env.client.post("/order/confirm", json={"confirmation_token": first["confirmation_token"], "approved": True}, headers=env.headers).json()
    assert confirmed["execution"]["status"] == "pending" and env.broker.orders[confirmed["execution"]["client_order_id"]].filled_quantity == 0
    assert env.db.get_open_runtime_positions("default_account") == []
    order_id = confirmed["execution"]["order_id"]
    denied = env.client.post("/order/cancel", json={"order_id": order_id, "symbol": "BTC/USDT"}, headers={"Authorization": f"Bearer {bob_token}"})
    assert denied.status_code == 403 and "ownership" in denied.json()["detail"]
    cancelled = env.client.post("/order/cancel", json={"order_id": order_id, "symbol": "BTC/USDT"}, headers=env.headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert asyncio.run(env.broker.get_order_status(order_id))["status"] == "canceled"
    assert env.client.post("/order/cancel", json={"order_id": order_id}, headers=env.headers).status_code == 400


# J. Controlled E2E with explicit internal AI authorization, real backend path
def test_j_controlled_ai_signal_decision_vote_gates_virtual_execution(tmp_path):
    env = make_harness(tmp_path, AUTONOMOUS_TRADING_ENABLED=True, ORDER_MANAGER_MODE="auto", MANUAL_TRADING_ENABLED=False)
    vote = {"status": "ready", "approved": True, "action": "buy", "confidence": .8, "model_versions": {name: "research-v1" for name in ("transformer", "lstm", "ensemble")}}
    context = {"trend_alignment": {"passed": True}, "model_vote": vote, "decision_snapshot": {"action": "buy", "snapshot_id": "controlled-b14"}}
    result = asyncio.run(env.manager.submit({"symbol": "BTC/USDT", "action": "buy", "quantity": .1, "price": 100, "confidence": .8, "signal_validated": True, "order_type": "limit", "client_order_id": "b14-controlled-ai"}, source="ai", market_context=context))
    assert result["status"] == "success", result
    assert result["execution"]["client_order_id"] == "b14-controlled-ai"
    gate_report = result["execution"]["gate_report"]
    assert gate_report["phase"] == "pre_send" and gate_report["allowed"] is True
    assert env.db.get_open_runtime_positions("default_account")[0].quantity == pytest.approx(.1)
    assert asyncio.run(env.engine.reconciler.reconcile())["status"] == "ok"
    # Persist B13 position and intent across engine/OrderManager reconstruction.
    restored = OrderManager(env.settings, env.broker, ExecutionEngine(env.settings, env.broker, env.cache, env.db))
    assert restored.db_manager.get_open_runtime_positions("default_account")[0].quantity == pytest.approx(.1)
    repeat = asyncio.run(restored.submit_exit({"symbol": "BTC/USDT", "price": 100, "quantity": .1, "order_type": "market", "client_order_id": result["execution"]["client_order_id"]}, source="ai", user_id="b14"))
    # Filled order is no longer returned by the remote order lookup. Reuse must
    # fail closed as recovery_pending instead of fabricating an exit fill.
    assert repeat["execution"]["status"] == "recovery_pending", repeat
    assert restored.db_manager.get_open_runtime_positions("default_account")[0].quantity == pytest.approx(.1)
