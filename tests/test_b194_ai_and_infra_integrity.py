from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from config.startup_validation import production_configuration_errors
from core.model_voting import aggregate_model_votes

APPROVED_WEIGHTS = {"transformer": 0.30, "lstm": 0.30, "ensemble": 0.40}
ROOT = Path(__file__).resolve().parents[1]


def test_voting_approved_weights_and_fail_closed_hold_invariants():
    assert abs(sum(APPROVED_WEIGHTS.values()) - 1.0) < 1e-9

    # Missing models -> HOLD
    res_empty = aggregate_model_votes([], APPROVED_WEIGHTS)
    assert res_empty["action"] == "hold"

    # NaN / Inf confidence -> HOLD
    res_nan = aggregate_model_votes(
        [
            {"model": "transformer", "action": "buy", "confidence": float("nan"), "version": "v1"},
            {"model": "lstm", "action": "buy", "confidence": 0.8, "version": "v1"},
            {"model": "ensemble", "action": "buy", "confidence": 0.8, "version": "v1"},
        ],
        APPROVED_WEIGHTS,
    )
    assert res_nan["action"] == "hold"

    res_inf = aggregate_model_votes(
        [
            {"model": "transformer", "action": "buy", "confidence": float("inf"), "version": "v1"},
            {"model": "lstm", "action": "buy", "confidence": 0.8, "version": "v1"},
            {"model": "ensemble", "action": "buy", "confidence": 0.8, "version": "v1"},
        ],
        APPROVED_WEIGHTS,
    )
    assert res_inf["action"] == "hold"

    # Conflicting directional votes -> HOLD
    res_conflict = aggregate_model_votes(
        [
            {"model": "transformer", "action": "buy", "confidence": 0.9, "version": "v1"},
            {"model": "lstm", "action": "sell", "confidence": 0.9, "version": "v1"},
            {"model": "ensemble", "action": "buy", "confidence": 0.9, "version": "v1"},
        ],
        APPROVED_WEIGHTS,
    )
    assert res_conflict["action"] == "hold"
    assert res_conflict["status"] == "model_disagreement"

    # Insufficient confidence -> HOLD
    res_low_conf = aggregate_model_votes(
        [
            {"model": "transformer", "action": "buy", "confidence": 0.4, "version": "v1"},
            {"model": "lstm", "action": "buy", "confidence": 0.4, "version": "v1"},
            {"model": "ensemble", "action": "buy", "confidence": 0.4, "version": "v1"},
        ],
        APPROVED_WEIGHTS,
        minimum_action_confidence=0.65,
    )
    assert res_low_conf["action"] == "hold"
    assert res_low_conf["status"] == "low_confidence_hold"


def test_vps_staging_database_auth_configuration_validates_cleanly():
    cfg = SimpleNamespace(
        ENVIRONMENT="staging",
        SECRET_KEY="s" * 48,
        ALGORITHM="HS256",
        CORS_ALLOWED_ORIGINS="https://staging.example.com",
        METRICS_TOKEN="m" * 40,
        CORS_ALLOW_CREDENTIALS=False,
        CREDENTIAL_VAULT_BACKEND="aws-kms",
        EXCHANGE_CREDENTIAL_SOURCE="vault",
        DEMO_AUTH_ENABLED=False,
        AUTH_MODE="database",
        AUTH_COOKIE_SECURE=True,
        AUTH_COOKIE_SAMESITE="strict",
        AUTH_REGISTRATION_ENABLED=False,
        AUTH_ACCESS_TOKEN_MINUTES=15,
        AUTH_REFRESH_TOKEN_DAYS=14,
        AUTH_SESSION_ABSOLUTE_DAYS=30,
        AUTH_PASSWORD_RESET_RETURN_TOKEN=False,
        AUTO_START_ENGINES=False,
        LIVE_TRADING_ENABLED=False,
        LIVE_MODE=False,
        AUTONOMOUS_TRADING_ENABLED=False,
        MANUAL_TRADING_ENABLED=False,
        NEURAL_MODELS_ENABLED=False,
        EXCHANGE_GATEWAY_READ_ONLY_ENABLED=False,
        LIVE_KILL_SWITCH=True,
        SHADOW_MODE_ENABLED=True,
        BINANCE_MODE="simulated",
        REQUIRE_PERSISTENT_DATABASE=True,
        REQUIRE_PERSISTENT_REDIS=True,
        DATABASE_URL="postgresql+psycopg2://zia:pw@db:5432/zia_trader",
        REDIS_URL="redis://:pw@redis:6379/0",
        REQUIRE_ALEMBIC_HEAD=True,
        RATE_LIMIT_BACKEND="redis",
        RATE_LIMIT_REDIS_URL="redis://:pw@redis:6379/1",
    )
    assert production_configuration_errors(cfg) == []


def test_vps_compose_and_env_templates_support_database_auth_mode():
    compose_text = (ROOT / "docker-compose.vps.yml").read_text(encoding="utf-8")
    assert "AUTH_MODE: ${AUTH_MODE:-env}" in compose_text
    assert "LIVE_TRADING_ENABLED: \"false\"" in compose_text
    for tpl in (".env.staging.example", ".env.vps.example", ".env.production.example"):
        text = (ROOT / tpl).read_text(encoding="utf-8")
        assert "AUTH_MODE=database" in text
        assert "LIVE_TRADING_ENABLED=false" in text
        assert "LIVE_KILL_SWITCH=true" in text
