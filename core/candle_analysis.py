"""Causal candle anatomy, indicators and explainable context; never authorizes execution.

Confidence measures evidence strength, not a calibrated win probability. Every
score uses at most the last closed candle. Stale, incomplete or inconsistent
frames fail closed. Patterns alone never produce BUY/SELL; confluent indicators
are still subject to the existing backend gates and model authorization.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from ai.feature_pipeline import build_feature_frame

TIMEFRAME_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}


def _result(action: str, status: str, reasons: list[str], **kwargs: Any) -> dict:
    return {
        "schema_version": "b15_candle_analysis_v1", "action": action, "status": status,
        "execution_authorized": False, "production_eligible": False,
        "score": 0.0, "confidence": 0.0, "indicators": {}, "candle": {}, "patterns": [],
        "reasons": reasons, "orders_sent": 0, **kwargs,
    }


def _closed_frame(data: pd.DataFrame, timeframe: str, as_of: datetime) -> tuple[pd.DataFrame, list[str], bool]:
    if not isinstance(data, pd.DataFrame) or data.empty:
        return pd.DataFrame(), ["OHLCV vazio ou inválido"], True
    frame = data.copy()
    if "timestamp" in frame.columns:
        frame.index = pd.to_datetime(frame["timestamp"], utc=True)
    else:
        index = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
        if index.tz is None:
            index = index.tz_localize("UTC")
        frame.index = index
    if frame.index.tz is None:
        frame.index = frame.index.tz_localize("UTC")
    frame.index = frame.index.tz_convert("UTC")
    duplicated = frame.index.duplicated(keep="last")
    if duplicated.any():
        warnings = ["velas_duplicadas"]
    else:
        warnings = []
    frame = frame.sort_index()
    current = pd.Timestamp(as_of)
    current = current.tz_localize("UTC") if current.tzinfo is None else current.tz_convert("UTC")
    frame = frame[frame.index <= current]
    interval = TIMEFRAME_SECONDS[timeframe]
    incomplete = (frame.index + pd.Timedelta(seconds=interval)) > current
    if incomplete.any():
        warnings.append("candle_aberta_removida")
        frame = frame[~incomplete]
    for column in ["open", "high", "low", "close", "volume"]:
        if column not in frame.columns:
            return frame, ["volume_missing" if column == "volume" else "required_column_missing", f"coluna {column} ausente"], True
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    valid = np.isfinite(frame[["open", "high", "low", "close", "volume"]].to_numpy()).all(axis=1)
    valid &= (frame[["open", "high", "low", "close"]] > 0).all(axis=1) & (frame["volume"] >= 0)
    valid &= (frame["low"] <= frame[["open", "close"]].min(axis=1)) & (frame["high"] >= frame[["open", "close"]].max(axis=1))
    valid = valid.reindex(frame.index, fill_value=False)
    if not valid.all() or duplicated.any() or not np.isfinite(frame[["open", "high", "low", "close", "volume"]].to_numpy()).all():
        return frame, warnings, True
    return frame, warnings, False


def analyze_candles(data: pd.DataFrame, timeframe: str = "1h", *, as_of: datetime | None = None, max_age_seconds: float | None = None) -> dict:
    """Return a bounded directional context without fabricating missing data.

    A bullish/bearish candle is not an entry instruction. Disagreement among
    trend/momentum/volume/pattern is reported and forces a neutral context.
    Volume is required: zero-volume or unavailable volume cannot confirm a pattern.
    """
    if timeframe not in TIMEFRAME_SECONDS:
        return _result("hold", "unsupported_timeframe", ["timeframe não suportado"])
    current = pd.Timestamp(as_of or datetime.now(timezone.utc))
    current = current.tz_localize("UTC") if current.tzinfo is None else current.tz_convert("UTC")
    if not isinstance(data, pd.DataFrame) or data.empty:
        return _result("hold", "insufficient_history", ["OHLCV vazio; são necessárias ao menos 35 velas"])
    frame, warnings, invalid = _closed_frame(data, timeframe, current)
    if invalid and "volume_missing" in warnings:
        return _result("hold", "missing_volume", [*warnings, "volume ausente; sem sinal"])
    if invalid:
        return _result("hold", "bad_data_quality", [*warnings, "OHLCV inconsistente ou duplicado; sem sinal"])
    if len(frame) < 35:
        return _result("hold", "insufficient_history", ["são necessárias ao menos 35 velas fechadas", *warnings])
    if len(frame) < 20 or float(frame["volume"].tail(20).sum()) <= 0:
        return _result("hold", "missing_volume", ["volume insuficiente para confirmar sinal", *warnings])
    interval = TIMEFRAME_SECONDS[timeframe]
    cutoff = max_age_seconds if max_age_seconds is not None else interval * 3
    age = (current - (frame.index[-1] + pd.Timedelta(seconds=interval))).total_seconds()
    if age < 0 or age > cutoff:
        return _result("hold", "stale_data", ["última vela fora da janela de frescor", *warnings], data_age_seconds=max(0.0, age))
    frame = frame.tail(250)
    features = build_feature_frame(frame)
    latest = features.iloc[-1]
    if latest.isna().any() or not np.isfinite(latest.to_numpy()).all():
        return _result("hold", "bad_indicators", ["indicadores incompletos; sem sinal", *warnings])
    close = float(frame["close"].iloc[-1])
    ema_fast = float(frame["close"].ewm(span=12, adjust=False).mean().iloc[-1])
    ema_slow = float(frame["close"].ewm(span=26, adjust=False).mean().iloc[-1])
    rsi = float(50.0 + 50.0 * latest["rsi_norm"])
    volatility = float(latest["atr_pct"])
    vol_median = float(frame["volume"].tail(20).median())
    volume_ratio = float(frame["volume"].iloc[-1] / vol_median) if vol_median > 0 else 0.0
    high, low = frame["high"].iloc[-20:].max(), frame["low"].iloc[-20:].min()
    trend = float(np.clip((ema_fast / ema_slow - 1.0) * 40.0, -1, 1))
    momentum = float(np.clip(latest["macd_norm"], -1, 1))
    mean_reversion = float(np.clip((50.0 - rsi) / 20.0, -1, 1))
    components = {"trend": trend, "momentum": momentum, "mean_reversion": mean_reversion}
    bullish = sum(value >= 0.20 for value in components.values())
    bearish = sum(value <= -0.20 for value in components.values())
    contradictory = bullish >= 1 and bearish >= 1
    if contradictory:
        return _result("hold", "contradictory", ["indicadores relevantes contraditórios", *warnings], indicators={"rsi": rsi, "atr_pct": volatility, "components": components})
    score = float(np.clip(0.45 * trend + 0.35 * momentum + 0.20 * mean_reversion, -1, 1))
    open_price = float(frame["open"].iloc[-1])
    candle_high, candle_low = float(frame["high"].iloc[-1]), float(frame["low"].iloc[-1])
    candle_range = max(candle_high - candle_low, 1e-9)
    body_ratio = abs(close - open_price) / candle_range
    upper_wick = candle_high - max(open_price, close)
    lower_wick = min(open_price, close) - candle_low
    anatomy = {"direction": "bullish" if close > open_price else "bearish" if close < open_price else "doji", "body_ratio": body_ratio, "upper_wick_ratio": upper_wick / candle_range, "lower_wick_ratio": lower_wick / candle_range, "range_pct": candle_range / close}
    pattern_names = ["doji"] if body_ratio <= 0.10 else []
    if body_ratio <= 0.35 and lower_wick >= 2 * max(abs(close - open_price), candle_range * 0.02) and upper_wick <= candle_range * 0.20:
        pattern_names.append("hammer_requires_reversal_context")
    if body_ratio <= 0.35 and upper_wick >= 2 * max(abs(close - open_price), candle_range * 0.02) and lower_wick <= candle_range * 0.20:
        pattern_names.append("shooting_star_requires_reversal_context")
    if len(frame) >= 2:
        previous_open, previous_close = float(frame["open"].iloc[-2]), float(frame["close"].iloc[-2])
        if close > open_price and open_price <= previous_close and close > previous_open:
            pattern_names.append("bullish_engulfing")
        if close < open_price and open_price >= previous_close and close < previous_open:
            pattern_names.append("bearish_engulfing")
    prior_high, prior_low = float(frame["high"].iloc[-21:-1].max()), float(frame["low"].iloc[-21:-1].min())
    if close > prior_high and candle_high > close:
        pattern_names.append("breakout_upper_wick_unconfirmed")
    if close < prior_low and candle_low < close:
        pattern_names.append("breakout_lower_wick_unconfirmed")
    patterns = [{"name": name, "directional": False, "requires_confirmation": True} for name in pattern_names]
    evidence = 0.25 + 0.25 * min(1.0, max(0.0, volume_ratio - 1.0)) + 0.25 * min(1.0, len(frame) / 100.0) + 0.25 * min(1.0, volatility / 0.01)
    confidence = float(np.clip(0.5 + 0.5 * abs(score), 0.5, 1.0))
    action = "buy" if score >= 0.15 and not contradictory else "sell" if score <= -0.15 and not contradictory else "hold"
    return _result(action, "good" if action != "hold" else "neutral", [
        "contexto de vela; padrões e indicadores não substituem autorização",
        "confluência compradora" if action == "buy" else "confluência vendedora" if action == "sell" else "sem direção convergente",
        *warnings,
    ], score=score, confidence=confidence, rows_used=len(frame), indicators={"rsi": rsi, "atr_pct": volatility, "ema_fast": ema_fast, "ema_slow": ema_slow, "macd_normalized": float(latest["macd_norm"]), "volume_ratio": volume_ratio, "components": components, "support_20": float(low), "resistance_20": float(high)}, candle=anatomy, patterns=patterns, observed_at=frame.index[-1].isoformat(), data_age_seconds=age)
