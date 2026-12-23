#!/usr/bin/env python3
"""Verifica que o runtime padrão carrega os artefatos neurais ativos."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai.price_lstm_model import PriceLSTMModel  # noqa: E402
from ai.price_transformer_model import PriceTransformerModel  # noqa: E402
from ai.ensemble_model import EnsembleModel  # noqa: E402
from config.settings import Settings  # noqa: E402
from core.engine import RoboTraderUnified  # noqa: E402
from database_manager import DatabaseManager  # noqa: E402
from learning.model_registry import ModelRegistryStore  # noqa: E402


def main() -> int:
    settings = Settings(NEURAL_MODELS_ENABLED=True)
    db = DatabaseManager(settings.DATABASE_URL)
    engine = RoboTraderUnified.__new__(RoboTraderUnified)
    engine.settings = settings
    engine.db_manager = db
    engine.transformer_model = PriceTransformerModel(
        settings.TRANSFORMER_INPUT_DIM, settings.TRANSFORMER_D_MODEL,
        settings.TRANSFORMER_NHEAD, settings.TRANSFORMER_NUM_ENCODER_LAYERS,
    )
    engine.lstm_model = PriceLSTMModel(
        settings.LSTM_INPUT_DIM, settings.LSTM_HIDDEN_DIM,
        settings.LSTM_NUM_LAYERS, settings.LSTM_OUTPUT_DIM,
    )
    engine.risk_ai = SimpleNamespace(_parse_utc=lambda value: datetime.fromisoformat(value))
    neural_ready = engine._load_neural_weights()
    engine.ensemble_model = EnsembleModel(
        settings.ENSEMBLE_MODEL_DIR,
        registry_store=ModelRegistryStore(db),
        require_active_registry=True,
    )
    ensemble_ready = bool(engine.ensemble_model.is_trained)
    ready = bool(neural_ready and ensemble_ready)
    report = {
        "status": "PASSED" if ready else "FAILED",
        "ready": ready,
        "neural_ready": neural_ready,
        "ensemble_ready": ensemble_ready,
        "ensemble_version": engine.ensemble_model.metadata.get("model_version"),
        "ensemble_load_status": engine.ensemble_model.load_status,
        "versions": engine.neural_model_versions,
        "scaler_dimensions": {
            name: {
                "feature_mean": int(scaler["feature_mean"].shape[0]),
                "feature_std": int(scaler["feature_std"].shape[0]),
                "target_scale": float(scaler["target_scale"]),
            }
            for name, scaler in engine.neural_preprocessing.items()
        },
        "weights": dict(settings.ENSEMBLE_WEIGHTS),
        "artifact_dir": str(Path(settings.ENSEMBLE_MODEL_DIR).resolve()),
        "note": "artefatos sintéticos de validação de runtime; produção exige dataset autorizado",
    }
    db.engine.dispose()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
