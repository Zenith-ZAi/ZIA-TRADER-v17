#!/usr/bin/env python3
"""B12 — auditoria reprodutível de datasets reais e artefatos de modelo.

Não treina nem altera artefatos. Verifica proveniência B1, cobertura, gaps,
distribuição de labels em múltiplos horizontes, features NaN e o estado de
elegibilidade dos modelos ativos/candidatos.

Uso:
    PYTHONPATH=. .venv/bin/python scripts/research/b12_data_audit.py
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.feature_pipeline import FeaturePipeline  # noqa: E402
from learning.dataset_provenance import load_b1_dataset  # noqa: E402


def _label_block(
    ohlcv: pd.DataFrame,
    *,
    horizon: int,
    buy_threshold: float,
    sell_threshold: float,
) -> dict[str, Any]:
    features, labels = FeaturePipeline().build_supervised(
        ohlcv, horizon, buy_threshold, sell_threshold
    )
    distribution = (
        labels.value_counts(normalize=True).reindex([0, 1, 2]).fillna(0.0).to_dict()
    )
    return {
        "horizon": int(horizon),
        "rows": int(len(features)),
        "features": int(features.shape[1]),
        "label_distribution": {
            "sell": float(distribution[0]),
            "hold": float(distribution[1]),
            "buy": float(distribution[2]),
        },
        "feature_nan_ratio": {
            str(column): float(features[column].isna().mean())
            for column in features.columns
        },
        "feature_infinite_count": int(np.isinf(features.to_numpy(dtype=float)).sum()),
    }


def _artifact_audit(root: Path, pattern: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(root.rglob(pattern)):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            records.append({"path": str(path), "error": str(exc)})
            continue
        records.append(
            {
                "path": str(path),
                "model_version": payload.get("model_version"),
                "production_eligible": payload.get(
                    "production_eligible",
                    (payload.get("qualification") or {}).get("production_eligible"),
                ),
                "promotion_scope": payload.get(
                    "promotion_scope",
                    (payload.get("qualification") or {}).get("implementation"),
                ),
                "dataset_sha256": payload.get("dataset_sha256"),
                "source": payload.get("source") or (payload.get("dataset") or {}).get("path"),
                "decision": payload.get("decision"),
                "registry_status": payload.get("registry_status"),
            }
        )
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    parser.add_argument("--dataset-dir", default="data/raw/binance/spot")
    parser.add_argument("--manifest", default="data/manifests/binance_spot_1h_2022-01_2025-11.json")
    parser.add_argument("--models-dir", default="models")
    parser.add_argument("--json", dest="json_out", default="docs/evidence/b12_data_audit.json")
    args = parser.parse_args(argv)

    reports: dict[str, Any] = {}
    for symbol in [item.strip().upper() for item in args.symbols.split(",") if item.strip()]:
        ohlcv, provenance = load_b1_dataset(
            Path(args.dataset_dir) / f"{symbol}-1h-2022-01_2025-11.csv.gz",
            Path(args.manifest),
            symbol,
            min_coverage=0.995,
        )
        reports[symbol] = {
            "provenance": provenance.to_dict(),
            "rows": int(len(ohlcv)),
            "first_timestamp": str(ohlcv.index[0]),
            "last_timestamp": str(ohlcv.index[-1]),
            "timezone": str(ohlcv.index.tz),
            "monotonic": bool(ohlcv.index.is_monotonic_increasing),
            "unique_timestamps": bool(ohlcv.index.is_unique),
            "horizons": [
                _label_block(
                    ohlcv,
                    horizon=horizon,
                    buy_threshold=0.001,
                    sell_threshold=-0.001,
                )
                for horizon in (1, 3, 6, 12)
            ],
        }

    payload = {
        "schema_version": "b12_data_audit_v1",
        "status": "COMPLETED",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "manifest": str(Path(args.manifest).resolve()),
        "symbols": reports,
        "active_and_candidate_models": [
            *_artifact_audit(Path(args.models_dir), "*.metadata.json"),
            *_artifact_audit(Path(args.models_dir), "ensemble_metadata.json"),
        ],
        "b12_candidates": _artifact_audit(
            Path(args.models_dir) / "b12_candidates", "b12_model_card.json"
        ),
        "safety": {
            "production_eligible": False,
            "mainnet_used": False,
            "orders_submitted": 0,
        },
        "note": (
            "Dados reais certificados pelo manifesto B1. Modelos ativos e candidatos "
            "continuam sem promoção; a auditoria não altera artefatos."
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
