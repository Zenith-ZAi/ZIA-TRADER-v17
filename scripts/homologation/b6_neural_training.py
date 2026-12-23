#!/usr/bin/env python3
"""Harness B6: treina Transformer/LSTM, registra e prova carregamento ativo.

Uso:
    python scripts/homologation/b6_neural_training.py \
        --rows 1500 --seed 42 --model-dir /tmp/zia-neural-models \
        --registry-db /tmp/zia-neural-registry.db --json /tmp/b6_neural.json

O dataset é sintético e determinístico; o resultado prova engenharia, não edge
de mercado. Código 0 somente se ambos os modelos forem promovidos e verificáveis.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from database_manager import DatabaseManager  # noqa: E402
from learning.model_registry import ModelRegistryStore  # noqa: E402
from learning.neural_training import NeuralTrainingConfig, train_neural_models  # noqa: E402
from learning.synthetic_dataset import (  # noqa: E402
    SYNTHETIC_SOURCE_TAG,
    generate_synthetic_ohlcv,
    synthetic_fingerprint,
    write_synthetic_csv,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--model-dir", default="/tmp/zia-b6-neural-models")
    parser.add_argument("--registry-db", default="/tmp/zia-b6-neural-registry.db")
    parser.add_argument("--json", dest="json_out", default="")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args(argv)

    dataset_path = Path("/tmp/zia-b6-neural-dataset.csv")
    write_synthetic_csv(dataset_path, rows=args.rows, seed=args.seed, timeframe="1h")
    fingerprint = synthetic_fingerprint(generate_synthetic_ohlcv(rows=args.rows, seed=args.seed, timeframe="1h"))

    model_dir = Path(args.model_dir)
    if model_dir.exists() and not args.keep:
        shutil.rmtree(model_dir)
    registry_db = Path(args.registry_db)
    if registry_db.exists():
        registry_db.unlink()
    manager = DatabaseManager(f"sqlite:///{registry_db}")
    manager.create_tables()
    registry = ModelRegistryStore(manager)
    config = NeuralTrainingConfig(
        seed=args.seed,
        epochs=8,
        transformer_d_model=32,
        transformer_nhead=4,
        transformer_layers=1,
        lstm_hidden_dim=64,
        lstm_layers=1,
    )
    try:
        report = train_neural_models(dataset_path, model_dir, config=config, registry=registry)
        active = {name: registry.active_version(name) for name in ("transformer", "lstm")}
        report.update({
            "source": SYNTHETIC_SOURCE_TAG,
            "dataset_fingerprint": fingerprint,
            "active_versions": active,
            "note": "sintético: prova de engenharia, não evidência de performance de mercado",
        })
        report["status"] = "PASSED" if all(active.values()) and report["status"] == "PASSED" else "FAILED"
        payload = json.dumps(report, indent=2, ensure_ascii=False)
        print(payload)
        if args.json_out:
            Path(args.json_out).write_text(payload + "\n", encoding="utf-8")
        return 0 if report["status"] == "PASSED" else 1
    finally:
        manager.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
