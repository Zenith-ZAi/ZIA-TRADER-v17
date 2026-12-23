#!/usr/bin/env python3
"""B12 — efeito do limiar de confiança antes/depois da calibração.

Reconstrói validação e teste dos candidatos B12, aplica um grid de thresholds
somente para análise e escolhe o threshold pelo Sharpe de **validação**. O teste
é reportado depois da escolha e serve apenas como diagnóstico, não como
promoção. Custos são simulados e explícitos.

Uso:
    PYTHONPATH=. .venv/bin/python scripts/research/b12_confidence_threshold_study.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai.calibrated_ensemble import CalibratedEnsembleModel  # noqa: E402
from ai.ensemble_model import EnsembleModel  # noqa: E402
from core.feature_pipeline import FeaturePipeline  # noqa: E402
from learning.dataset_provenance import load_b1_dataset  # noqa: E402
from learning.model_validation import probability_metrics  # noqa: E402

ACTION_MAP = ("sell", "hold", "buy")
LABEL_HOLD = 1


def _split_blocks(ohlcv, features, labels, horizon: int):
    n = len(features)
    train_cut = int(n * 0.60)
    valid_cut = int(n * 0.80)
    valid_end = valid_cut - horizon
    forward = (
        pd.to_numeric(ohlcv["close"], errors="coerce").shift(-horizon)
        / pd.to_numeric(ohlcv["close"], errors="coerce")
        - 1.0
    ).reindex(features.index).fillna(0.0)
    return {
        "validation": (
            features.iloc[train_cut:valid_end],
            labels.iloc[train_cut:valid_end],
            forward.iloc[train_cut:valid_end],
        ),
        "test": (features.iloc[valid_cut:], labels.iloc[valid_cut:], forward.iloc[valid_cut:]),
    }


def _threshold_metrics(
    probabilities: np.ndarray,
    targets: np.ndarray,
    forward_returns: np.ndarray,
    *,
    threshold: float,
    cost_bps: float,
) -> dict[str, Any]:
    confidence = probabilities.max(axis=1)
    selected = confidence >= float(threshold)
    actions = np.where(selected, probabilities.argmax(axis=1), LABEL_HOLD)
    positions = np.where(actions == 2, 1.0, np.where(actions == 0, -1.0, 0.0))
    cost = float(cost_bps) / 10_000.0
    net = np.empty(len(positions), dtype=float)
    previous = 0.0
    for index, (position, result) in enumerate(zip(positions, forward_returns)):
        turnover = abs(float(position) - previous)
        net[index] = float(position) * float(result) - turnover * cost
        previous = float(position)
    if len(net) and previous:
        net[-1] -= abs(previous) * cost
    std = float(net.std(ddof=1)) if len(net) > 1 else 0.0
    sharpe = float(net.mean() / std * np.sqrt(24.0 * 365.0)) if std > 0 else 0.0
    directional = net[actions != LABEL_HOLD]
    predicted = actions
    return {
        "threshold": float(threshold),
        "rows": int(len(targets)),
        "signal_count": int((actions != LABEL_HOLD).sum()),
        "coverage": float((actions != LABEL_HOLD).mean()) if len(targets) else 0.0,
        "accuracy": float((predicted == targets).mean()) if len(targets) else 0.0,
        "f1_macro": float(
            f1_score(targets, predicted, labels=[0, 1, 2], average="macro", zero_division=0)
        ),
        "net_return_sum": float(net.sum()),
        "mean_net_return": float(net.mean()) if len(net) else 0.0,
        "sharpe_proxy": sharpe,
        "directional_win_rate": float((directional > 0).mean()) if directional.size else None,
        "cost_assumption_bps": float(cost_bps),
    }


def _variant_curve(
    probabilities: np.ndarray,
    targets: np.ndarray,
    forward_returns: np.ndarray,
    *,
    thresholds: tuple[float, ...],
    cost_bps: float,
) -> list[dict[str, Any]]:
    return [
        _threshold_metrics(
            probabilities,
            targets,
            forward_returns,
            threshold=threshold,
            cost_bps=cost_bps,
        )
        for threshold in thresholds
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", default="docs/evidence/b12_calibration_study.json")
    parser.add_argument("--dataset-dir", default="data/raw/binance/spot")
    parser.add_argument("--manifest", default="data/manifests/binance_spot_1h_2022-01_2025-11.json")
    parser.add_argument("--json", dest="json_out", default="docs/evidence/b12_confidence_threshold_study.json")
    parser.add_argument("--cost-bps", type=float, default=15.0)
    args = parser.parse_args(argv)
    thresholds = (0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80)
    evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
    results: dict[str, Any] = {}
    for symbol, symbol_report in evidence["symbols"].items():
        ohlcv, provenance = load_b1_dataset(
            Path(args.dataset_dir) / f"{symbol}-1h-2022-01_2025-11.csv.gz",
            Path(args.manifest),
            symbol,
            min_coverage=0.995,
        )
        features, labels = FeaturePipeline().build_supervised(ohlcv, 3, 0.001, -0.001)
        blocks = _split_blocks(ohlcv, features, labels, horizon=3)
        raw_model = EnsembleModel(symbol_report["artifact_dir"], random_state=42)
        calibrated_model = CalibratedEnsembleModel.load(
            symbol_report["artifact_dir"],
            Path(symbol_report["artifact_dir"]) / "calibration.json",
        )
        variants: dict[str, Any] = {}
        for variant, model in (("raw", raw_model), ("calibrated", calibrated_model)):
            block_results: dict[str, Any] = {}
            for block_name, (x, y, forward) in blocks.items():
                probabilities = model.predict_proba(x)
                block_results[block_name] = {
                    "curve": _variant_curve(
                        probabilities,
                        y.to_numpy(dtype=int),
                        forward.to_numpy(dtype=float),
                        thresholds=thresholds,
                        cost_bps=args.cost_bps,
                    ),
                    "probability": probability_metrics(
                        y.to_numpy(dtype=int),
                        probabilities,
                    ),
                }
            validation_curve = block_results["validation"]["curve"]
            selected = max(
                validation_curve,
                key=lambda item: (item["sharpe_proxy"], item["coverage"]),
            )
            selected_threshold = float(selected["threshold"])
            selected_test = next(
                item for item in block_results["test"]["curve"]
                if item["threshold"] == selected_threshold
            )
            variants[variant] = {
                "validation": block_results["validation"],
                "test": block_results["test"],
                "selected_threshold_by_validation_sharpe": selected_threshold,
                "selected_validation": selected,
                "selected_test": selected_test,
            }
        results[symbol] = {
            "symbol": symbol,
            "model_version": raw_model.metadata.get("model_version"),
            "calibration_method": symbol_report["calibration"]["selected_method"],
            "dataset_sha256": provenance.dataset_sha256,
            "variants": variants,
        }

    payload = {
        "schema_version": "b12_confidence_threshold_study_v1",
        "status": "COMPLETED_RESEARCH_ONLY",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "thresholds": list(thresholds),
        "cost_bps": args.cost_bps,
        "selection_rule": "threshold escolhido pelo maior Sharpe na validação; teste apenas diagnostico",
        "symbols": results,
        "safety": {
            "production_eligible": False,
            "mainnet_used": False,
            "orders_submitted": 0,
            "models_promoted": 0,
        },
        "note": (
            "Calibração pode reduzir confiança e cobertura; Sharpe negativo em teste "
            "não é promovido. O grid é diagnóstico, não otimização de produção."
        ),
    }
    output = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    destination = Path(args.json_out)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
