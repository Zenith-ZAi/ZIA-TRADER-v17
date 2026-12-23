from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from config.settings import Settings
from database_manager import DatabaseManager
from execution.order_manager import OrderManager
from execution.trading_gates import GATE_IDS, TradingGateEvaluator


class FakeSettings:
    def __init__(self):
        self.MANUAL_TRADING_ENABLED = True
        self.AUTONOMOUS_TRADING_ENABLED = True
        self.ORDER_MANAGER_MODE = "manual"
        self.LIVE_TRADING_ENABLED = False
        self.LIVE_MODE = False
        self.LIVE_KILL_SWITCH = True
        self.MARKET_ADAPTER = "binance"
        self.BINANCE_MODE = "simulated"
        self.EXECUTION_EMERGENCY_DISABLE = False
        self.MIN_CONFIDENCE_THRESHOLD = 0.60
        self.CIRCUIT_BREAKER_ENABLED = False


class FakeDB:
    def __init__(self):
        self.account = SimpleNamespace(balance=10000.0, initial_capital=10000.0)
        self.positions = []
        self.logs = []
        self.fail_log = False

    def get_account_state(self, account_id):
        return self.account

    def get_open_runtime_positions(self, account_id):
        return list(self.positions)

    def get_daily_pnl(self, account_id, as_of):
        return None

    def create_system_log(self, level, message, component, account_id):
        if self.fail_log:
            raise RuntimeError("log indisponível")
        self.logs.append({"level": level, "message": message, "component": component})


class FakeRisk:
    def __init__(self, valid=True, reason="risco aprovado"):
        self.valid = valid
        self.reason = reason
        self.exit_valid = True

    def validate_order(self, order, balance, context):
        if not self.valid:
            return {"valid": False, "reason": self.reason}
        return {"valid": True, "quantity": float(order.get("quantity", 1.0)), "stop_loss": 95.0, "take_profit": 110.0}

    def validate_exit(self, position, price, context):
        return {"valid": self.exit_valid, "reason": "saída aprovada" if self.exit_valid else "saída reprovada"}

    def quote_equivalent_balance(self, balances, symbol, price):
        return float(balances.get("USDT", 0.0))


class FakeConnector:
    def __init__(self, connected=True):
        self.is_connected = connected

    def canonical_symbol(self, symbol):
        return str(symbol).upper()


class FakeEngine:
    def __init__(self):
        self.db_manager = FakeDB()
        self.redis_cache = SimpleNamespace(is_persistent=True)


def make_evaluator(*, risk=None, db=None, connector=None):
    db = db or FakeDB()
    connector = connector or FakeConnector()
    risk = risk or FakeRisk()
    engine = FakeEngine()
    engine.db_manager = db
    evaluator = TradingGateEvaluator(FakeSettings(), db, "default_account", connector, risk, engine)
    return evaluator, db, connector, risk


def entry_order(**overrides):
    data = {
        "symbol": "BTC/USDT",
        "action": "buy",
        "quantity": 0.01,
        "price": 100.0,
        "confidence": 0.95,
        "signal_validated": True,
    }
    data.update(overrides)
    return data


def model_vote(action="buy", approved=True):
    return {
        "status": "ready",
        "action": action,
        "confidence": 0.95,
        "approved": approved,
        "model_versions": {
            "transformer": "tx-v1",
            "lstm": "lstm-v1",
            "ensemble": "ens-v1",
        },
    }


def evaluate(evaluator, order=None, **kwargs):
    values = {
        "source": "manual",
        "mode": "manual",
        "account_balance": 10000.0,
        "market_context": {},
        "user_id": "b8-user",
        "reconciliation_error": None,
    }
    values.update(kwargs)
    return evaluator.evaluate_entry(order or entry_order(), **values)


def test_all_twelve_gates_are_reported_for_a_manual_buy():
    evaluator, db, _, _ = make_evaluator()
    report = evaluate(evaluator)

    assert report.allowed is True
    assert report.effective_action == "buy"
    assert tuple(gate.gate_id for gate in report.gates) == GATE_IDS
    assert all(gate.passed for gate in report.gates)
    assert db.logs and db.logs[-1]["component"] == "TradingGates"


def test_manual_sell_without_persisted_position_is_blocked_by_g10():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(evaluator, entry_order(action="sell"))

    assert report.allowed is False
    assert report.failed_gate == "G10"
    assert report.effective_action == "hold"
    assert "short" in report.rejection_reason


def test_ai_buy_without_model_vote_is_blocked_by_g4():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(
        evaluator,
        source="ai",
        mode="auto",
        market_context={"trend_alignment": {"passed": True}},
    )

    assert report.allowed is False
    assert report.failed_gate == "G4"
    assert "modelo" in report.rejection_reason.lower()


def test_ai_buy_with_hold_vote_is_blocked_by_g5():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(
        evaluator,
        source="ai",
        mode="auto",
        market_context={
            "trend_alignment": {"passed": True},
            "model_vote": model_vote(action="hold"),
        },
    )

    assert report.allowed is False
    assert report.failed_gate == "G5"
    assert report.effective_action == "hold"


def test_ai_buy_with_approved_buy_vote_passes():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(
        evaluator,
        source="ai",
        mode="auto",
        market_context={
            "trend_alignment": {"passed": True},
            "model_vote": model_vote(),
        },
    )

    assert report.allowed is True
    assert report.effective_action == "buy"


def test_invalid_market_data_is_blocked_by_g2():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(
        evaluator,
        entry_order(price=0.0),
        market_context={"data_quality": {"valid": False, "reason": "candle gap"}},
    )

    assert report.allowed is False
    assert report.failed_gate == "G2"


def test_stale_quote_is_blocked_by_g2():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(
        evaluator,
        entry_order(quote_observed_at="2020-01-01T00:00:00+00:00"),
    )

    assert report.allowed is False
    assert report.failed_gate == "G2"
    assert "validade" in report.rejection_reason


def test_risk_rejection_is_blocked_by_g7():
    evaluator, _, _, _ = make_evaluator(risk=FakeRisk(valid=False, reason="exposição máxima"))
    report = evaluate(evaluator)

    assert report.allowed is False
    assert report.failed_gate == "G7"
    assert "exposição" in report.rejection_reason


def test_missing_account_state_is_blocked_by_g8():
    db = FakeDB()
    db.account = None
    evaluator, _, _, _ = make_evaluator(db=db)
    report = evaluate(evaluator)

    assert report.allowed is False
    assert report.failed_gate == "G8"


def test_multi_tenant_mode_is_blocked_by_g8():
    evaluator, _, _, _ = make_evaluator()
    evaluator.settings.TENANT_MODE = "multi"
    report = evaluate(evaluator)

    assert report.allowed is False
    assert report.failed_gate == "G8"
    assert "multi-tenant" in report.rejection_reason


def test_disabled_manual_trading_is_blocked_by_g9():
    evaluator, _, _, _ = make_evaluator()
    evaluator.settings.MANUAL_TRADING_ENABLED = False
    report = evaluate(evaluator)

    assert report.allowed is False
    assert report.failed_gate == "G9"


def test_kill_switch_is_blocked_by_g11():
    evaluator, _, _, _ = make_evaluator()
    evaluator.settings.EXECUTION_EMERGENCY_DISABLE = True
    report = evaluate(evaluator)

    assert report.allowed is False
    assert report.failed_gate == "G11"


def test_reconciliation_failure_is_blocked_by_g12():
    evaluator, _, _, _ = make_evaluator()
    report = evaluate(evaluator, reconciliation_error="reconciliação incompleta")

    assert report.allowed is False
    assert report.failed_gate == "G12"


def test_audit_failure_fails_closed():
    db = FakeDB()
    db.fail_log = True
    evaluator, _, _, _ = make_evaluator(db=db)
    report = evaluate(evaluator)

    assert report.allowed is False
    assert report.failed_gate == "G12"
    assert report.audit_error


def test_exit_reduction_does_not_require_a_new_model_vote():
    evaluator, db, _, _ = make_evaluator()
    db.positions = [SimpleNamespace(symbol="BTC/USDT", action="buy", quantity=0.01, entry_price=100.0)]
    report = evaluator.evaluate_exit(
        {"symbol": "BTC/USDT", "action": "sell", "quantity": 0.01, "price": 102.0},
        source="manual",
        mode="manual",
        position={"symbol": "BTC/USDT", "action": "buy", "quantity": 0.01, "entry_price": 100.0},
        price=102.0,
        market_context={},
        reconciliation_error=None,
    )

    assert report.allowed is True
    assert report.effective_action == "sell"
    assert next(g for g in report.gates if g.gate_id == "G4").status == "not_applicable_exit"


def test_oversell_exit_is_blocked_by_g10():
    evaluator, db, _, _ = make_evaluator()
    db.positions = [SimpleNamespace(symbol="BTC/USDT", action="buy", quantity=0.01, entry_price=100.0)]
    report = evaluator.evaluate_exit(
        {"symbol": "BTC/USDT", "action": "sell", "quantity": 0.02, "price": 102.0},
        source="manual",
        mode="manual",
        position={"symbol": "BTC/USDT", "action": "buy", "quantity": 0.01, "entry_price": 100.0},
        price=102.0,
        market_context={},
        reconciliation_error=None,
    )

    assert report.allowed is False
    assert report.failed_gate == "G10"


class FakeRedis:
    is_persistent = True

    async def set_state(self, *args, **kwargs):
        return None

    async def get_state(self, *args, **kwargs):
        return None


class FakeReconciler:
    async def reconcile(self):
        return {"status": "ok"}


class FakeOrderEngine:
    def __init__(self, db):
        self.db_manager = db
        self.account_id = "default_account"
        self.redis_cache = FakeRedis()
        self.reconciler = FakeReconciler()
        self.executed = []

    async def execute_order(self, order):
        self.executed.append(order)
        return {"status": "success", "order_id": "fake-1", "filled_price": order["price"], "filled_quantity": order["quantity"]}


class PendingExchange(FakeConnector):
    async def get_account_balance(self):
        return {"USDT": 10000.0}

    async def get_market_data(self, symbol):
        return {"last": 100.0}

    async def place_order(self, *args, **kwargs):
        return {"status": "success"}


def test_duplicate_manual_entry_reuses_pending_token(tmp_path):
    settings = Settings(
        DATABASE_URL=f"sqlite:///{tmp_path / 'b8.db'}",
        MARKET_ADAPTER="binance",
        BINANCE_MODE="simulated",
        ORDER_MANAGER_MODE="manual",
        ORDER_CONFIRMATION_REQUIRED=True,
        MANUAL_TRADING_ENABLED=True,
        AUTONOMOUS_TRADING_ENABLED=False,
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        LIVE_KILL_SWITCH=True,
        CIRCUIT_BREAKER_ENABLED=False,
    )
    db = DatabaseManager(settings.DATABASE_URL)
    db.create_tables()
    db.create_or_update_account_state("default_account", 10000.0, 10000.0)
    exchange = PendingExchange()
    engine = FakeOrderEngine(db)
    manager = OrderManager(settings, exchange, engine)
    manager.risk_ai = FakeRisk()
    manager.gates.risk_ai = manager.risk_ai
    order = {"symbol": "BTC/USDT", "action": "buy", "quantity": 0.01, "price": 100.0}

    first = asyncio.run(manager.submit(order, source="manual", user_id="u1"))
    second = asyncio.run(manager.submit(order, source="manual", user_id="u1"))

    assert first["status"] == "pending_confirmation"
    assert second["status"] == "pending_confirmation"
    assert first["confirmation_token"] == second["confirmation_token"]
    assert second["deduplicated"] is True
    assert engine.executed == []


class NormalizingExchange:
    def __init__(self, quantity=0.001, price=99.9, error=None):
        self.quantity = quantity
        self.price = price
        self.error = error

    async def normalize_order_values(self, symbol, quantity, price=None):
        if self.error:
            raise ValueError(self.error)
        return {"quantity": self.quantity, "price": self.price}


def test_exchange_filters_floor_quantity_without_increasing_it():
    manager = object.__new__(OrderManager)
    manager.market_connector = NormalizingExchange(quantity=0.001, price=99.9)
    order = {"symbol": "BTC/USDT", "quantity": 0.0019, "price": 100.0}

    error = asyncio.run(manager._normalize_order_values(order))

    assert error is None
    assert order["quantity"] == 0.001
    assert order["price"] == 99.9
    assert order["exchange_normalization"]["requested_quantity"] == 0.0019


def test_exchange_filter_rejection_is_fail_closed():
    manager = object.__new__(OrderManager)
    manager.market_connector = NormalizingExchange(error="minNotional não atingido")

    error = asyncio.run(
        manager._normalize_order_values({"symbol": "BTC/USDT", "quantity": 0.0001, "price": 100.0})
    )

    assert "minNotional" in error
