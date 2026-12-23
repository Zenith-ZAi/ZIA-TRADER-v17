import asyncio

import pytest

from config.settings import Settings
from database import MarketType
from database_manager import DatabaseManager
from execution.execution_engine import ExecutionEngine
from execution.position_manager import PositionError, PositionManager


class FakeRedis:
    def __init__(self):
        self.states = {}

    async def set_state(self, key, value, expire=None):
        self.states[key] = value

    async def get_state(self, key):
        return self.states.get(key)

    async def delete_state(self, key):
        self.states.pop(key, None)


class FakeExchange:
    def __init__(self, response):
        self.response = dict(response)

    async def place_order(self, symbol, action, order_type, quantity, price=None, client_order_id=None):
        return dict(self.response)


def make_db(tmp_path, name="ledger.db"):
    db = DatabaseManager(f"sqlite:///{tmp_path / name}")
    db.create_tables()
    return db


def test_weighted_average_partial_exit_and_fees(tmp_path):
    db = make_db(tmp_path)
    manager = PositionManager(db, "acc")

    entry = manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=1.0, price=100.0, fee=0.10, order_id="o1")
    assert entry["average_entry_price"] == pytest.approx(100.0)

    add = manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=1.0, price=110.0, fee=0.10, order_id="o2")
    assert add["average_entry_price"] == pytest.approx(105.0)
    assert add["remaining_quantity"] == pytest.approx(2.0)

    partial = manager.apply_fill(symbol="BTC/USDT", action="sell", quantity=1.0, price=120.0, fee=0.10, order_id="o3")
    # (120-105)*1 - taxa de saída 0,10 - metade da taxa de entrada (0,20/2)
    assert partial["realized_pnl"] == pytest.approx(14.80)
    assert partial["remaining_quantity"] == pytest.approx(1.0)
    assert partial["status"] == "open"

    closed = manager.apply_fill(symbol="BTC/USDT", action="sell", quantity=1.0, price=120.0, fee=0.10, order_id="o4")
    assert closed["remaining_quantity"] == pytest.approx(0.0)
    assert closed["status"] == "closed"
    assert closed["realized_pnl"] == pytest.approx(14.80)

    fills = db.get_position_fills(entry["position_id"])
    assert len(fills) == 4
    assert sum(fill.realized_pnl for fill in fills) == pytest.approx(29.60)


def test_duplicate_fill_is_idempotent(tmp_path):
    db = make_db(tmp_path)
    manager = PositionManager(db, "acc")
    first = manager.apply_fill(symbol="ETH/USDT", action="buy", quantity=2.0, price=50.0, fee=0.05, order_id="dup")
    duplicate = manager.apply_fill(symbol="ETH/USDT", action="buy", quantity=2.0, price=50.0, fee=0.05, order_id="dup")

    assert duplicate["idempotent"] is True
    assert duplicate["remaining_quantity"] == pytest.approx(2.0)
    assert len(db.get_position_fills(first["position_id"])) == 1
    assert db.get_open_position_ledger("acc")[0].quantity == pytest.approx(2.0)


def test_exit_larger_than_position_is_rejected(tmp_path):
    db = make_db(tmp_path)
    manager = PositionManager(db, "acc")
    manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=0.5, price=100.0, order_id="o1")

    with pytest.raises(PositionError, match="excede"):
        manager.apply_fill(symbol="BTC/USDT", action="sell", quantity=0.6, price=101.0, order_id="o2")
    assert db.get_open_position_ledger("acc")[0].quantity == pytest.approx(0.5)
    assert len(db.get_position_fills(1)) == 1


def test_reconciliation_detects_exchange_deficit(tmp_path):
    db = make_db(tmp_path)
    manager = PositionManager(db, "acc")
    manager.apply_fill(symbol="BTC/USDT", action="buy", quantity=0.5, price=100.0, order_id="o1")

    ok = manager.reconcile_with_balances({"BTC": 0.5})
    assert ok["status"] == "ok"

    divergent = manager.reconcile_with_balances({"BTC": 0.4})
    assert divergent["status"] == "divergent"
    assert divergent["discrepancies"][0]["severity"] == "critical"
    # reconciliação não fecha nem altera a posição
    assert db.get_open_position_ledger("acc")[0].quantity == pytest.approx(0.5)


def test_execution_engine_partial_exit_keeps_position_open(tmp_path):
    db = make_db(tmp_path, "engine.db")
    redis_cache = FakeRedis()
    executor = ExecutionEngine(
        Settings(DATABASE_URL=f"sqlite:///{tmp_path / 'engine.db'}"),
        FakeExchange({"status": "success", "order_id": "buy-1", "filled_price": 100.0, "filled_quantity": 1.0, "commission": 0.1}),
        redis_cache,
        db_manager=db,
        account_id="acc",
    )
    entry = asyncio.run(executor.execute_order({"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}))
    assert entry["status"] == "success"

    executor.exchange_connector = FakeExchange({"status": "success", "order_id": "sell-1", "filled_price": 110.0, "filled_quantity": 0.4, "commission": 0.04})
    exit_result = asyncio.run(executor.execute_order({
        "symbol": "BTC/USDT", "action": "sell", "quantity": 0.4, "price": 110.0, "exit_reason": "take_profit",
    }))
    assert exit_result["status"] == "success"

    ledger = db.get_open_position_ledger("acc")
    assert len(ledger) == 1
    assert ledger[0].quantity == pytest.approx(0.6)
    runtime = db.get_open_runtime_positions("acc")
    assert len(runtime) == 1
    assert runtime[0].quantity == pytest.approx(0.6)
    assert redis_cache.states["position_BTC/USDT"]["quantity"] == pytest.approx(0.6)
    assert db.get_open_positions("acc")[0].quantity == pytest.approx(0.6)


def test_position_survives_restart_and_can_close(tmp_path):
    db = make_db(tmp_path, "restart.db")
    first = PositionManager(db, "acc")
    first.apply_fill(symbol="BTC/USDT", action="buy", quantity=0.3, price=100.0, fee=0.03, order_id="o1")

    # nova instância simula reinício do processo; ledger é a fonte persistida
    restarted = PositionManager(db, "acc")
    positions = restarted.open_positions()
    assert len(positions) == 1
    assert positions[0]["quantity"] == pytest.approx(0.3)
    assert restarted.reconcile_with_balances({"BTC": 0.3})["status"] == "ok"

    closed = restarted.apply_fill(symbol="BTC/USDT", action="sell", quantity=0.3, price=105.0, fee=0.03, order_id="o2")
    assert closed["status"] == "closed"
    assert closed["realized_pnl"] == pytest.approx(1.44)
    assert db.get_open_position_ledger("acc") == []
