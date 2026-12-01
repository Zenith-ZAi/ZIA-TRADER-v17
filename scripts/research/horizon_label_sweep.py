"""Varredura de horizonte e limiar de rótulo no BTCUSDT real.

Motivação: o custo de 15 bps por turnover é comparável ao movimento médio por barra,
então rótulos de ±0,1% em 3 h rotulam ruído. Aqui medimos Brier, BSS (uniforme e prior),
F1 e Sharpe líquido para horizontes/limiares alternativos, mantendo o mesmo modelo.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
import xgboost as xgb

from ai.feature_pipeline import build_supervised_dataset
from ai.train_ensemble import load_ohlcv
from learning.model_validation import probability_metrics
from scripts.research.btc_calibration_study import build_extended_features
from scripts.research.position_rule_study import _net_curve, _positions

COST_BPS = 15.0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz")
    parser.add_argument("--out", default="docs/reports/btc_horizon_label_sweep.json")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    ohlcv = load_ohlcv(args.source)
    features_all = build_extended_features(ohlcv).dropna()
    close = pd.to_numeric(ohlcv["close"], errors="coerce")
    results = {"source": args.source, "configs": {}}

    for horizon in (3, 12, 24):
        for threshold in (0.001, 0.003):
            _, labels = build_supervised_dataset(ohlcv, horizon, threshold, -threshold)
            index = features_all.index.intersection(labels.index)
            frame, y = features_all.loc[index], labels.loc[index]
            forward = (close.shift(-horizon) / close - 1.0).reindex(index).fillna(0.0).to_numpy()
            n = len(y)
            train_cut, valid_cut = int(n * 0.60), int(n * 0.80)
            train_idx = np.arange(0, train_cut - horizon)
            valid_idx = np.arange(train_cut, valid_cut - horizon)
            test_idx = np.arange(valid_cut, n)
            X = frame.to_numpy(dtype=float)
            y_train = y.iloc[train_idx].to_numpy(dtype=int)
            y_test = y.iloc[test_idx].to_numpy(dtype=int)
            priors = y.iloc[train_idx].value_counts(normalize=True).reindex([0, 1, 2]).fillna(0.0).to_numpy()
            prior_brier = float(1.0 - np.sum(priors ** 2))
            rf = RandomForestClassifier(n_estimators=200, random_state=args.seed, class_weight="balanced_subsample", n_jobs=1)
            xgbm = xgb.XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.9,
                                     colsample_bytree=0.9, random_state=args.seed, eval_metric="mlogloss", n_jobs=1)
            rf.fit(X[train_idx], y_train)
            xgbm.fit(X[train_idx], y_train)
            probs = (rf.predict_proba(X[test_idx]) + xgbm.predict_proba(X[test_idx])) / 2.0
            report = probability_metrics(y_test, probs)
            forward_test = forward[test_idx]
            entry = {
                "rows_test": int(len(test_idx)),
                "label_distribution": {str(k): round(float(v), 4) for k, v in y.value_counts(normalize=True).items()},
                "prior_brier": round(prior_brier, 6),
                "brier": round(report["brier_score"], 6),
                "bss_prior": round(1.0 - report["brier_score"] / prior_brier, 6),
                "ece": round(report["ece"], 6),
                "f1_macro": round(report["f1_macro"], 6),
                "mean_abs_forward_return": round(float(np.mean(np.abs(forward_test))), 6),
            }
            for rule, value in (("argmax", 0.0), ("confidence", 0.55)):
                positions = _positions(probs, rule, value, 0.0)
                sharpe, total, trades = _net_curve(positions, forward_test, COST_BPS)
                entry[f"sharpe_{rule}"] = round(sharpe, 3)
                entry[f"trades_{rule}"] = int(trades)
                entry[f"net_{rule}"] = round(total, 4)
            key = f"h{horizon}_t{threshold}"
            results["configs"][key] = entry
            print(key, json.dumps(entry, ensure_ascii=False))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("escrito em", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
