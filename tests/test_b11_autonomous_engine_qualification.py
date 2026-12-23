from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from config.settings import Settings
from core.reconciliation import OrderReconciler
from database_manager import DatabaseManager
from execution.binance_adapter import BinanceSpotAdapter
from execution.execution_engine import ExecutionEngine
from execution.oco_manager import OCOManager
from execution.trading_gates import TradingGateEvaluator


class FakeRedis:
    is_persistent = True

    def __init__(self):
        self.states = {}

    async def set_state(self, key, value, expire=None):
        self.states[key] = value

    async def get_state(self, key):
        return self.states.get(key)

    async def delete_state(self, key):
        self.states.pop(key, None)


class FakeConnector:
    is_connected = True

    def canonical_symbol(self, symbol):
        return str(symbol).upper()


class FakeRisk:
    def validate_order(self, order, balance, context):
        return {"valid": True, "quantity": order["quantity"], "stop_loss": 95.0, "take_profit": 110.0}

    def validate_exit(self, position, price, context):
        return {"valid": True}


class FakeGateDB:
    def __init__(self):
        self.account = SimpleNamespace(balance=10000.0, initial_capital=10000.0)

    def get_account_state(self, account_id):
        return self.account

    def get_open_runtime_positions(self, account_id):
        return []

    def get_daily_pnl(self, account_id, as_of):
        return None

    def create_system_log(self, *args, **kwargs):
        return None


def _gate_settings(environment: str):
    return SimpleNamespace(
        ENVIRONMENT=environment,
        MANUAL_TRADING_ENABLED=False,
        AUTONOMOUS_TRADING_ENABLED=True,
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        LIVE_KILL_SWITCH=True,
        MARKET_ADAPTER="binance",
        BINANCE_MODE="simulated",
        TENANT_MODE="single",
        MIN_CONFIDENCE_THRESHOLD=0.60,
        QUOTE_MAX_AGE_SECONDS=60,
        CIRCUIT_BREAKER_ENABLED=False,
        EXECUTION_EMERGENCY_DISABLE=False,
    )


def _evaluator(environment: str):
    db = FakeGateDB()
    engine = SimpleNamespace(db_manager=db, redis_cache=SimpleNamespace(is_persistent=True))
    return TradingGateEvaluator(
        _gate_settings(environment),
        db,
        "default_account",
        FakeConnector(),
        FakeRisk(),
        engine,
    )


def _order(**overrides):
    value = {
        "symbol": "BTC/USDT",
        "action": "buy",
        "quantity": 0.01,
        "price": 100.0,
        "confidence": 0.95,
        "signal_validated": True,
        "source": "ai",
    }
    value.update(overrides)
    return value


def test_b11_g2_blocks_missing_quote_timestamp_in_production_and_staging():
    for environment in ("production", "staging"):
        report = _evaluator(environment).evaluate_entry(
            _order(),
            source="ai",
            mode="auto",
            account_balance=10000.0,
            market_context={
                "trend_alignment": {"passed": True},
                "model_vote": {
                    "status": "ready",
                    "action": "buy",
                    "confidence": 0.95,
                    "approved": True,
                    "model_versions": {"transformer": "t", "lstm": "l", "ensemble": "e"},
                },
            },
            user_id="b11-user",
            reconciliation_error=None,
        )
        gate = next(item for item in report.gates if item.gate_id == "G2")
        assert gate.status == "quote_timestamp_missing"
        assert report.failed_gate == "G2"


def test_b11_g2_accepts_timestamped_quote_and_rejects_stale_quote():
    now = datetime.now(timezone.utc)
    valid = _evaluator("production").evaluate_entry(
        _order(quote_observed_at=now.isoformat()),
        source="manual",
        mode="manual",
        account_balance=10000.0,
        market_context={},
        user_id="b11-user",
        reconciliation_error=None,
    )
    assert next(item for item in valid.gates if item.gate_id == "G2").passed is True

    stale = _evaluator("production").evaluate_entry(
        _order(quote_observed_at=(now - timedelta(minutes=10)).isoformat()),
        source="manual",
        mode="manual",
        account_balance=10000.0,
        market_context={},
        user_id="b11-user",
        reconciliation_error=None,
    )
    assert next(item for item in stale.gates if item.gate_id == "G2").status == "stale_quote"
    assert stale.failed_gate == "G2"


def test_b11_oco_normalizes_stop_and_take_profit_before_protection_orders():
    class Exchange:
        is_connected = True

        def __init__(self):
            self.placed = []

        async def normalize_order_values(self, symbol, quantity, price):
            return {"quantity": 0.01639, "price": round(float(price), 2)}

        async def place_protection_order(self, payload):
            self.placed.append(dict(payload))
            return {"status": "success", "order_id": f"prot-{len(self.placed)}"}

    class DB:
        def __init__(self):
            self.rows = {}

        def upsert_protection_order(self, account_id, protection):
            self.rows[protection["client_order_id"]] = dict(protection)

        def update_protection_order(self, client_order_id, **changes):
            self.rows[client_order_id].update(changes)

    exchange = Exchange()
    db = DB()
    manager = OCOManager(exchange, db, "b11-account")
    result = asyncio.run(
        manager.attach_protection(
            {"symbol": "BTC/USDT", "action": "buy", "filled_quantity": 0.01639, "client_order_id": "parent-b11"},
            45953.937,
            49290.417,
        )
    )

    assert result["status"] == "success"
    assert [item["stop_price"] for item in exchange.placed] == [45953.94, 49290.42]
    assert [item["limit_price"] for item in exchange.placed] == [45953.94, 49290.42]
    assert all(item["quantity"] == 0.01639 for item in exchange.placed)


def test_b11_oco_cancel_for_symbol_closes_all_active_protections():
    class Exchange:
        def __init__(self):
            self.cancelled = []

        async def cancel_order(self, order_id):
            self.cancelled.append(order_id)
            return {"status": "success", "order_id": order_id, "exchange_status": "CANCELED"}

    class DB:
        def __init__(self):
            self.rows = {
                "sl-btc": {"client_order_id": "sl-btc", "symbol": "BTCUSDT", "exchange_order_id": "1"},
                "tp-btc": {"client_order_id": "tp-btc", "symbol": "BTC/USDT", "exchange_order_id": "2"},
                "sl-eth": {"client_order_id": "sl-eth", "symbol": "ETHUSDT", "exchange_order_id": "3"},
            }

        def list_active_protection_orders(self, account_id):
            return list(self.rows.values())

        def update_protection_order(self, client_order_id, **changes):
            self.rows[client_order_id].update(changes)

    exchange = Exchange()
    db = DB()
    result = asyncio.run(OCOManager(exchange, db, "b11-account").cancel_for_symbol("BTC/USDT"))

    assert result["status"] == "success"
    assert exchange.cancelled == ["1", "2"]
    assert db.rows["sl-btc"]["status"] == "canceled"
    assert db.rows["tp-btc"]["status"] == "canceled"
    assert "status" not in db.rows["sl-eth"]


def test_b11_reconciliation_recognizes_protections_without_hiding_normal_intents(tmp_path):
    db = DatabaseManager(f"sqlite:///{tmp_path / 'b11-reconcile.db'}")
    db.create_tables()
    db.upsert_protection_order(
        "b11-account",
        {
            "client_order_id": "zia_sl_b11",
            "parent_client_order_id": "entry-b11",
            "symbol": "BTCUSDT",
            "action": "sell",
            "order_type": "stop_loss_limit",
            "quantity": 0.01,
            "stop_price": 95.0,
            "status": "open",
        },
    )

    class Exchange:
        async def get_open_orders(self):
            return []

        async def get_positions(self):
            return []

    reconciler = OrderReconciler(db, Exchange(), account_id="b11-account")
    result = asyncio.run(reconciler.reconcile())
    assert result["status"] == "ok"
    assert result["protection_client_order_ids"] == ["zia_sl_b11"]
    assert result["local_intents_without_remote_order"] == []

    db.reserve_order_intent(
        "b11-account",
        "normal-intent-b11",
        {"symbol": "BTC/USDT", "action": "buy", "quantity": 0.01, "price": 100.0},
    )
    result = asyncio.run(reconciler.reconcile())
    assert result["status"] == "attention"
    assert "normal-intent-b11" in result["local_intents_without_remote_order"]


def test_b11_binance_open_orders_registers_symbol_for_cancel_after_restart():
    adapter = object.__new__(BinanceSpotAdapter)
    adapter._order_symbols = {}

    async def fake_request(method, path, params=None, signed=False):
        return [
            {
                "orderId": 12345,
                "clientOrderId": "zia_sl_b11",
                "symbol": "BTCUSDT",
                "status": "NEW",
                "side": "SELL",
                "origQty": "0.01000000",
                "executedQty": "0.00000000",
            }
        ]

    adapter._request = fake_request
    orders = asyncio.run(adapter.get_open_orders())

    assert orders[0]["order_id"] == "12345"
    assert adapter._order_symbols["12345"] == "BTCUSDT"


def _engine(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite:///{tmp_path / 'b11-engine.db'}",
        MARKET_ADAPTER="binance",
        BINANCE_MODE="simulated",
        ENVIRONMENT="development",
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        LIVE_KILL_SWITCH=True,
        OCO_ENABLED=True,
        CIRCUIT_BREAKER_ENABLED=False,
    )
    db = DatabaseManager(settings.DATABASE_URL)
    db.create_tables()

    class Exchange:
        is_connected = True

        def __init__(self):
            self.orders = []
            self.cancelled = []

        def canonical_symbol(self, symbol):
            return str(symbol).upper()

        async def place_order(self, symbol, action, order_type, quantity, price=None, client_order_id=None):
            self.orders.append({"symbol": symbol, "action": action, "quantity": float(quantity), "client_order_id": client_order_id})
            return {
                "status": "success",
                "order_id": f"ex-{len(self.orders)}",
                "filled_price": float(price or 100.0),
                "filled_quantity": float(quantity),
                "commission": 0.0,
            }

        async def place_protection_order(self, payload):
            return {"status": "success", "order_id": f"prot-{payload['client_order_id']}"}

        async def cancel_order(self, order_id):
            self.cancelled.append(order_id)
            return {"status": "success", "order_id": order_id, "exchange_status": "CANCELED"}

        async def get_open_orders(self):
            return []

        async def get_positions(self):
            return []

    exchange = Exchange()
    engine = ExecutionEngine(settings, exchange, FakeRedis(), db_manager=db, account_id="b11-account")
    return engine, exchange, db


def test_b11_execution_propagates_protection_and_cancels_it_on_exit(tmp_path):
    engine, exchange, db = _engine(tmp_path)
    entry = asyncio.run(
        engine.execute_order(
            {
                "symbol": "BTC/USDT",
                "action": "buy",
                "order_type": "market",
                "quantity": 0.01,
                "price": 100.0,
                "stop_loss": 95.0,
                "take_profit": 110.0,
                "client_order_id": "b11-entry-engine",
                "source": "manual",
            }
        )
    )
    assert entry["status"] == "success"
    assert entry["protection"]["status"] == "success"
    assert len(db.list_active_protection_orders("b11-account")) == 2

    exit_result = asyncio.run(
        engine.execute_order(
            {
                "symbol": "BTC/USDT",
                "action": "sell",
                "order_type": "market",
                "quantity": 0.01,
                "price": 101.0,
                "exit_reason": "b11_test",
                "client_order_id": "b11-exit-engine",
                "source": "manual",
            }
        )
    )
    assert exit_result["status"] == "success"
    assert exit_result["protection_cancel"]["status"] == "success"
    assert len(exchange.cancelled) == 2
    assert db.list_active_protection_orders("b11-account") == []
