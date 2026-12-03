"""Walk-forward da hipótese h12 (horizonte 12 h, rótulo ±0,3%, filtro de confiança 0,55).

Pergunta: o Sharpe +0,52 observado em um único bloco de teste sobrevive a walk-forward
em 3 folds com purga/embargo, ou era inflação de seleção múltipla?

Protocolo (fixado antes de rodar, para não repetir o erro da varredura):
- folds=3, expanding window, purga=embargo=horizonte (12 barras), amostragem não sobreposta.
- limiar de confiança 0,55 fixo a priori (veio do estudo anterior, não é escolhido aqui).
- métricas por fold: Brier, BSS vs prior de treino do fold, Sharpe líquido anualizado.
- controle: 500 estratégias aleatórias com o mesmo número de trades (permutação temporal
  das posições) para estimar a probabilidade de o Sharpe observado surgir por acaso.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
import xgboost as xgb

from ai.feature_pipeline import build_supervised_dataset
from ai.train_ensemble import load_ohlcv
from learning.model_validation import make_walk_forward_splits, probability_metrics
from scripts.research.btc_calibration_study import build_extended_features

HORIZON = 12
THRESHOLD = 0.003
CONFIDENCE = 0.55
COST_BPS = 15.0
# amostragem não sobreposta a cada HORIZON barras de 1h
PERIODS_PER_YEAR = 24 * 365 // HORIZON


def _net(positions: np.ndarray, forward: np.ndarray) -> np.ndarray:
    cost = COST_BPS / 10_000.0
    net = np.empty(len(positions))
    previous = 0.0
    for index, (position, result) in enumerate(zip(positions, forward)):
        turnover = abs(position - previous)
        net[index] = position * result - turnover * cost
        previous = position
    if len(net) and previous:
        net[-1] -= abs(previous) * cost
    return net


def _sharpe(net: np.ndarray) -> float:
    std = net.std(ddof=1)
    if not np.isfinite(std) or std == 0:
        return 0.0
    return float(net.mean() / std * math.sqrt(PERIODS_PER_YEAR))


def _positions(probs: np.ndarray, confidence: float | None) -> np.ndarray:
    buy, sell = probs[:, 2], probs[:, 0]
    base = np.where(buy > sell, 1.0, -1.0)
    if confidence is None:
        return base
    return np.where(probs.max(axis=1) >= confidence, base, 0.0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default="data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz")
    parser.add_argument("--out", default="docs/reports/btc_walk_forward_h12.json")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--permutations", type=int, default=500)
    args = parser.parse_args()

    ohlcv = load_ohlcv(args.source)
    features = build_extended_features(ohlcv)
    _, labels = build_supervised_dataset(ohlcv, HORIZON, THRESHOLD, -THRESHOLD)
    index = features.dropna().index.intersection(labels.index)
    features, labels = features.loc[index], labels.loc[index]
    close = pd.to_numeric(ohlcv["close"], errors="coerce")
    forward_all = (close.shift(-HORIZON) / close - 1.0).reindex(index).fillna(0.0)

    splits = make_walk_forward_splits(
        len(features), folds=3, purge_gap=HORIZON, embargo=HORIZON
    )
    X = features.to_numpy(dtype=float)
    folds = []
    net_selective_all, net_argmax_all = [], []
    rng = np.random.default_rng(args.seed)

    for split in splits:
        train_idx = np.arange(split["train_start"], split["train_end"])
        test_idx = np.arange(split["test_start"], split["test_end"], HORIZON)
        y_train = labels.iloc[train_idx].to_numpy(dtype=int)
        y_test = labels.iloc[test_idx].to_numpy(dtype=int)
        forward = forward_all.iloc[test_idx].to_numpy(dtype=float)
        rf = RandomForestClassifier(n_estimators=200, random_state=args.seed, class_weight="balanced_subsample", n_jobs=1)
        xgbm = xgb.XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.9,
                                 colsample_bytree=0.9, random_state=args.seed, eval_metric="mlogloss", n_jobs=1)
        rf.fit(X[train_idx], y_train)
        xgbm.fit(X[train_idx], y_train)
        probs = (rf.predict_proba(X[test_idx]) + xgbm.predict_proba(X[test_idx])) / 2.0
        priors = labels.iloc[train_idx].value_counts(normalize=True).reindex([0, 1, 2]).fillna(0.0).to_numpy(dtype=float)
        report = probability_metrics(y_test, probs, reference_priors=priors)

        selective = _positions(probs, CONFIDENCE)
        argmax = _positions(probs, None)
        net_selective = _net(selective, forward)
        net_argmax = _net(argmax, forward)
        net_selective_all.append(net_selective)
        net_argmax_all.append(net_argmax)

        # controle: mesma quantidade de trades, posições permutadas no tempo
        trades = int(np.sum(np.abs(np.diff(np.concatenate([[0.0], selective]))) > 0))
        null_sharpes = []
        if trades > 0:
            for _ in range(args.permutations):
                shuffled = rng.permutation(selective)
                null_sharpes.append(_sharpe(_net(shuffled, forward)))
        p_value = float(np.mean(np.asarray(null_sharpes) >= _sharpe(net_selective))) if null_sharpes else 1.0

        folds.append({
            "fold": split["fold"],
            "train_rows": int(len(train_idx)),
            "test_rows": int(len(test_idx)),
            "test_start": str(features.index[test_idx[0]]),
            "test_end": str(features.index[test_idx[-1]]),
            "brier": round(report["brier_score"], 6),
            "baseline_brier_climatology": round(report["baseline_brier_climatology"], 6),
            "bss_climatology": round(report["brier_skill_climatology"], 6),
            "ece": round(report["ece"], 6),
            "f1_macro": round(report["f1_macro"], 6),
            "selective": {
                "sharpe": round(_sharpe(net_selective), 3),
                "net_sum": round(float(net_selective.sum()), 4),
                "trades": trades,
                "exposure": round(float(np.mean(selective != 0)), 3),
                "p_value_vs_shuffled": round(p_value, 4),
            },
            "argmax": {
                "sharpe": round(_sharpe(net_argmax), 3),
                "net_sum": round(float(net_argmax.sum()), 4),
                "trades": int(np.sum(np.abs(np.diff(np.concatenate([[0.0], argmax]))) > 0)),
            },
        })
        print(json.dumps(folds[-1], ensure_ascii=False))

    pooled_selective = np.concatenate(net_selective_all)
    pooled_argmax = np.concatenate(net_argmax_all)
    fold_sharpes = [fold["selective"]["sharpe"] for fold in folds]
    results = {
        "config": {"horizon": HORIZON, "label_threshold": THRESHOLD, "confidence": CONFIDENCE,
                   "cost_bps": COST_BPS, "folds": 3, "purge": HORIZON, "embargo": HORIZON},
        "folds": folds,
        "summary": {
            "fold_sharpes_selective": fold_sharpes,
            "mean_fold_sharpe": round(float(np.mean(fold_sharpes)), 3),
            "min_fold_sharpe": round(float(np.min(fold_sharpes)), 3),
            "folds_positive": int(sum(1 for value in fold_sharpes if value > 0)),
            "pooled_sharpe_selective": round(_sharpe(pooled_selective), 3),
            "pooled_sharpe_argmax": round(_sharpe(pooled_argmax), 3),
            "pooled_net_selective": round(float(pooled_selective.sum()), 4),
            "mean_bss": round(float(np.mean([fold["bss_climatology"] for fold in folds])), 6),
            "gate_min_brier_skill": 0.02,
            "gate_min_oos_sharpe": 0.5,
            "passes_gate": bool(
                np.mean([fold["bss_climatology"] for fold in folds]) >= 0.02
                and min(fold_sharpes) > 0.5
            ),
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results["summary"], ensure_ascii=False, indent=2))
    print("escrito em", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
