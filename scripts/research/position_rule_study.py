"""Estudo de regra de posição: por que o Sharpe OOS é negativo e como o turnover o destrói.

Treina o candidato E5 (features estendidas + isotônica na validação) e avalia, no bloco
de teste, várias regras de posição (argmax puro, filtro de confiança, margem entre classes,
banda morta) medindo Sharpe líquido, turnover e exposição. Não promove artefato.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.isotonic import IsotonicRegression
import xgboost as xgb

from ai.feature_pipeline import build_supervised_dataset
from ai.train_ensemble import load_ohlcv
from scripts.research.btc_calibration_study import build_extended_features, HORIZON, BUY_T, SELL_T

PERIODS_PER_YEAR = 24 * 365


def _net_curve(positions: np.ndarray, forward: np.ndarray, cost_bps: float) -> tuple[float, float, int]:
    cost = cost_bps / 10_000.0
    net = np.empty(len(positions))
    previous = 0.0
    trades = 0
    for i, (position, result) in enumerate(zip(positions, forward)):
        turnover = abs(position - previous)
        if turnover > 0:
            trades += 1
        net[i] = position * result - turnover * cost
        previous = position
    if len(net) and previous:
        net[-1] -= abs(previous) * cost
    std = net.std(ddof=1)
    sharpe = float(net.mean() / std * math.sqrt(PERIODS_PER_YEAR)) if std > 0 else 0.0
    return sharpe, float(net.sum()), trades


def _positions(probs: np.ndarray, rule: str, threshold: float, margin: float) -> np.ndarray:
    buy, sell = probs[:, 2], probs[:, 0]
    if rule == "argmax":
        return np.where(buy > sell, 1.0, -1.0)
    if rule == "confidence":
        best = probs.max(axis=1)
        position = np.where(buy > sell, 1.0, -1.0)
        return np.where(best >= threshold, position, 0.0)
    if rule == "margin":
        position = np.where(buy > sell, 1.0, -1.0)
        return np.where(np.abs(buy - sell) >= margin, position, 0.0)
    if rule == "long_only":
        return np.where((buy >= threshold) & (buy > sell), 1.0, 0.0)
    raise ValueError(rule)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz")
    parser.add_argument("--out", default="docs/reports/btc_position_rule_study.json")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    ohlcv = load_ohlcv(args.source)
    _, labels = build_supervised_dataset(ohlcv, HORIZON, BUY_T, SELL_T)
    frame = build_extended_features(ohlcv)
    index = frame.dropna().index.intersection(labels.index)
    frame, labels = frame.loc[index], labels.loc[index]
    close = pd.to_numeric(ohlcv["close"], errors="coerce")
    forward = (close.shift(-HORIZON) / close - 1.0).reindex(index).fillna(0.0).to_numpy()

    n = len(labels)
    train_cut, valid_cut = int(n * 0.60), int(n * 0.80)
    train_idx = np.arange(0, train_cut - HORIZON)
    valid_idx = np.arange(train_cut, valid_cut - HORIZON)
    test_idx = np.arange(valid_cut, n)
    y_train = labels.iloc[train_idx].to_numpy(dtype=int)
    y_valid = labels.iloc[valid_idx].to_numpy(dtype=int)

    X = frame.to_numpy(dtype=float)
    rf = RandomForestClassifier(n_estimators=200, random_state=args.seed, class_weight="balanced_subsample", n_jobs=1)
    xgbm = xgb.XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.9,
                             colsample_bytree=0.9, random_state=args.seed, eval_metric="mlogloss", n_jobs=1)
    rf.fit(X[train_idx], y_train)
    xgbm.fit(X[train_idx], y_train)
    blend = lambda m: (rf.predict_proba(m) + xgbm.predict_proba(m)) / 2.0
    valid_probs = blend(X[valid_idx])
    test_probs = blend(X[test_idx])

    calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    calibrator.fit(valid_probs[:, 2], (y_valid == 2).astype(float))
    adjusted = test_probs.copy()
    adjusted[:, 2] = calibrator.predict(test_probs[:, 2])
    remainder = 1.0 - adjusted[:, 2]
    other = test_probs[:, :2].sum(axis=1)
    scale = np.divide(remainder, other, out=np.zeros_like(remainder), where=other > 0)
    adjusted[:, 0] = test_probs[:, 0] * scale
    adjusted[:, 1] = test_probs[:, 1] * scale
    adjusted = np.clip(adjusted, 1e-9, 1.0)
    test_probs = adjusted / adjusted.sum(axis=1, keepdims=True)

    forward_test = forward[test_idx]
    hourly_vol = float(np.std(forward_test, ddof=1))
    results = {
        "rows_test": int(len(test_idx)),
        "forward_return_std_per_bar": round(hourly_vol, 6),
        "mean_abs_forward_return": round(float(np.mean(np.abs(forward_test))), 6),
        "cost_bps_per_turnover": 15.0,
        "cost_as_multiple_of_mean_abs_return": round(15.0 / 10_000.0 / float(np.mean(np.abs(forward_test))), 3),
        "rules": {},
    }
    grid = {
        "argmax": [("none", 0.0)],
        "confidence": [("0.40", 0.40), ("0.45", 0.45), ("0.50", 0.50), ("0.55", 0.55), ("0.60", 0.60)],
        "margin": [("0.05", 0.05), ("0.10", 0.10), ("0.15", 0.15), ("0.20", 0.20)],
        "long_only": [("0.45", 0.45), ("0.50", 0.50), ("0.55", 0.55)],
    }
    for rule, params in grid.items():
        for label, value in params:
            positions = _positions(test_probs, rule, value if rule != "margin" else 0.0, value if rule == "margin" else 0.0)
            sharpe, total, trades = _net_curve(positions, forward_test, 15.0)
            key = f"{rule}:{label}"
            results["rules"][key] = {
                "sharpe_annualized": round(sharpe, 3),
                "net_return_sum": round(total, 4),
                "trades": int(trades),
                "turnover_per_bar": round(trades / len(positions), 3),
                "exposure": round(float(np.mean(positions != 0)), 3),
            }
            print(key, results["rules"][key])

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("escrito em", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
