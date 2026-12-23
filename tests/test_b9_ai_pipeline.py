from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from config.settings import Settings
from core.engine import RoboTraderUnified
from core.model_voting import aggregate_model_votes
from database_manager import DatabaseManager
from execution.trading_gates import TradingGateEvaluator
from learning.model_registry import ModelRegistryStore

WEIGHTS = {"transformer": 0.30, "lstm": 0.30, "ensemble": 0.40}


def _hash(char: str) -> str:
    return char * 64


def _qualified_metrics(accuracy=0.55, net_return=0.02, overfit=False):
    return {
        "validation": {
            "directional_accuracy": accuracy,
            "net_return_sum": net_return,
            "mse_better_than_zero": True,
        },
        "test": {
            "directional_accuracy": accuracy,
            "net_return_sum": net_return,
            "mse_better_than_zero": True,
        },
        "overfitting": {"overfit": overfit},
    }


@pytest.fixture()
def registry_store(tmp_path):
    manager = DatabaseManager(f"sqlite:///{tmp_path / 'b9-registry.db'}")
    manager.create_tables()
    yield ModelRegistryStore(manager)
    manager.engine.dispose()


def _register(store, version, metrics, *, config=None):
    store.register(
        model_name="transformer",
        version=version,
        artifact_hash=_hash("a"),
        dataset_hash=_hash("b"),
        metrics_oos=metrics,
        training_config=config or {"seed": 42, "min_directional_accuracy": 0.52},
        status="candidate",
    )


def test_registry_refuses_activation_without_oos_metrics(registry_store):
    _register(registry_store, "missing-oos", {"train": {"directional_accuracy": 0.9}})

    with pytest.raises(ValueError, match="não qualificado"):
        registry_store.activate("missing-oos")
    assert registry_store.active_version("transformer") is None


def test_registry_refuses_low_accuracy_candidate(registry_store):
    _register(registry_store, "low-accuracy", _qualified_metrics(accuracy=0.51))

    with pytest.raises(ValueError, match="acurácia"):
        registry_store.activate("low-accuracy")


def test_registry_refuses_negative_net_return_candidate(registry_store):
    _register(registry_store, "negative-return", _qualified_metrics(net_return=-0.01))

    with pytest.raises(ValueError, match="retorno"):
        registry_store.activate("negative-return")


def test_registry_refuses_overfit_candidate(registry_store):
    _register(registry_store, "overfit", _qualified_metrics(overfit=True))

    with pytest.raises(ValueError, match="overfitting"):
        registry_store.activate("overfit")


def test_registry_activates_only_qualified_candidate(registry_store):
    _register(registry_store, "qualified", _qualified_metrics())

    registry_store.activate("qualified")

    assert registry_store.active_version("transformer") == "qualified"
    assert registry_store.verify_active_artifact("transformer", "qualified", _hash("a"))


def _engine_for_approval(production: bool):
    engine = object.__new__(RoboTraderUnified)
    engine.neural_models_ready = True
    engine.neural_model_versions = {"transformer": "tx-v1", "lstm": "lstm-v1"}
    engine.neural_production_eligible = {"transformer": production, "lstm": production}
    engine.ensemble_model = SimpleNamespace(
        is_trained=True,
        metadata={"model_version": "ens-v1", "production_eligible": production},
    )
    return engine


def test_runtime_approval_rejects_synthetic_non_production_models():
    report = _engine_for_approval(production=False)._model_approval_report()

    assert report["approved"] is False
    assert any("production_eligible" in reason for reason in report["reasons"])


def test_runtime_approval_accepts_complete_production_versions():
    report = _engine_for_approval(production=True)._model_approval_report()

    assert report["approved"] is True
    assert report["model_versions"] == {
        "transformer": "tx-v1",
        "lstm": "lstm-v1",
        "ensemble": "ens-v1",
    }


def test_runtime_approval_rejects_incomplete_version_set():
    engine = _engine_for_approval(production=True)
    engine.neural_model_versions = {"transformer": "tx-v1"}

    report = engine._model_approval_report()

    assert report["approved"] is False
    assert any("versões" in reason for reason in report["reasons"])


def _vote(model, action, confidence, version):
    return {"model": model, "action": action, "confidence": confidence, "version": version, "status": "ready"}


def test_voting_buy_is_deterministic_and_versioned():
    report = aggregate_model_votes(
        [_vote("transformer", "buy", 0.8, "t1"), _vote("lstm", "buy", 0.7, "l1"), _vote("ensemble", "buy", 0.9, "e1")],
        WEIGHTS,
        minimum_available_weight=1.0,
        minimum_action_confidence=0.6,
    )

    assert report["status"] == "ready"
    assert report["action"] == "buy"
    assert report["model_versions"] == {"transformer": "t1", "lstm": "l1", "ensemble": "e1"}


def test_voting_disagreement_returns_hold():
    report = aggregate_model_votes(
        [_vote("transformer", "buy", 0.9, "t1"), _vote("lstm", "sell", 0.9, "l1"), _vote("ensemble", "buy", 0.9, "e1")],
        WEIGHTS,
        minimum_available_weight=1.0,
    )

    assert report["action"] == "hold"
    assert report["status"] == "model_disagreement"


def test_voting_missing_ensemble_never_neutralizes_missing_weight():
    report = aggregate_model_votes(
        [_vote("transformer", "buy", 0.9, "t1"), _vote("lstm", "buy", 0.9, "l1")],
        WEIGHTS,
        minimum_available_weight=1.0,
    )

    assert report["action"] == "hold"
    assert report["status"] == "insufficient_model_coverage"


class FakeSettings:
    def __init__(self):
        self.MANUAL_TRADING_ENABLED = False
        self.AUTONOMOUS_TRADING_ENABLED = True
        self.LIVE_TRADING_ENABLED = False
        self.LIVE_MODE = False
        self.LIVE_KILL_SWITCH = True
        self.MARKET_ADAPTER = "binance"
        self.BINANCE_MODE = "simulated"
        self.TENANT_MODE = "single"
        self.MIN_CONFIDENCE_THRESHOLD = 0.60
        self.CIRCUIT_BREAKER_ENABLED = False
        self.EXECUTION_EMERGENCY_DISABLE = False


class FakeDB:
    def __init__(self):
        self.account = SimpleNamespace(balance=10000.0, initial_capital=10000.0)
        self.positions = []

    def get_account_state(self, account_id):
        return self.account

    def get_open_runtime_positions(self, account_id):
        return list(self.positions)

    def get_daily_pnl(self, account_id, as_of):
        return None

    def create_system_log(self, *args, **kwargs):
        return None


class FakeRisk:
    def validate_order(self, order, balance, context):
        return {"valid": True, "quantity": order["quantity"], "stop_loss": 95.0, "take_profit": 110.0}

    def validate_exit(self, position, price, context):
        return {"valid": True}


class FakeConnector:
    is_connected = True

    def canonical_symbol(self, symbol):
        return str(symbol).upper()


def _evaluator():
    db = FakeDB()
    engine = SimpleNamespace(db_manager=db, redis_cache=SimpleNamespace(is_persistent=True))
    evaluator = TradingGateEvaluator(FakeSettings(), db, "default_account", FakeConnector(), FakeRisk(), engine)
    return evaluator, db


def _ai_order(**overrides):
    order = {
        "symbol": "BTC/USDT",
        "action": "buy",
        "quantity": 0.01,
        "price": 100.0,
        "confidence": 0.95,
        "signal_validated": True,
        "source": "ai",
    }
    order.update(overrides)
    return order


def _approved_vote(action="buy"):
    return {
        "status": "ready",
        "action": action,
        "confidence": 0.95,
        "approved": True,
        "model_versions": {"transformer": "t1", "lstm": "l1", "ensemble": "e1"},
    }


def test_ai_buy_passes_with_qualified_vote_and_trend():
    evaluator, _ = _evaluator()
    report = evaluator.evaluate_entry(
        _ai_order(),
        source="ai",
        mode="auto",
        account_balance=10000.0,
        market_context={"trend_alignment": {"passed": True}, "model_vote": _approved_vote()},
        user_id="b9-user",
        reconciliation_error=None,
    )

    assert report.allowed is True
    assert report.effective_action == "buy"


def test_ai_hold_vote_blocks_entry_deterministically():
    evaluator, _ = _evaluator()
    vote = _approved_vote("hold")
    report = evaluator.evaluate_entry(
        _ai_order(),
        source="ai",
        mode="auto",
        account_balance=10000.0,
        market_context={"trend_alignment": {"passed": True}, "model_vote": vote},
        user_id="b9-user",
        reconciliation_error=None,
    )

    assert report.allowed is False
    assert report.failed_gate == "G5"
    assert report.effective_action == "hold"


def test_ai_unapproved_model_blocks_entry():
    evaluator, _ = _evaluator()
    vote = _approved_vote()
    vote["approved"] = False
    report = evaluator.evaluate_entry(
        _ai_order(),
        source="ai",
        mode="auto",
        account_balance=10000.0,
        market_context={"trend_alignment": {"passed": True}, "model_vote": vote},
        user_id="b9-user",
        reconciliation_error=None,
    )

    assert report.allowed is False
    assert report.failed_gate == "G4"


def test_ai_sell_requires_persisted_position():
    evaluator, _ = _evaluator()
    report = evaluator.evaluate_entry(
        _ai_order(action="sell"),
        source="ai",
        mode="auto",
        account_balance=10000.0,
        market_context={"trend_alignment": {"passed": True}, "model_vote": _approved_vote("sell")},
        user_id="b9-user",
        reconciliation_error=None,
    )

    assert report.allowed is False
    assert report.failed_gate == "G10"


def test_position_reduction_uses_exit_gate_without_new_model_vote():
    evaluator, db = _evaluator()
    db.positions = [SimpleNamespace(symbol="BTC/USDT", action="buy", quantity=0.01, entry_price=100.0)]
    report = evaluator.evaluate_exit(
        {"symbol": "BTC/USDT", "action": "sell", "quantity": 0.01, "price": 102.0},
        source="ai",
        mode="auto",
        position={"symbol": "BTC/USDT", "action": "buy", "quantity": 0.01, "entry_price": 100.0},
        price=102.0,
        market_context={},
        reconciliation_error=None,
    )

    assert report.allowed is True
    assert report.effective_action == "sell"
    assert next(g for g in report.gates if g.gate_id == "G4").status == "not_applicable_exit"
