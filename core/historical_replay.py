"""B14: janela real cronológica; nunca gera OHLCV ou executa ordens."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import math
import numpy as np
import pandas as pd
from core.feature_pipeline import FeaturePipeline
from ai.feature_pipeline import MODEL_FEATURE_COLUMNS


class ReplayDataError(ValueError):
    pass


def _sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_ohlcv_csv(path, *, expected_sha256=None):
    path = Path(path)
    if not path.is_file():
        raise ReplayDataError("dataset_missing")
    actual_sha = _sha(path)
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise ReplayDataError("dataset_hash_mismatch")
    frame = pd.read_csv(path)
    required = {"timestamp", "open", "high", "low", "close", "volume"}
    if not required.issubset(frame.columns):
        raise ReplayDataError("missing_ohlcv_columns")
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="raise", utc=True)
    numeric = pd.to_numeric(frame[["open", "high", "low", "close", "volume"]].stack(), errors="coerce").unstack()
    if not np.isfinite(numeric.to_numpy()).all() or (numeric[["open", "high", "low", "close"]] <= 0).any().any() or (numeric["volume"] < 0).any():
        raise ReplayDataError("invalid_ohlcv_values")
    if (numeric["high"] < numeric[["open", "close", "low"]].max(axis=1)).any() or (numeric["low"] > numeric[["open", "close", "high"]].min(axis=1)).any():
        raise ReplayDataError("invalid_ohlc_range")
    if frame["timestamp"].duplicated().any():
        raise ReplayDataError("duplicate_timestamp")
    if not frame["timestamp"].is_monotonic_increasing:
        raise ReplayDataError("timestamp_not_chronological")
    frame = frame.set_index("timestamp").sort_index()[["open", "high", "low", "close", "volume"]]
    return frame, actual_sha


def replay_events(frame, *, symbol, dataset_id, limit=120, expected_interval_seconds=3600, as_of=None, timeframe="1h"):
    """Cada prefixo termina na barra fechada no cursor; sem labels ou lookahead."""
    if limit < 60 or limit > 2000:
        raise ReplayDataError("replay_window_must_be_60_to_2000_rows")
    window = frame.iloc[-int(limit):].copy()
    if window.empty or not window.index.is_monotonic_increasing:
        raise ReplayDataError("invalid_replay_window")
    interval = pd.Timedelta(seconds=int(expected_interval_seconds))
    last_closed_open = (window.index + interval)
    if as_of is None:
        as_of = datetime.now(timezone.utc)
    cursor = pd.Timestamp(as_of)
    cursor = cursor.tz_localize("UTC") if cursor.tzinfo is None else cursor.tz_convert("UTC")
    visible = window[(window.index + interval) <= cursor]
    gaps = [str(window.index[i]) for i in range(1, len(window)) if window.index[i] - window.index[i - 1] != interval]
    pipeline = FeaturePipeline()
    events = []
    for stamp, row in visible.iterrows():
        prefix = frame.loc[:stamp]
        feature_frame = pipeline.build_features(prefix)
        features = feature_frame.iloc[-1]
        valid = bool(features.notna().all() and np.isfinite(features.to_numpy(dtype=float)).all())
        recent = prefix.iloc[-30:]
        returns = recent["close"].pct_change().dropna()
        volatility = float(returns.std(ddof=0)) if len(returns) > 1 else None
        atr_pct = float(features["atr_pct"]) if valid else None
        trend_gap = float(features["ema_slow_gap"]) if valid else None
        regime = "insufficient_data"
        if valid and volatility is not None:
            regime = "high_volatility" if atr_pct > 0.02 else "bullish" if trend_gap > 0.001 else "bearish" if trend_gap < -0.001 else "range"
        events.append({
            "event_type": "market_observation", "execution_mode": "real_market_replay_only",
            "dataset_id": dataset_id, "symbol": symbol, "timeframe": timeframe,
            "observed_at": stamp.isoformat(), "candle_closed_at": (stamp + interval).isoformat(),
            "open": float(row["open"]), "high": float(row["high"]), "low": float(row["low"]),
            "close": float(row["close"]), "volume": float(row["volume"]),
            "features": {k: float(features[k]) for k in MODEL_FEATURE_COLUMNS} if valid else None,
            "features_valid": valid, "feature_schema_version": "ohlcv_features_v2",
            "feature_timestamp": stamp.isoformat(), "volatility_30_return_std": volatility,
            "volatility_definition": "population_std_of_30_causal_returns",
            "atr_pct_14": atr_pct, "regime": regime,
            "spread": None, "spread_status": "unavailable_not_invented",
            "market_data_source": dataset_id, "future_data_used": False,
        })
    quality = {"rows_window": len(window), "rows_closed_visible": len(events), "feature_valid_rows": sum(e["features_valid"] for e in events), "duplicates": 0, "chronological": True, "utc_consistent": True, "gap_count": len(gaps), "gap_open_timestamps": gaps[:10], "future_data_used": False, "as_of": cursor.isoformat(), "last_closed_candle": events[-1]["observed_at"] if events else None}
    return {"schema_version": "b14_market_replay_v1", "timestamp_utc": datetime.now(timezone.utc).isoformat(), "code_version": "working_tree", "dataset_id": dataset_id, "symbol": symbol, "model_id": None, "execution_mode": "real_market_replay_only", "scenario": "chronological_prefix_features", "expected": "UTC/order/no_duplicates/causal_features", "actual": quality, "result": "PASSED" if events and quality["feature_valid_rows"] > 0 and not gaps else "PARTIAL", "errors": gaps[:10], "limitations": ["No future labels, inference decisions, orders or P&L in market replay.", "OHLCV API snapshot lacks spread/book; nulls are explicit.", "Simple causal regime definition is descriptive, not a trained model."], "events": events}


def replay_file(path, *, symbol, provider="binance", expected_sha256=None, limit=120, as_of=None):
    frame, actual_sha = load_ohlcv_csv(path, expected_sha256=expected_sha256)
    identifier = f"{provider}:{symbol}:{frame.index[0].isoformat()}:{frame.index[-1].isoformat()}:sha256:{actual_sha}"
    return replay_events(frame, symbol=symbol, dataset_id=identifier, limit=limit, as_of=as_of)
