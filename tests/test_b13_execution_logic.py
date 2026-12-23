"""B13: contratos de simulação e lifecycle; não exercita exchange/Mainnet."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from database_manager import DatabaseManager
from execution.execution_engine import ExecutionEngine
from execution.position_manager import PositionError, PositionManager
from execution.simulated_execution import SimulatedBrokerError, SimulatedExecutionBroker


class MemoryState:
    def __init__(self):
        self.states = {}

    async def set_state(self, key, value):
        self.states[key] = value

    async def get_state(self, key):
        return self.states.get(key)

    async def delete_state(self, key):
        self.states.pop(key, None)


def fixture_engine(tmp_path):
    broker = SimulatedExecutionBroker()
    asyncio.run(broker.connect())
    (broker.advance_market("BTC/USDT", 100.0, "2026-01-01T00:00:00+00:00"))
    db = DatabaseManager(f"sqlite:///{tmp_path / 'b13.db'}")
    db.create_tables()
    settings = SimpleNamespace(OCO_ENABLED=True, RECONCILIATION_MAX_ATTEMPTS=2, RECONCILIATION_BASE_DELAY_SECONDS=0, RECONCILIATION_MAX_DELAY_SECONDS=0)
    engine = ExecutionEngine(settings, broker, MemoryState(), db, account_id="b13-account")
    return broker, engine, db


def submit(broker, action="buy", quantity=1.0, cid="order-1"):
    return asyncio.run(broker.place_order("BTC/USDT", action, "market", quantity, client_order_id=cid))


def test_submission_is_not_a_fill(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    broker.fee_rate = 0  # deterministic fixture; no economic edge claim
    result = asyncio.run(broker.place_order("BTC/USDT", "buy", "limit", 1, 90, client_order_id="limit-1"))
    assert result["status"] == "open"
    assert result["filled_quantity"] == 0
    assert result["simulated"] is True
    ingested = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy"}, result))
    assert ingested["fill_ingested"] is False
    assert db.get_open_position_ledger("b13-account") == []


def test_duplicate_submission_and_conflicting_client_id(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    first = submit(broker)
    before = broker.balances["USDT"]
    second = submit(broker)
    assert first["filled_quantity"] == second["filled_quantity"] == 1
    assert second["idempotent_reuse"] is True
    assert broker.balances["USDT"] == before
    with pytest.raises(SimulatedBrokerError, match="conflita"):
        submit(broker, quantity=2)


def test_repeated_fill_event_is_idempotent_in_broker_and_ledger(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    result = submit(broker)
    first = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy"}, result))
    second = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy"}, result))
    assert first["fill_ingested"] is True
    assert second["fill_ingested"] is False
    assert second["position"]["idempotent"] is True
    assert db.get_open_position_ledger("b13-account")[0].quantity == 1
    assert len(broker.events) == 3  # connect, mark, fill; replay não duplica


def test_partial_fills_do_not_duplicate_quantity(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    first = asyncio.run(broker.place_order("BTC/USDT", "buy", "limit", 1, 90, client_order_id="partial-entry"))
    first = broker.fill_order_event("partial-entry", "fill-1", 0.4)
    second = broker.fill_order_event("partial-entry", "fill-2", 0.6)
    for event in (first, second):
        result = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy"}, event))
        assert result["fill_ingested"] is True
    assert db.get_open_position_ledger("b13-account")[0].quantity == pytest.approx(1)
    assert asyncio.run(broker.get_order_status("partial-entry"))["status"] == "filled"
    with pytest.raises(SimulatedBrokerError, match="terminal"):
        broker.fill_order_event("partial-entry", "fill-3", 0.01)


def test_cancel_pending_and_reject_cancel_after_full_fill(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    asyncio.run(broker.place_order("BTC/USDT", "buy", "limit", 1, 90, client_order_id="cancel-entry"))
    result = asyncio.run(broker.cancel_order("cancel-entry"))
    assert result["status"] == "canceled"
    assert asyncio.run(broker.get_open_orders()) == []
    with pytest.raises(SimulatedBrokerError, match="terminal"):
        broker.fill_order_event("cancel-entry", "late-fill", 1)
    submit(broker, cid="full-cancel")
    with pytest.raises(SimulatedBrokerError, match="preenchida"):
        asyncio.run(broker.cancel_order("full-cancel"))


def test_stop_not_filled_at_arm_and_sibling_cancel(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    broker.fee_rate = 0
    entry = submit(broker)
    result = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy", "stop_loss": 95, "take_profit": 105}, entry))
    assert result["protection"]["status"] == "success"
    assert len(asyncio.run(broker.get_open_orders())) == 2
    assert broker.balances["BTC"] == 1
    update = (broker.advance_market("BTC/USDT", 94, "2026-01-01T01:00:00+00:00"))
    assert len(update["filled"]) == 1
    assert update["filled"][0]["filled_price"] == 94  # gap de stop, não finge preço de stop
    assert broker.balances["BTC"] == 0
    exit_event = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "sell", "exit_reason": "stop_loss"}, update["filled"][0]))
    assert exit_event["position"]["remaining_quantity"] == 0
    assert db.list_active_protection_orders("b13-account") == []


def test_partial_exit_resizes_protection_then_tp_closes_position(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    entry = submit(broker)
    asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy", "stop_loss": 95, "take_profit": 105}, entry))
    partial = asyncio.run(broker.place_order("BTC/USDT", "sell", "market", 0.4, client_order_id="partial-exit"))
    result = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "sell", "exit_reason": "partial_policy"}, partial))
    assert result["position"]["remaining_quantity"] == pytest.approx(0.6)
    active = db.list_active_protection_orders("b13-account")
    assert len(active) == 2
    assert all(item["quantity"] == pytest.approx(0.6) for item in active)
    assert all(item["quantity"] == pytest.approx(0.6) for item in asyncio.run(broker.get_open_orders()))
    update = (broker.advance_market("BTC/USDT", 106, "2026-01-01T02:00:00+00:00"))
    assert len(update["filled"]) == 1
    asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "sell", "exit_reason": "take_profit"}, update["filled"][0]))
    pnl = engine.position_manager.pnl_summary({"BTC/USDT": 106})
    assert pnl["complete"] is True
    assert pnl["unrealized_pnl"] == pytest.approx(0)
    assert pnl["realized_pnl"] == pytest.approx(3.3964)
    assert pnl["net_pnl"] == pytest.approx(3.3964)
    assert broker.balances["USDT"] == pytest.approx(10003.3964)
    assert broker.balances["BTC"] == pytest.approx(0)
    assert db.list_active_protection_orders("b13-account") == []


def test_spot_short_is_blocked_in_broker_and_ledger(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    with pytest.raises(SimulatedBrokerError, match="insuficiente"):
        submit(broker, action="sell", cid="no-short-broker")
    with pytest.raises(PositionError, match="short"):
        engine.position_manager.apply_fill(symbol="BTC/USDT", action="sell", quantity=1, price=100, order_id="no-short-ledger")
    assert db.get_open_position_ledger("b13-account") == []


def test_fill_keys_include_account_and_multiple_fill_events(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    a = PositionManager(db, "account-a")
    b = PositionManager(db, "account-b")
    payload = dict(symbol="BTC/USDT", action="buy", quantity=1, price=100, order_id="same-id", fill_id="same-fill")
    a.apply_fill(**payload)
    b.apply_fill(**payload)
    assert len(a.open_positions()) == len(b.open_positions()) == 1
    second = {**payload, "fill_id": "second-fill"}
    outcome = a.apply_fill(**second)
    assert outcome["quantity"] == pytest.approx(1)
    assert outcome["remaining_quantity"] == pytest.approx(2)
    assert outcome["idempotent"] is False


def test_closed_realized_pnl_and_balance_divergence(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    manager = engine.position_manager
    manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=1, price=100, fee=0.1, order_id="pnl-buy")
    manager.apply_fill(symbol="BTC/USDT", action="sell", quantity=1, price=110, fee=0.1, order_id="pnl-sell")
    assert manager.open_positions() == []
    assert manager.realized_pnl() == pytest.approx(0)
    assert manager.realized_pnl_total() == pytest.approx(9.8)
    summary = manager.pnl_summary({"BTC/USDT": 110})
    assert summary["net_pnl"] == pytest.approx(9.8)
    assert manager.reconcile_with_balances({"USDT": 10009.8, "BTC": 0})["status"] == "ok"
    assert manager.reconcile_with_balances({"USDT": 10009.8, "ETH": 1})["untracked_holdings"][0]["severity"] == "warning"
    manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=1, price=100, order_id="divergence-buy")
    divergent = manager.reconcile_with_balances({"USDT": 0, "BTC": 0})
    assert divergent["status"] == "divergent"
    assert divergent["discrepancies"][0]["severity"] == "critical"


def test_reconciler_blocks_new_entries_on_critical_ledger_divergence(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    engine.position_manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=1, price=100, order_id="reconcile-buy")
    result = asyncio.run(engine.reconciler.reconcile())
    assert result["status"] == "attention"
    assert result["ledger_blocking"] is True
    assert result["ledger_reconciliation"]["status"] == "divergent"


def test_invalid_fill_never_mutates_ledger(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    result = asyncio.run(engine.ingest_confirmed_order({"symbol": "BTC/USDT", "action": "buy", "quantity": 1}, {"status": "filled", "order_id": "bad", "filled_quantity": 2, "filled_price": 100}))
    assert result["fill_ingested"] is False
    assert db.get_open_position_ledger("b13-account") == []


def test_emergency_stop_cancels_orders_and_blocks_new_writes(tmp_path):
    broker, engine, db = fixture_engine(tmp_path)
    asyncio.run(broker.place_order("BTC/USDT", "buy", "limit", 1, 90, client_order_id="emergency-entry"))
    asyncio.run(broker.trigger_kill_switch("controlled-test"))
    assert asyncio.run(broker.get_open_orders()) == []
    with pytest.raises(SimulatedBrokerError, match="emergency"):
        submit(broker, cid="blocked-after-kill")
    assert asyncio.run(broker.get_account_balance())["USDT"] == 10000
