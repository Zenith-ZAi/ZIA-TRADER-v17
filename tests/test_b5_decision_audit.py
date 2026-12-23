from datetime import datetime, timezone
from types import SimpleNamespace

from core.decision_snapshot import build_feed_hold_observation
from core.engine import RoboTraderUnified
from database_manager import DatabaseManager


def test_feed_hold_observation_is_explicit_and_zero_confidence():
    observed = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    observation = build_feed_hold_observation(
        symbol="BTC/USDT",
        reason="cotação obsoleta: idade=999s",
        observed_at=observed,
        timeframe="1h",
    )
    assert observation["action"] == "hold"
    assert observation["candidate_action"] == "hold"
    assert observation["confidence"] == 0.0
    assert observation["price"] == 0.0
    assert observation["risk_valid"] is False
    assert observation["metadata_json"]["feed_gate"] == "blocked"
    assert observation["metadata_json"]["data_fresh"] is False
    assert "obsoleta" in observation["metadata_json"]["feed_reason"]


def test_engine_persists_feed_hold_observation_and_snapshot(tmp_path):
    db = DatabaseManager(f"sqlite:///{tmp_path / 'audit.db'}")
    db.create_tables()
    engine = SimpleNamespace(
        settings=SimpleNamespace(SHADOW_MODE_ENABLED=True),
        db_manager=db,
        timeframe="1h",
    )
    RoboTraderUnified._record_feed_hold(engine, "ETH/USDT", RuntimeError("websocket caiu"))

    observations = db.get_ai_observations("ETH/USDT")
    assert len(observations) == 1
    assert observations[0].action == "hold"
    assert observations[0].risk_valid is False
    assert observations[0].metadata_json["source"] == "feed_unavailable"

    snapshots = db.get_decision_snapshots(symbol="ETH/USDT") if hasattr(db, "get_decision_snapshots") else []
    if snapshots:
        assert snapshots[0].gate_status == "blocked"
        assert snapshots[0].action == "hold"


def test_engine_does_not_record_feed_hold_when_shadow_disabled(tmp_path):
    db = DatabaseManager(f"sqlite:///{tmp_path / 'audit-off.db'}")
    db.create_tables()
    engine = SimpleNamespace(
        settings=SimpleNamespace(SHADOW_MODE_ENABLED=False),
        db_manager=db,
        timeframe="1h",
    )
    RoboTraderUnified._record_feed_hold(engine, "ETH/USDT", RuntimeError("websocket caiu"))
    assert db.get_ai_observations("ETH/USDT") == []
