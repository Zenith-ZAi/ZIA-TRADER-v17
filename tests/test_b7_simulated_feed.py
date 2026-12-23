from __future__ import annotations

import asyncio

import pandas as pd
from fastapi.testclient import TestClient

from api.application import create_app
from config.settings import Settings
from execution.exchange_connector import SimulatedExchangeAdapter


def test_simulated_candles_are_ohlcv_consistent_and_reproducible():
    settings = Settings(BINANCE_MODE="simulated", SIMULATED_DATA_SEED=42)
    adapter = SimulatedExchangeAdapter(settings)

    first = asyncio.run(adapter.get_historical_data("BTC/USDT", "1h", limit=48))
    second = asyncio.run(adapter.get_historical_data("BTC/USDT", "1h", limit=48))

    assert list(first.columns) == ["open", "high", "low", "close", "volume"]
    assert len(first) == 48
    assert not first.isna().any().any()
    assert (first["volume"] > 0).all()
    assert (first["high"] >= first[["open", "close"]].max(axis=1)).all()
    assert (first["low"] <= first[["open", "close"]].min(axis=1)).all()
    assert first.index.is_monotonic_increasing
    assert first.index.to_series().diff().dropna().eq(pd.Timedelta(hours=1)).all()
    pd.testing.assert_frame_equal(first, second)


def test_core_analysis_executes_on_valid_simulated_feed(tmp_path):
    settings = Settings(
        ENVIRONMENT="development",
        AUTO_START_ENGINES=False,
        DATABASE_URL=f"sqlite:///{tmp_path / 'b7-analysis.db'}",
        BINANCE_MODE="simulated",
        AUTH_MODE="env",
        AUTH_USERNAME="b7-analysis",
        AUTH_PASSWORD="b7-analysis-password",
        SECRET_KEY="b7-analysis-secret-key-material",
        NEURAL_MODELS_ENABLED=False,
        SIMULATED_DATA_SEED=42,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        token = client.post(
            "/token",
            data={"username": "b7-analysis", "password": "b7-analysis-password"},
        ).json()["access_token"]
        response = client.get(
            "/core/analyze?symbol=BTC/USDT&offline=true",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["signal"]["action"] in {"buy", "sell", "hold"}
    assert body["execution_authorized"] is False
    assert body["orders_sent"] == 0
    quality = body["snapshot"]["data_quality"]["1h"]
    assert quality["valid"] is True
    assert quality["missing_candles"] == 0
