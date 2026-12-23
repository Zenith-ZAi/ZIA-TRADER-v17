import asyncio
from contextlib import asynccontextmanager

import numpy as np
import pandas as pd
import pytest

from config.settings import Settings
from core.market_signals import calculate_market_signal
from database_manager import DatabaseManager
from execution.execution_engine import ExecutionEngine
from execution.ws_foundation import BinancePublicStream, StreamConfig, StreamState


def frame(closes, volumes=None):
    closes = np.array(closes, dtype=float)
    n = len(closes)
    index = pd.date_range("2026-01-01", periods=n, freq="1h", tz="UTC")
    opens = np.r_[closes[0], closes[:-1]]
    highs = np.maximum(opens, closes) * 1.001
    lows = np.minimum(opens, closes) * 0.999
    volume = np.array(volumes if volumes is not None else [1000.0] * n, dtype=float)
    return pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volume},
        index=index,
    )


def test_strong_bullish_trend_requires_confidence_confirmation():
    signal = calculate_market_signal(frame(np.linspace(100, 140, 80)))
    assert signal.candidate_action == "buy"
    assert signal.action == "hold"
    assert signal.confidence < 0.70
    assert "confiança abaixo do limiar" in " ".join(signal.reasons)
    assert signal.regime == "alta"


def test_strong_bearish_trend_produces_sell_with_evidence():
    signal = calculate_market_signal(frame(np.linspace(140, 100, 80)))
    assert signal.action == "sell"
    assert signal.confidence >= 0.70
    assert signal.status == "good"
    assert signal.reasons


def test_sideways_market_returns_hold():
    signal = calculate_market_signal(frame(100 + 0.05 * np.sin(np.arange(80))))
    assert signal.action == "hold"
    assert signal.candidate_action == "hold"
    assert signal.regime == "lateral"


def test_high_volatility_blocks_entry_even_with_direction():
    signal = calculate_market_signal(frame(100 * (1 + 0.05 * np.where(np.arange(80) % 2 == 0, 1, -1))))
    assert signal.action == "hold"
    assert signal.volatility > 0.08
    assert "volatilidade acima do limite" in " ".join(signal.reasons)


def test_sudden_price_movement_is_finite_and_directional():
    closes = np.r_[np.full(70, 100.0), 100.0, 108.0, 108.0, 108.0, 108.0, 108.0, 108.0, 108.0, 108.0, 108.0]
    signal = calculate_market_signal(frame(closes))
    assert signal.action == "buy"
    assert np.isfinite(signal.confidence)
    assert 0.0 <= signal.confidence <= 1.0
    assert signal.status == "good"


def test_false_breakout_does_not_trigger_entry():
    closes = np.r_[np.full(60, 100.0), 100.5, 101.0, 100.8, 100.2, 100.0, 100.1, 100.0, 100.0, 100.0,
                   100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0]
    signal = calculate_market_signal(frame(closes))
    assert signal.action == "hold"
    assert signal.candidate_action == "hold"


def test_confirmed_reversal_flips_direction():
    closes = np.r_[np.linspace(100, 130, 50), np.linspace(130, 105, 30)]
    signal = calculate_market_signal(frame(closes))
    assert signal.action == "sell"
    assert signal.confidence >= 0.70
    assert signal.regime == "baixa"


def test_insufficient_data_is_bad_data_hold():
    signal = calculate_market_signal(frame(np.linspace(100, 102, 10)))
    assert signal.action == "hold"
    assert signal.status == "bad_data"
    assert signal.confidence == 0.0
    assert "histórico insuficiente" in " ".join(signal.reasons)


def test_low_liquidity_does_not_force_entry():
    signal = calculate_market_signal(frame(np.linspace(100, 110, 80), volumes=[0.0001] * 80))
    assert signal.action == "hold"
    assert signal.confidence < 0.70


def test_websocket_interruption_reconnects_then_fails_without_fabricating_events():
    messages = []
    sleeps = []

    @asynccontextmanager
    async def failing_connect(*args, **kwargs):
        raise ConnectionError("websocket indisponível")
        yield  # pragma: no cover

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    stream = BinancePublicStream(
        StreamConfig(environment="testnet", url="wss://stream.testnet.binance.vision/ws", max_reconnect_attempts=2, backoff_base_seconds=0.5),
        on_message=messages.append,
        sleep=fake_sleep,
        connect=failing_connect,
    )
    state = asyncio.run(stream.run_forever())

    assert state == StreamState.FAILED
    assert stream.stats.connection_attempts == 3
    assert stream.stats.connects == 0
    assert stream.stats.last_error == "ConnectionError"
    assert messages == []
    assert sleeps == [1.0, 2.0]


class TimeoutExchange:
    async def place_order(self, *args, **kwargs):
        raise TimeoutError("exchange timeout")


def test_exchange_api_timeout_does_not_create_position(tmp_path):
    db = DatabaseManager(f"sqlite:///{tmp_path / 'timeout.db'}")
    db.create_tables()

    class FakeRedis:
        def __init__(self):
            self.states = {}

        async def set_state(self, key, value, expire=None):
            self.states[key] = value

        async def get_state(self, key):
            return self.states.get(key)

        async def delete_state(self, key):
            self.states.pop(key, None)

    executor = ExecutionEngine(
        Settings(DATABASE_URL=f"sqlite:///{tmp_path / 'timeout.db'}"),
        TimeoutExchange(),
        FakeRedis(),
        db_manager=db,
        account_id="acc",
    )
    executor.reconciler = None
    result = asyncio.run(executor.execute_order({"symbol": "BTC/USDT", "action": "buy", "quantity": 0.1, "price": 100.0}))

    assert result["status"] == "error"
    assert "timeout" in result["reason"].lower()
    assert db.get_open_position_ledger("acc") == []
    assert db.get_open_positions("acc") == []
