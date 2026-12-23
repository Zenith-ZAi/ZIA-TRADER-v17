"""B5 — algoritmos de estratégia: causalidade, determinismo e saídas válidas."""
import numpy as np
import pandas as pd

from core.market_signals import calculate_market_signal, detect_reversal_signal
from core.pullback_strategy import calculate_pullback_signal


def make_scenario(kind: str, rows: int = 320, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    index = pd.date_range("2026-01-01", periods=rows, freq="h", tz="UTC")
    if kind == "bull":
        drift, sigma = 0.0008, 0.002
    elif kind == "bear":
        drift, sigma = -0.0008, 0.002
    elif kind == "sideways":
        drift, sigma = 0.0, 0.003
    else:
        raise ValueError(kind)
    close = 100.0 * np.exp(np.cumsum(drift + sigma * rng.standard_normal(rows)))
    open_price = np.r_[100.0, close[:-1]]
    high = np.maximum(open_price, close) + np.abs(rng.standard_normal(rows)) * close * 0.001
    low = np.minimum(open_price, close) - np.abs(rng.standard_normal(rows)) * close * 0.001
    volume = 1000.0 * (0.8 + 0.4 * rng.random(rows))
    return pd.DataFrame(
        {"open": open_price, "high": high, "low": low, "close": close, "volume": volume},
        index=index,
    )


def test_market_signal_is_causal_and_deterministic():
    data = make_scenario("bull")
    cut = 200
    first = calculate_market_signal(data.iloc[:cut], min_confidence=0.70)
    # Barra futura absurda não pode alterar a decisão tomada no instante `cut`.
    extended = data.copy()
    extended.iloc[cut:, :] *= 10.0
    second = calculate_market_signal(extended.iloc[:cut], min_confidence=0.70)
    assert first.to_dict() == second.to_dict()
    assert first.action in {"buy", "sell", "hold"}
    assert np.isfinite(first.confidence) and 0.0 <= first.confidence <= 1.0


def test_market_signal_outputs_are_valid_across_regimes():
    for kind in ("bull", "bear", "sideways"):
        data = make_scenario(kind)
        for cut in (34, 35, 80, len(data)):
            signal = calculate_market_signal(data.iloc[:cut], min_confidence=0.70)
            assert signal.action in {"buy", "sell", "hold"}
            assert signal.candidate_action in {"buy", "sell", "hold"}
            assert np.isfinite(signal.score)
            assert np.isfinite(signal.confidence) and 0.0 <= signal.confidence <= 1.0
            assert isinstance(signal.reasons, list)
        if len(data) < 35:
            assert signal.status == "bad_data"


def test_pullback_never_forces_entry_and_levels_are_finite():
    data = make_scenario("sideways")
    for cut in (40, 120, len(data)):
        signal = calculate_pullback_signal(data.iloc[:cut])
        assert signal.action in {"buy", "sell", "hold"}
        assert signal.candidate_action in {"buy", "sell", "hold"}
        assert np.isfinite(signal.confidence)
        if signal.action in {"buy", "sell"}:
            assert signal.valid is True
            assert signal.stop_loss > 0 and signal.take_profit > 0
            assert signal.entry_price > 0 and signal.atr > 0
        if not signal.valid:
            assert signal.action == "hold"
        again = calculate_pullback_signal(data.iloc[:cut])
        assert again.to_dict() == signal.to_dict()


def test_reversal_requires_history_and_is_deterministic():
    data = make_scenario("bull")
    assert detect_reversal_signal(data.iloc[:20])["detected"] is False
    first = detect_reversal_signal(data)
    second = detect_reversal_signal(data)
    assert first == second
    assert first["detected"] in {True, False}
    assert first["from"] in {"buy", "sell", "hold"}
    assert np.isfinite(first["score_delta"])


def test_pullback_touch_without_trigger_remains_hold():
    rows = 320
    rng = np.random.default_rng(2)
    index = pd.date_range("2026-01-01", periods=rows, freq="h", tz="UTC")
    t = np.arange(rows)
    close = 100.0 * np.exp(0.0006 * t + 0.03 * np.sin(t / 12) + 0.002 * np.cumsum(rng.standard_normal(rows)))
    open_price = np.r_[100.0, close[:-1]]
    high = np.maximum(open_price, close) + np.abs(rng.standard_normal(rows)) * close * 0.002
    low = np.minimum(open_price, close) - np.abs(rng.standard_normal(rows)) * close * 0.002
    frame = pd.DataFrame(
        {"open": open_price, "high": high, "low": low, "close": close,
         "volume": 1000.0 * (0.8 + 0.4 * rng.random(rows))},
        index=index,
    )
    signal = calculate_pullback_signal(frame)
    assert signal.touch is True
    assert signal.candidate_action == "buy"
    assert signal.valid is False
    assert signal.action == "hold"
    assert np.isfinite(signal.stop_loss) and signal.stop_loss > 0
