"""Estudo de calibração/features no BTCUSDT real (B6/B1).

Compara o candidato de produção com baselines honestos (uniforme e prior de treino),
mede Brier/ECE/F1/Sharpe em validação e teste e testa calibração isotônica ajustada
apenas na validação. Não promove artefato: apenas mede.

Uso: python scripts/research/btc_calibration_study.py [--symbol BTCUSDT] [--out docs/reports/...json]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.isotonic import IsotonicRegression
import xgboost as xgb

from ai.feature_pipeline import build_feature_frame, build_supervised_dataset
from ai.train_ensemble import load_ohlcv
from learning.model_validation import probability_metrics

HORIZON = 3
BUY_T = 0.001
SELL_T = -0.001
COST_BPS = 15.0


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False, min_periods=span).mean()


def build_extended_features(ohlcv: pd.DataFrame) -> pd.DataFrame:
    """Features causais adicionais: multi-horizonte, regime, sessão e microestrutura."""
    base = build_feature_frame(ohlcv)
    close = pd.to_numeric(ohlcv["close"], errors="coerce")
    high = pd.to_numeric(ohlcv["high"], errors="coerce")
    low = pd.to_numeric(ohlcv["low"], errors="coerce")
    volume = pd.to_numeric(ohlcv["volume"], errors="coerce")
    returns = close.pct_change()
    atr_pct = base["atr_pct"]
    ema200 = _ema(close, 200)
    vol24 = returns.rolling(24, min_periods=24).std(ddof=0)
    vol_long = returns.rolling(168, min_periods=168).std(ddof=0)
    roll_high = high.rolling(24, min_periods=24).max()
    roll_low = low.rolling(24, min_periods=24).min()
    stoch = (close - roll_low) / (roll_high - roll_low).replace(0, np.nan)
    vwap = (close * volume).rolling(24, min_periods=24).sum() / volume.rolling(24, min_periods=24).sum()
    index = ohlcv.index
    hours = pd.Series(np.arange(len(index)), index=index).index.hour if isinstance(index, pd.DatetimeIndex) else pd.Series(0, index=index)
    extended = pd.DataFrame(
        {
            "return_6": close.pct_change(6),
            "return_12": close.pct_change(12),
            "return_24": close.pct_change(24),
            "vol_24": vol24,
            "vol_regime": vol24 / vol_long.replace(0, np.nan),
            "dist_ema200": close / ema200 - 1.0,
            "stoch_k": stoch,
            "vwap_gap": close / vwap - 1.0,
            "signed_volume": np.sign(returns) * base["volume_zscore"],
            "range_vs_atr": base["range_pct"] / atr_pct.replace(0, np.nan),
            "body_vs_range": base["body_pct"] / base["range_pct"].replace(0, np.nan),
            "hour_sin": np.sin(2 * math.pi * hours / 24.0),
            "hour_cos": np.cos(2 * math.pi * hours / 24.0),
        },
        index=index,
    )
    return pd.concat([base, extended], axis=1).replace([np.inf, -np.inf], np.nan)


def _sharpe(probs: np.ndarray, forward_returns: np.ndarray, cost_bps: float = COST_BPS) -> float:
    positions = np.where(probs.argmax(axis=1) == 2, 1.0, np.where(probs.argmax(axis=1) == 0, -1.0, 0.0))
    cost = cost_bps / 10_000.0
    net = np.empty(len(positions))
    previous = 0.0
    for i, (position, result) in enumerate(zip(positions, forward_returns)):
        turnover = abs(position - previous)
        net[i] = position * result - turnover * cost
        previous = position
    if len(net) and previous:
        net[-1] -= abs(previous) * cost
    std = net.std(ddof=1)
    if not np.isfinite(std) or std == 0:
        return 0.0
    return float(net.mean() / std * math.sqrt(24 * 365))


def _bss(brier: float, baseline: float) -> float:
    return float(1.0 - brier / baseline) if baseline > 0 else 0.0


def _prior_brier(labels: pd.Series) -> float:
    priors = labels.value_counts(normalize=True).reindex([0, 1, 2]).fillna(0.0).to_numpy()
    return float(1.0 - np.sum(priors ** 2))


def _isotonic(probs: np.ndarray, y: np.ndarray) -> IsotonicRegression:
    calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    calibrator.fit(probs[:, 2], (y == 2).astype(float))
    return calibrator


def _apply_isotonic(probs: np.ndarray, calibrator: IsotonicRegression) -> np.ndarray:
    adjusted = probs.copy()
    adjusted[:, 2] = calibrator.predict(probs[:, 2])
    remainder = 1.0 - adjusted[:, 2]
    other = probs[:, :2].sum(axis=1)
    scale = np.divide(remainder, other, out=np.zeros_like(remainder), where=other > 0)
    adjusted[:, 0] = probs[:, 0] * scale
    adjusted[:, 1] = probs[:, 1] * scale
    adjusted = np.clip(adjusted, 1e-9, 1.0)
    return adjusted / adjusted.sum(axis=1, keepdims=True)


def _metrics(probs: np.ndarray, y: np.ndarray, forward: np.ndarray, prior: float) -> dict:
    report = probability_metrics(y, probs)
    brier = report["brier_score"]
    return {
        "brier": round(brier, 6),
        "bss_uniform": round(_bss(brier, 2.0 / 3.0), 6),
        "bss_prior": round(_bss(brier, prior), 6),
        "ece": round(report["ece"], 6),
        "f1_macro": round(report["f1_macro"], 6),
        "accuracy": round(report["accuracy"], 6),
        "sharpe": round(_sharpe(probs, forward), 4),
        "rows": report["rows"],
    }


def _model_pair(kind: str, seed: int):
    if kind == "prod":
        rf = RandomForestClassifier(n_estimators=200, random_state=seed, class_weight="balanced_subsample", n_jobs=1)
        xgbm = xgb.XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.9,
                                 colsample_bytree=0.9, random_state=seed, eval_metric="mlogloss", n_jobs=1)
        return rf, xgbm
    if kind == "shallow":
        rf = RandomForestClassifier(n_estimators=300, min_samples_leaf=40, max_features="sqrt",
                                    random_state=seed, class_weight="balanced_subsample", n_jobs=1)
        xgbm = xgb.XGBClassifier(n_estimators=400, max_depth=3, learning_rate=0.03, subsample=0.8,
                                 colsample_bytree=0.8, reg_lambda=2.0, min_child_weight=20,
                                 random_state=seed, eval_metric="mlogloss", n_jobs=1)
        return rf, xgbm
    if kind == "xgb_only":
        return None, xgb.XGBClassifier(n_estimators=500, max_depth=3, learning_rate=0.02, subsample=0.8,
                                       colsample_bytree=0.7, reg_lambda=3.0, min_child_weight=30,
                                       random_state=seed, eval_metric="mlogloss", n_jobs=1)
    raise ValueError(kind)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz")
    parser.add_argument("--out", default="docs/reports/btc_calibration_study.json")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    ohlcv = load_ohlcv(args.source)
    base_features, labels = build_supervised_dataset(ohlcv, HORIZON, BUY_T, SELL_T)
    extended = build_extended_features(ohlcv)
    common_index = extended.dropna().index.intersection(labels.index)
    labels = labels.loc[common_index]
    base_features = base_features.loc[common_index]
    extended = extended.loc[common_index]
    forward = (pd.to_numeric(ohlcv["close"], errors="coerce").shift(-HORIZON) /
               pd.to_numeric(ohlcv["close"], errors="coerce") - 1.0).reindex(common_index).fillna(0.0).to_numpy()

    n = len(labels)
    train_cut = int(n * 0.60)
    valid_cut = int(n * 0.80)
    train_end = train_cut - HORIZON
    valid_end = valid_cut - HORIZON
    train_idx = np.arange(0, train_end)
    valid_idx = np.arange(train_cut, valid_end)
    test_idx = np.arange(valid_cut, n)
    y_train = labels.iloc[train_idx].to_numpy(dtype=int)
    y_valid = labels.iloc[valid_idx].to_numpy(dtype=int)
    y_test = labels.iloc[test_idx].to_numpy(dtype=int)
    prior = _prior_brier(labels.iloc[train_idx])

    baseline_prior = np.tile(labels.iloc[train_idx].value_counts(normalize=True).reindex([0, 1, 2]).fillna(0).to_numpy(), (len(y_test), 1))
    results = {
        "source": args.source,
        "rows": int(n),
        "splits": {"train": int(len(train_idx)), "validation": int(len(valid_idx)), "test": int(len(test_idx))},
        "label_distribution": {str(k): round(float(v), 4) for k, v in labels.value_counts(normalize=True).items()},
        "baselines": {
            "uniform_test": _metrics(np.tile([1 / 3, 1 / 3, 1 / 3], (len(y_test), 1)), y_test, forward[test_idx], prior),
            "prior_test": _metrics(baseline_prior, y_test, forward[test_idx], prior),
            "prior_brier_value": round(prior, 6),
            "gate_brier_absolute": 0.2,
            "bss_needed_to_pass_gate": round(1.0 - 0.2 / prior, 4),
        },
        "experiments": {},
    }

    experiments = [
        ("E0_base_prod", base_features, "prod", False),
        ("E1_extended_prod", extended, "prod", False),
        ("E2_extended_shallow", extended, "shallow", False),
        ("E3_extended_xgb_only", extended, "xgb_only", False),
        ("E4_base_isotonic", base_features, "prod", True),
        ("E5_extended_isotonic", extended, "prod", True),
        ("E6_extended_shallow_isotonic", extended, "shallow", True),
    ]
    for name, frame, kind, calibrated in experiments:
        X_train = frame.iloc[train_idx].to_numpy(dtype=float)
        X_valid = frame.iloc[valid_idx].to_numpy(dtype=float)
        X_test = frame.iloc[test_idx].to_numpy(dtype=float)
        rf, xgbm = _model_pair(kind, args.seed)
        if rf is not None:
            rf.fit(X_train, y_train)
        xgbm.fit(X_train, y_train)

        def _probs(matrix: np.ndarray) -> np.ndarray:
            parts = []
            if rf is not None:
                parts.append(rf.predict_proba(matrix))
            parts.append(xgbm.predict_proba(matrix))
            return np.mean(parts, axis=0)

        valid_probs = _probs(X_valid)
        test_probs = _probs(X_test)
        entry = {
            "features": int(frame.shape[1]),
            "model": kind,
            "validation": _metrics(valid_probs, y_valid, forward[valid_idx], prior),
            "test": _metrics(test_probs, y_test, forward[test_idx], prior),
        }
        if calibrated:
            calibrator = _isotonic(valid_probs, y_valid)
            test_probs = _apply_isotonic(test_probs, calibrator)
            entry["test_calibrated"] = _metrics(test_probs, y_test, forward[test_idx], prior)
        results["experiments"][name] = entry
        print(name, json.dumps(entry, ensure_ascii=False))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nbaselines:", json.dumps(results["baselines"], ensure_ascii=False))
    print("escrito em", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
