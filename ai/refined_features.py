"""B17.2 causal refinements: analysis/context, not an automatic trading rule.

The canonical ten-feature v2 model contract is intentionally unchanged. The
17-column model-ready v3 frame requires a newly trained/scaler-compatible
artifact; it is never substituted into existing v2 weights. Context values
describe current evidence and are not probabilities or execution approvals.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from ai.feature_pipeline import FEATURE_SCHEMA_VERSION, MODEL_FEATURE_COLUMNS, build_feature_frame

CONTEXT_FEATURE_COLUMNS = [
    "body_ratio",
    "upper_wick_ratio",
    "lower_wick_ratio",
    "volume_median_ratio20",
    "true_range_ratio20",
    "support_distance20",
    "trend_persistence5",
]
REFINED_MODEL_FEATURE_COLUMNS = [*MODEL_FEATURE_COLUMNS, *CONTEXT_FEATURE_COLUMNS]
REFINED_FEATURE_SCHEMA_VERSION = "ohlcv_refined_v3"


@dataclass(frozen=True)
class RefinedFeatureSet:
    frame: pd.DataFrame
    schema_version: str = REFINED_FEATURE_SCHEMA_VERSION
    base_schema_version: str = FEATURE_SCHEMA_VERSION
    feature_hash: str = ""
    last_candle_closed_at: str = ""
    model_ready: bool = False

    def at(self, timestamp: Any) -> "RefinedFeatureSet":
        """Select a prior closed candle causally; never use a future timestamp."""
        if self.frame.empty or timestamp not in self.frame.index:
            return RefinedFeatureSet(frame=pd.DataFrame(), model_ready=False)
        frame = self.frame.loc[:timestamp]
        row = frame.iloc[-1]
        ready = bool(row.notna().all() and np.isfinite(row.to_numpy(dtype=float)).all())
        return RefinedFeatureSet(frame=frame, model_ready=ready, last_candle_closed_at=pd.Timestamp(timestamp).isoformat())

    def latest(self) -> dict[str, float] | None:
        if not self.model_ready or self.frame.empty:
            return None
        row = self.frame.iloc[-1]
        if not np.isfinite(row.to_numpy(dtype=float)).all():
            return None
        return {column: float(row[column]) for column in REFINED_MODEL_FEATURE_COLUMNS}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "base_schema_version": self.base_schema_version,
            "feature_hash": self.feature_hash,
            "last_candle_closed_at": self.last_candle_closed_at,
            "model_ready": self.model_ready,
            "model_input_columns": len(MODEL_FEATURE_COLUMNS),
            "model_input_schema": FEATURE_SCHEMA_VERSION,
            "refined_model_input_columns": len(REFINED_MODEL_FEATURE_COLUMNS),
            "refinement_activation": "requires_compatible_new_artifact_oos_validation",
            "latest": self.latest(),
        }


def build_refined_features(ohlcv: pd.DataFrame) -> RefinedFeatureSet:
    """Build prefix-causal context, requiring valid OHLCV and a UTC index.

    Median20 volume/range are robust complements to canonical mean/std and
    regime range mean; no formula in the canonical v2 columns is replaced.
    Constant positive baselines yield ratio=1 (no anomaly), not a fabricated
    directional signal. Warmup remains explicit and returns an invalid frame.
    """
    if not isinstance(ohlcv, pd.DataFrame) or ohlcv.empty:
        raise ValueError("OHLCV vazio ou inválido para refinamento")
    if not isinstance(ohlcv.index, pd.DatetimeIndex) or ohlcv.index.tz is None:
        raise ValueError("refinamento exige índice temporal UTC explícito")
    index = ohlcv.index.tz_convert("UTC")
    if index.has_duplicates or not index.is_monotonic_increasing:
        raise ValueError("refinamento exige timestamps únicos e crescentes")
    base = build_feature_frame(ohlcv)
    raw = pd.DataFrame({column: pd.to_numeric(ohlcv[column], errors="coerce") for column in
                        ("open", "high", "low", "close", "volume")}, index=index).replace([np.inf, -np.inf], np.nan)
    if raw.isna().any().any() or (raw[["open", "high", "low", "close"]] <= 0).any().any() or (raw["volume"] < 0).any():
        raise ValueError("refinamento exige OHLCV finito, preços positivos e volume não negativo")
    if (raw["high"] < raw[["open", "close"]].max(axis=1)).any() or (raw["low"] > raw[["open", "close"]].min(axis=1)).any():
        raise ValueError("refinamento exige high/low compatíveis com open/close")
    candle_range = (raw["high"] - raw["low"]).where(lambda value: value > 0)
    previous_close = raw["close"].shift(1)
    true_range = pd.concat([
        raw["high"] - raw["low"], (raw["high"] - previous_close).abs(), (raw["low"] - previous_close).abs(),
    ], axis=1).max(axis=1)
    volume_baseline = raw["volume"].rolling(20, min_periods=20).median()
    range_baseline = true_range.rolling(20, min_periods=20).median()
    context = pd.DataFrame({
        "body_ratio": (raw["close"] - raw["open"]).abs() / candle_range,
        "upper_wick_ratio": (raw["high"] - raw[["open", "close"]].max(axis=1)) / candle_range,
        "lower_wick_ratio": (raw[["open", "close"]].min(axis=1) - raw["low"]) / candle_range,
        "volume_median_ratio20": raw["volume"] / volume_baseline.where(volume_baseline > 0),
        "true_range_ratio20": true_range / range_baseline.where(range_baseline > 0),
        "support_distance20": raw["close"] / raw["low"].rolling(20, min_periods=20).min() - 1.0,
        "trend_persistence5": np.sign(raw["close"].pct_change()).rolling(5, min_periods=5).mean(),
    }, index=index)
    # Constant volume/TR are legitimate flat baselines, not missing data.
    context["volume_median_ratio20"] = context["volume_median_ratio20"].where(volume_baseline != 0, 1.0)
    context["true_range_ratio20"] = context["true_range_ratio20"].where(range_baseline != 0, 1.0)
    frame = pd.concat([base, context], axis=1)[REFINED_MODEL_FEATURE_COLUMNS]
    frame = frame.replace([np.inf, -np.inf], np.nan)
    ready = bool(not frame.empty and frame.iloc[-1].notna().all() and np.isfinite(frame.iloc[-1].to_numpy(dtype=float)).all())
    payload = frame.round(12).to_csv(index=True, date_format="%Y-%m-%dT%H:%M:%S.%fZ").encode("utf-8")
    return RefinedFeatureSet(frame=frame, feature_hash=hashlib.sha256(payload).hexdigest(),
                             last_candle_closed_at=index[-1].isoformat(), model_ready=ready)


def require_refined_model_features(features: RefinedFeatureSet) -> pd.DataFrame:
    """Explicit v3 training adapter; never called for v2 model inference.

    A trainer must fit/version a 17-input scaler and pass OOS qualification.
    Reusing a ten-input scaler or treating context evidence as authorization is
    prohibited. Training/qualification of a production artifact remains VPS.
    """
    if not features.model_ready:
        raise ValueError("features refinadas ausentes ou em warmup; modelo v3 indisponível")
    return features.frame.dropna().copy()


def deterministic_json_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
