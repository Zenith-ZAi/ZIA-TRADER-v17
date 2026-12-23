"""B15 controlled candle-analysis and credential-safety contracts; no orders."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from core.candle_analysis import analyze_candles
from core.historical_replay import load_ohlcv_csv
from database_manager import DatabaseManager
from scripts.sandbox.b15_preflight import credentials
from tests.test_b14_integration import make_harness


ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data/replay/b14/binance_btcusdt_60m_last120.csv"


def frame(count=100, slope=0.1):
    index = pd.date_range("2026-01-01", periods=count, freq="1h", tz="UTC")
    close = 100 + np.arange(count) * slope
    return pd.DataFrame({"timestamp": index, "open": close - 0.02, "high": close + 0.3,
                         "low": close - 0.3, "close": close, "volume": np.linspace(100, 200, count)}, index=index)


def at_end(data):
    return analyze_candles(data, as_of=(data.index[-1] + pd.Timedelta(hours=1)).to_pydatetime())


def test_candle_analysis_has_no_future_leakage_or_execution_authority():
    data = frame()
    baseline = at_end(data)
    changed = data.copy()
    changed.loc[changed.index[-1], ["open", "high", "low", "close"]] *= 5
    changed.loc[changed.index[-1], "high"] = changed.loc[changed.index[-1], "close"] + 1
    cutoff = data.index[-2] + pd.Timedelta(minutes=1)
    prior = analyze_candles(data[data.index < cutoff], as_of=cutoff.to_pydatetime())
    future_changed = analyze_candles(changed, as_of=cutoff.to_pydatetime())
    assert prior["indicators"] == future_changed["indicators"]
    assert np.isfinite(prior["score"])
    assert baseline["execution_authorized"] is False
    assert baseline["production_eligible"] is False
    assert baseline["orders_sent"] == 0
    assert baseline["action"] in {"buy", "sell", "hold"}


@pytest.mark.parametrize("mutation,status", [
    ("empty", "insufficient_history"), ("short", "insufficient_history"),
    ("nan", "bad_data_quality"), ("ohlc", "bad_data_quality"),
    ("zero_volume", "missing_volume"), ("no_volume", "missing_volume"),
    ("stale", "stale_data"), ("unsupported", "unsupported_timeframe"),
])
def test_invalid_candles_fail_closed(mutation, status):
    data = frame()
    as_of = (data.index[-1] + pd.Timedelta(hours=1)).to_pydatetime()
    if mutation == "empty": data = pd.DataFrame()
    elif mutation == "short": data = data.head(10)
    elif mutation == "nan": data.loc[data.index[-1], "close"] = np.nan
    elif mutation == "ohlc": data.loc[data.index[-1], "high"] = 0
    elif mutation == "zero_volume": data["volume"] = 0
    elif mutation == "no_volume": data = data.drop(columns=["volume"])
    elif mutation == "stale": as_of = (data.index[-1] + pd.Timedelta(days=2)).to_pydatetime()
    result = analyze_candles(data, "unsupported" if mutation == "unsupported" else "1h", as_of=as_of)
    assert result["status"] == status, result
    assert result["action"] == "hold"
    assert result["execution_authorized"] is False


def test_current_open_candle_removed_and_timezone_normalized(monkeypatch):
    import core.candle_analysis as module
    original = module.build_feature_frame
    def neutral(ohlcv):
        values = original(ohlcv)
        values["rsi_norm"] = 0.0
        values["macd_norm"] = 0.0
        return values
    monkeypatch.setattr(module, "build_feature_frame", neutral)
    data = frame(slope=0.0).copy()
    data.index = data.index.tz_localize(None)
    as_of = (data.index[-1] + pd.Timedelta(minutes=10)).to_pydatetime().replace(tzinfo=None)
    result = analyze_candles(data, "1h", as_of=as_of)
    assert result["observed_at"].endswith("+00:00")
    assert result["observed_at"] == data.index[-2].tz_localize("UTC").isoformat()
    assert result["data_age_seconds"] == 600
    assert "candle_aberta_removida" in result["reasons"]


def test_disagreeing_indicators_cannot_emit_directional_context(monkeypatch):
    import core.candle_analysis as module
    original = module.build_feature_frame
    def conflict(ohlcv):
        values = original(ohlcv)
        values.iloc[-1, values.columns.get_loc("macd_norm")] = -1.0
        return values
    monkeypatch.setattr(module, "build_feature_frame", conflict)
    result = at_end(frame())
    assert result["status"] == "contradictory"
    assert result["action"] == "hold"
    assert "indicadores relevantes contraditórios" in result["reasons"]


def test_candle_anatomy_doji_and_engulfing_are_non_directional(monkeypatch):
    import core.candle_analysis as module
    original = module.build_feature_frame
    def neutral_features(ohlcv):
        values = original(ohlcv)
        values["macd_norm"] = 0.0
        values["rsi_norm"] = 0.0
        return values
    monkeypatch.setattr(module, "build_feature_frame", neutral_features)
    data = frame(slope=0)
    data.loc[data.index[-2], ["open", "close", "high", "low"]] = [100, 101, 101.2, 99.8]
    data.loc[data.index[-1], ["open", "close", "high", "low"]] = [100.8, 102, 102.3, 100.6]
    result = at_end(data)
    assert result["candle"]["direction"] == "bullish"
    assert result["candle"]["body_ratio"] > 0
    assert all(pattern["directional"] is False and pattern["requires_confirmation"] for pattern in result["patterns"])
    doji = frame(slope=0)
    doji.loc[doji.index[-1], ["open", "close", "high", "low"]] = [100, 100, 101, 99]
    assert at_end(doji)["candle"]["direction"] == "doji"
    assert "doji" in [pattern["name"] for pattern in at_end(doji)["patterns"]]


def test_candle_analysis_real_archive_is_deterministic():
    data, _ = load_ohlcv_csv(CSV)
    first = at_end(data)
    assert first == at_end(data)
    assert first["status"] not in {"bad_indicators", "insufficient_history"}


def test_api_requires_authentication_and_validates_parameters(tmp_path):
    harness = make_harness(tmp_path)
    url = "/market/candles/analysis?symbol=BTCUSDT"
    assert harness.client.get(url).status_code == 401
    assert harness.client.get(url, headers=harness.headers).status_code == 200
    for query in ["timeframe=invalid", "limit=20", "limit=1000", "source=mainnet", "symbol=%3Cscript%3E"]:
        response = harness.client.get(url + "&" + query, headers=harness.headers)
        assert response.status_code == 400, (query, response.text)
    harness.client.close()


def test_api_reads_persisted_real_archive_with_mocked_clock_not_order(tmp_path, monkeypatch):
    import api.routers.market as market_router
    harness = make_harness(tmp_path)
    data, _ = load_ohlcv_csv(CSV)
    candles = [{"source": "binance_public", "asset_class": "crypto", "symbol": "BTC/USDT", "timeframe": "1h",
                "timestamp": timestamp.to_pydatetime(), "open": row.open, "high": row.high, "low": row.low,
                "close": row.close, "volume": row.volume} for timestamp, row in data.iloc[-60:].iterrows()]
    assert harness.db.upsert_market_candles(candles) == 60
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return data.index[-1].to_pydatetime().replace(minute=10, tzinfo=timezone.utc)
    import core.candle_analysis as candle_module
    monkeypatch.setattr(market_router, "datetime", FrozenDatetime)
    monkeypatch.setattr(candle_module, "datetime", FrozenDatetime)
    response = harness.client.get("/market/candles/analysis?symbol=BTC/USDT&source=binance_public&limit=60", headers=harness.headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rows_closed"] == 59
    assert body["data_mode"] == "persisted_provider_candles_not_execution"
    assert body["execution_mode"] == "read_only_candle_analysis"
    assert body["orders_sent"] == 0
    import asyncio
    assert not asyncio.run(harness.broker.get_open_orders())
    assert not asyncio.run(harness.broker.get_positions())
    harness.client.close()


def test_api_db_failure_is_sanitized(tmp_path):
    harness = make_harness(tmp_path)
    harness.db.SessionLocal = lambda: (_ for _ in ()).throw(RuntimeError("postgres password=never-print"))
    response = harness.client.get("/market/candles/analysis?symbol=BTCUSDT", headers=harness.headers)
    assert response.status_code == 503
    assert "never-print" not in response.text
    harness.client.close()


def test_credentials_report_only_masks_and_never_serializes_values(monkeypatch):
    import scripts.sandbox.b15_preflight as preflight
    monkeypatch.setenv("BINANCE_TESTNET_KEY", "mask-probe-never-output")
    monkeypatch.setenv("BINANCE_TESTNET_SECRET", "mask-secret-never-output")
    monkeypatch.setenv("ZIA_AWS_KMS_KEY_ID", "arn:mask-probe")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "mask-aws-key-never-output")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "mask-aws-secret-never-output")
    monkeypatch.setenv("ALPHA_VANTAGE_API_KEY", "mask-alpha-never-output")
    monkeypatch.setenv("COINGECKO_API_KEY", "mask-cg-never-output")
    report = credentials(SimpleNamespace())
    rendered = repr(report)
    assert all(value["available"] for value in report.values())
    for value in ["mask-probe-never-output", "mask-secret-never-output", "mask-aws-key-never-output", "mask-aws-secret-never-output", "mask-alpha-never-output", "mask-cg-never-output"]:
        assert value not in rendered
