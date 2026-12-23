"""B5.9 — resiliência: kill switch, falha de banco/Redis e idempotência pós-restart."""
import asyncio

import pytest

from config.settings import Settings
from database import ExecutionControlV1
from database_manager import DatabaseManager
from execution.execution_engine import ExecutionEngine
from execution.position_manager import PositionManager


class FakeRedis:
    def __init__(self, fail_writes=False):
        self.states = {}
        self.fail_writes = fail_writes

    async def set_state(self, key, value, expire=None):
        if self.fail_writes:
            raise ConnectionError("redis indisponível")
        self.states[key] = value

    async def get_state(self, key):
        return self.states.get(key)

    async def delete_state(self, key):
        self.states.pop(key, None)


class FakeExchange:
    def __init__(self, response=None):
        self.response = dict(response or {
            "status": "success", "order_id": "o1", "filled_price": 100.0,
            "filled_quantity": 1.0, "commission": 0.0,
        })
        self.calls = 0

    async def place_order(self, symbol, action, order_type, quantity, price=None, client_order_id=None):
        self.calls += 1
        return dict(self.response)


def make_db(tmp_path, name):
    db = DatabaseManager(f"sqlite:///{tmp_path / name}")
    db.create_tables()
    return db


def set_control(db, scope, disabled=True):
    session = db.SessionLocal()
    try:
        session.add(ExecutionControlV1(scope_key=scope, emergency_disabled=disabled))
        session.commit()
    finally:
        session.close()


def engine(db, exchange, redis=None, account="acc", **settings):
    return ExecutionEngine(
        Settings(DATABASE_URL=f"sqlite:///{db.database_url.split('///')[-1]}", **settings),
        exchange,
        redis or FakeRedis(),
        db_manager=db,
        account_id=account,
    )


def test_global_emergency_disable_blocks_order(tmp_path):
    db = make_db(tmp_path, "kill.db")
    set_control(db, "global")
    exchange = FakeExchange()
    result = asyncio.run(engine(db, exchange).execute_order(
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}
    ))
    assert result["status"] == "blocked"
    assert "global" in result["reason"]
    assert exchange.calls == 0
    assert db.get_open_position_ledger("acc") == []


def test_account_emergency_disable_is_isolated(tmp_path):
    db = make_db(tmp_path, "kill_scope.db")
    set_control(db, "user:acc")
    blocked_exchange = FakeExchange()
    blocked = asyncio.run(engine(db, blocked_exchange, account="acc").execute_order(
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}
    ))
    assert blocked["status"] == "blocked"
    assert blocked_exchange.calls == 0

    other_exchange = FakeExchange()
    allowed = asyncio.run(engine(db, other_exchange, account="other").execute_order(
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}
    ))
    assert allowed["status"] == "success"
    assert other_exchange.calls == 1


def test_settings_emergency_flag_blocks_without_db():
    exchange = FakeExchange()
    executor = ExecutionEngine(
        Settings(EXECUTION_EMERGENCY_DISABLE=True), exchange, FakeRedis(), db_manager=None
    )
    result = asyncio.run(executor.execute_order(
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}
    ))
    assert result["status"] == "blocked"
    assert exchange.calls == 0


def test_kill_switch_database_failure_fails_closed():
    class BrokenDb:
        def SessionLocal(self):
            raise RuntimeError("banco indisponível")

    exchange = FakeExchange()
    executor = ExecutionEngine(Settings(), exchange, FakeRedis(), db_manager=BrokenDb())
    result = asyncio.run(executor.execute_order(
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}
    ))
    assert result["status"] == "blocked"
    assert "fail-closed" in result["reason"]
    assert exchange.calls == 0


def test_redis_outage_after_fill_keeps_ledger_truth(tmp_path):
    db = make_db(tmp_path, "redis.db")
    exchange = FakeExchange()
    result = asyncio.run(engine(db, exchange, redis=FakeRedis(fail_writes=True)).execute_order(
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 1.0, "price": 100.0}
    ))
    assert result["status"] == "success"
    assert exchange.calls == 1
    ledger = db.get_open_position_ledger("acc")
    assert len(ledger) == 1
    assert ledger[0].quantity == pytest.approx(1.0)


def test_duplicate_fill_key_is_idempotent_across_restart(tmp_path):
    db = make_db(tmp_path, "dup_restart.db")
    PositionManager(db, "acc").apply_fill(
        symbol="BTC/USDT", action="buy", quantity=0.5, price=100.0, fee=0.05, order_id="same"
    )
    replay = PositionManager(db, "acc").apply_fill(
        symbol="BTC/USDT", action="buy", quantity=0.5, price=100.0, fee=0.05, order_id="same"
    )
    assert replay["idempotent"] is True
    assert len(db.get_open_position_ledger("acc")) == 1
    assert db.get_open_position_ledger("acc")[0].quantity == pytest.approx(0.5)
