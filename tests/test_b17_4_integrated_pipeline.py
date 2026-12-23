"""B17.4: real history -> B15/B16 preflight -> real Gates -> virtual execution.

Only ControlledRisk is a test double (the reusable B14 adapter). Every fill,
Gates evaluation, OrderManager, broker lifecycle and database ledger is real
simulation code; no Mainnet, no API credentials and no production approval.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import Settings
from core.integration_pipeline import integrated_closed_bar_decision
from core.model_voting import aggregate_model_votes
from core.strategy_validation import load_certified_market_file
from database_manager import DatabaseManager
from execution.execution_engine import ExecutionEngine
from execution.order_manager import OrderManager
from risk.risk_ai import RiskAI
from tests.test_b14_integration import make_harness

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def real_prefix():
    frame, provenance = load_certified_market_file("data/manifests/binance_spot_1h_2022-01_2025-11.json", "BTCUSDT")
    prefix = frame.iloc[13464 - 300:13464].copy(deep=True)
    closed = prefix.index[-1].to_pydatetime() + timedelta(hours=1)
    assert closed == datetime(2023, 7, 16, 1, tzinfo=timezone.utc)
    return prefix, provenance, closed


def controlled_vote(action="buy"):
    predictions = [{"model": name, "status": "ready", "action": action, "confidence": .8, "version": "sandbox-test-double-v1"} for name in ("transformer", "lstm", "ensemble")]
    vote = aggregate_model_votes(predictions, {"transformer": 1/3, "lstm": 1/3, "ensemble": 1/3}, minimum_available_weight=1.0, minimum_action_confidence=.55)
    vote.update(approved=True, model_versions={name: "sandbox-test-double-v1" for name in ("transformer", "lstm", "ensemble")},
                approval={"approved": True, "scope": "test_double"}, production_eligible=False)
    assert vote["action"] == action and vote["status"] == "ready"
    return vote


def preflight(real_prefix, **overrides):
    frame, provenance, closed = real_prefix
    values = dict(symbol="BTC/USDT", as_of=closed, model_vote=controlled_vote(), provenance=provenance,
                  allow_controlled_model_fixture=True)
    values.update(overrides)
    return integrated_closed_bar_decision(frame, **values)


def autonomous_harness(tmp_path, price):
    env = make_harness(tmp_path, AUTONOMOUS_TRADING_ENABLED=True, ORDER_MANAGER_MODE="auto", MANUAL_TRADING_ENABLED=False)
    env.broker.advance_market("BTC/USDT", price, datetime.now(timezone.utc).isoformat())
    return env


def submit_ai(env, decision, price, quantity=.01, client_id="b17-integrated-buy"):
    order = {"symbol": "BTC/USDT", "action": decision["action"], "quantity": quantity, "price": price,
             "confidence": .8, "signal_validated": True, "client_order_id": client_id}
    return asyncio.run(env.manager.submit(order, source="ai", user_id="b17", market_context=decision["market_context"]))


def test_real_closed_history_preflight_has_no_future_data_and_never_authorizes(real_prefix):
    result = preflight(real_prefix)
    assert result["decision"] == "BUY" and result["preflight_passed"] is True
    assert result["execution_authorized"] is False and result["orders_sent"] == 0
    evidence = result["evidence"]
    assert evidence["candle_intelligence"]["execution_authorized"] is False
    assert evidence["market_signal"]["action"] == evidence["candle_intelligence"]["action"] == "buy"
    assert evidence["weights_updated"] is False
    assert evidence["provenance"]["remote_calls"] == 0
    assert result["market_context"]["decision_snapshot"]["gate_status"] == "preflight_passed"


def test_future_candle_stale_candle_and_bad_utc_are_blocked(real_prefix):
    frame, provenance, closed = real_prefix
    future = integrated_closed_bar_decision(frame, symbol="BTC/USDT", as_of=closed - timedelta(hours=1), model_vote=controlled_vote(), provenance=provenance, allow_controlled_model_fixture=True)
    assert future["decision"] == "BLOCKED" and future["status"] == "future_or_open_candle"
    stale = integrated_closed_bar_decision(frame, symbol="BTC/USDT", as_of=closed + timedelta(hours=2), model_vote=controlled_vote(), provenance=provenance, allow_controlled_model_fixture=True)
    assert stale["decision"] == "BLOCKED" and stale["status"] == "stale_closed_candle"
    bad_utc = integrated_closed_bar_decision(frame.tz_localize(None), symbol="BTC/USDT", as_of=closed, model_vote=controlled_vote(), provenance=provenance, allow_controlled_model_fixture=True)
    assert bad_utc["decision"] == "BLOCKED" and bad_utc["status"] == "invalid_or_empty_data"


def test_unapproved_b16_models_invalid_votes_and_contradictory_candle_fail_closed(real_prefix):
    frame, provenance, closed = real_prefix
    unapproved = aggregate_model_votes([{"model": "transformer", "status": "pending_training"}], {"transformer": 1, "lstm": 0, "ensemble": 0}, minimum_available_weight=1.0)
    result = integrated_closed_bar_decision(frame, symbol="BTC/USDT", as_of=closed, model_vote=unapproved, provenance=provenance)
    assert result["decision"] == "BLOCKED" and result["preflight_passed"] is False
    assert any("sem aprovação" in reason for reason in result["reasons"])
    sell_vote = controlled_vote("sell")
    divergent = integrated_closed_bar_decision(frame, symbol="BTC/USDT", as_of=closed, model_vote=sell_vote, provenance=provenance, allow_controlled_model_fixture=True)
    assert divergent["decision"] == "BLOCKED"
    # A test double must never masquerade as production approval.
    production = integrated_closed_bar_decision(frame, symbol="BTC/USDT", as_of=closed, model_vote=controlled_vote(), provenance=provenance)
    assert production["decision"] == "BLOCKED"
    assert any("aprovação B16 verificável" in reason for reason in production["reasons"])
    with pytest.raises(ValueError, match="SHA256"):
        integrated_closed_bar_decision(frame, symbol="BTC/USDT", as_of=closed, model_vote=controlled_vote(), provenance={}, allow_controlled_model_fixture=True)


def test_real_manager_gates_virtual_fill_persistent_ledger_and_idempotent_retry(tmp_path, real_prefix):
    frame, _, _ = real_prefix
    decision = preflight(real_prefix)
    price = float(frame["close"].iloc[-1])
    env = autonomous_harness(tmp_path, price)
    result = submit_ai(env, decision, price)
    assert result["status"] == "success", result
    execution = result["execution"]
    assert execution["simulated"] is True and execution["filled_quantity"] == pytest.approx(.01)
    assert execution["ledger_cash_synced"] is True
    assert [gate["gate_id"] for gate in execution["gate_report"]["gates"]] == [f"G{i}" for i in range(1, 13)]
    assert len(env.db.get_open_position_ledger("default_account")) == 1
    expected_cash = 10000 - price * .01 - price * .01 * env.broker.fee_rate
    assert env.broker.balances["USDT"] == pytest.approx(expected_cash, abs=1e-8)
    order_count, event_count = len(env.broker.orders), len(env.broker.events)
    duplicate = submit_ai(env, decision, price)
    assert duplicate["status"] == "idempotent_reuse" and duplicate["execution"]["intent"]["status"] == "filled"
    assert len(env.broker.orders) == order_count
    assert len(env.broker.events) == event_count
    assert env.db.get_open_position_ledger("default_account")[0].quantity == pytest.approx(.01)
    # The backend approves real models, not arbitrary fixture or market-context booleans.
    (tmp_path / "model-rejection").mkdir()
    rejection_env = autonomous_harness(tmp_path / "model-rejection", price)
    changed = {"approved": False, "scope": "test_double"}
    vote = {**decision["market_context"]["model_vote"], "approval": changed, "approved": False}
    rejected_context = {**decision["market_context"], "model_vote": vote}
    payload = {"symbol": "BTC/USDT", "action": "buy", "quantity": .01, "price": price, "confidence": .8, "signal_validated": True}
    rejected = asyncio.run(rejection_env.manager.submit(payload, source="ai", market_context=rejected_context))
    assert rejected["status"] == "rejected" and rejected["failed_gate"] == "G4"
    assert rejection_env.broker.orders == {} and rejection_env.db.get_open_position_ledger("default_account") == []


def test_partial_fills_fees_realized_pnl_and_ledger_recovery(tmp_path, real_prefix):
    frame, _, _ = real_prefix
    decision = preflight(real_prefix)
    entry = float(frame["close"].iloc[-1])
    env = autonomous_harness(tmp_path, entry)
    buy = submit_ai(env, decision, entry)
    assert buy["status"] == "success"
    manager = env.engine.position_manager
    buy_fee = buy["execution"]["commission"]
    fee_total = buy_fee
    for fill_id, qty, price in (("sell-part-1", .004, 105.0), ("sell-part-2", .006, 110.0)):
        event = asyncio.run(env.broker.place_order("BTC/USDT", "sell", "limit", qty, 1e9, client_order_id=f"b17-{fill_id}"))
        assert event["status"] == "open" and event["filled_quantity"] == 0
        event = env.broker.fill_order_event(event["client_order_id"], fill_id, qty, price)
        first = asyncio.run(env.engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "sell"}, event))
        duplicate = asyncio.run(env.engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "sell"}, event))
        assert first["fill_ingested"] is True and duplicate["fill_ingested"] is False
        fee_total += float(event["commission"])
    expected = ((105 - entry) * .004 + (110 - entry) * .006) - fee_total
    assert manager.realized_pnl_total() == pytest.approx(expected, abs=1e-8)
    assert manager.open_positions() == []
    summary = manager.pnl_summary({"BTC/USDT": 110.0})
    assert summary["unrealized_pnl"] == pytest.approx(0.0)
    assert summary["net_pnl"] == pytest.approx(expected, abs=1e-8)
    reconciliation = manager.reconcile_with_balances(asyncio.run(env.broker.get_account_balance()))
    assert reconciliation["status"] == "ok", reconciliation
    # Simulate restart: reconstruct both real engine/manager with the same DB.
    rebuilt_engine = ExecutionEngine(env.settings, env.broker, env.cache, env.db)
    rebuilt_manager = OrderManager(env.settings, env.broker, rebuilt_engine)
    rebuilt_manager.risk_ai = env.manager.risk_ai
    rebuilt_manager.gates.risk_ai = rebuilt_manager.risk_ai
    assert rebuilt_engine.position_manager.realized_pnl_total() == pytest.approx(expected, abs=1e-8)
    assert rebuilt_engine.position_manager.open_positions() == []
    assert rebuilt_engine.position_manager.reconcile_with_balances(asyncio.run(env.broker.get_account_balance()))["status"] == "ok"
    # Rebuilt manager retains the explicitly controlled risk test double only.
    assert rebuilt_manager.risk_ai.validate_order({"symbol": "BTC/USDT", "action": "buy", "quantity": .01, "price": 110}, 10000, {})["valid"] is True


@pytest.mark.parametrize("fault,status", [("risk", "rejected"), ("feed", "rejected"), ("liquidity", "rejected")])
def test_risk_feed_liquidity_failures_never_create_ledger_entries(tmp_path, real_prefix, fault, status):
    frame, _, _ = real_prefix
    decision = preflight(real_prefix)
    price = float(frame["close"].iloc[-1])
    env = autonomous_harness(tmp_path, price)
    if fault == "risk":
        env.manager.risk_ai.valid = False
    elif fault == "feed":
        env.manager.market_connector.is_connected = False
    else:
        env.broker.balances["USDT"] = 0.0
    result = submit_ai(env, decision, price)
    assert result["status"] == status, result
    assert env.db.get_open_position_ledger("default_account") == []
    assert env.db.get_execution_history("default_account") == []
    assert env.broker.orders == {}


def test_real_risk_ai_missing_period_ledger_and_kelly_history_remain_fail_closed(tmp_path):
    settings = Settings(DATABASE_URL=f"sqlite:///{tmp_path / 'real-risk.sqlite'}", CIRCUIT_BREAKER_ENABLED=False, ADAPTIVE_KELLY_ENABLED=True)
    db = DatabaseManager(settings.DATABASE_URL)
    db.create_tables()
    db.create_or_update_account_state("default_account", 10000.0, 10000.0)
    risk = RiskAI(settings, db)
    # No test injection into RiskAI here: this is the real production implementation.
    result = risk.validate_order({"symbol": "BTC/USDT", "action": "buy", "price": 100, "confidence": .8}, 10000.0, {"execution_source": "ai"})
    assert result["valid"] is False and result["period_risk"]["status"] == "period_ledger_unavailable"
    assert risk._verified_trade_returns() == ([], "unverified_or_missing_source")
    assert db.get_verified_trade_returns("default_account") is None
