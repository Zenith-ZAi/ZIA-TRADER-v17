#!/usr/bin/env python3
"""Ativa artefatos neurais aprovados no runtime padrão (Sandbox).

Treina Transformer/LSTM com a arquitetura exata de `Settings`, registra no
registry do banco configurado e copia os artefatos para `models/`. O dataset é
sintético e rotulado como validação de engenharia; não é edge de mercado.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402
from database_manager import DatabaseManager  # noqa: E402
from learning.ensemble_training import EnsembleTrainingConfig, train_ensemble_artifact  # noqa: E402
from learning.model_registry import ModelRegistryStore  # noqa: E402
from learning.neural_training import NeuralTrainingConfig, train_neural_models  # noqa: E402
from learning.synthetic_dataset import write_synthetic_csv  # noqa: E402


def main() -> int:
    settings = Settings()
    dataset = Path("/tmp/zia-b5-neural-dataset.csv")
    write_synthetic_csv(dataset, rows=1500, seed=42, timeframe="1h")
    model_dir = Path(settings.ENSEMBLE_MODEL_DIR)
    model_dir.mkdir(parents=True, exist_ok=True)

    backup = model_dir / f"backup_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    existing = [p for p in model_dir.iterdir() if p.is_file()]
    if existing:
        backup.mkdir(parents=True, exist_ok=True)
        for path in existing:
            shutil.copy2(path, backup / path.name)

    db = DatabaseManager(settings.DATABASE_URL)
    db.create_tables()
    registry = ModelRegistryStore(db)
    config = NeuralTrainingConfig(
        seed=42,
        epochs=8,
        input_dim=int(settings.TRANSFORMER_INPUT_DIM),
        transformer_d_model=int(settings.TRANSFORMER_D_MODEL),
        transformer_nhead=int(settings.TRANSFORMER_NHEAD),
        transformer_layers=int(settings.TRANSFORMER_NUM_ENCODER_LAYERS),
        lstm_hidden_dim=int(settings.LSTM_HIDDEN_DIM),
        lstm_layers=int(settings.LSTM_NUM_LAYERS),
        lstm_output_dim=int(settings.LSTM_OUTPUT_DIM),
    )
    try:
        report = train_neural_models(dataset, model_dir, config=config, registry=registry)
        ensemble = train_ensemble_artifact(
            dataset,
            model_dir,
            config=EnsembleTrainingConfig(seed=42),
            registry=registry,
        )
        report["ensemble"] = ensemble
        if ensemble["status"] != "PASSED":
            report["status"] = "FAILED"
        report["active_versions"] = {
            name: registry.active_version(name) for name in ("transformer", "lstm", "ensemble")
        }
        report["model_dir"] = str(model_dir.resolve())
        report["database_url"] = settings.DATABASE_URL
        report["note"] = "sintético; valida runtime, não performance de mercado"
        report["status"] = (
            "PASSED"
            if report.get("status") == "PASSED" and all(report["active_versions"].values())
            else "FAILED"
        )
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["status"] == "PASSED" else 1
    finally:
        db.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
