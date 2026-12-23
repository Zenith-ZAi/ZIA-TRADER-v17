"""B6 — treino neural, registry ativo e carregamento verificado pelo motor."""
import json
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
import torch

from ai.price_lstm_model import PriceLSTMModel
from ai.price_transformer_model import PriceTransformerModel
from config.settings import Settings
from core.engine import RoboTraderUnified
from core.feature_pipeline import FeaturePipeline
from core.model_voting import aggregate_model_votes
from database_manager import DatabaseManager
from learning.ensemble_training import EnsembleTrainingConfig, train_ensemble_artifact
from learning.model_registry import ModelRegistryStore
from learning.neural_training import NeuralTrainingConfig, predict_neural_return, train_neural_models
from learning.synthetic_dataset import write_synthetic_csv


@pytest.fixture()
def trained(tmp_path):
    dataset = write_synthetic_csv(tmp_path / "dataset.csv", rows=900, seed=42, timeframe="1h")
    db = DatabaseManager(f"sqlite:///{tmp_path / 'registry.db'}")
    db.create_tables()
    registry = ModelRegistryStore(db)
    config = NeuralTrainingConfig(
        seed=42,
        epochs=4,
        transformer_d_model=16,
        transformer_nhead=4,
        transformer_layers=1,
        lstm_hidden_dim=32,
        lstm_layers=1,
    )
    report = train_neural_models(dataset, tmp_path / "models", config=config, registry=registry)
    return tmp_path, db, registry, report, config


def test_neural_training_promotes_and_registers_active_artifacts(trained):
    tmp_path, db, registry, report, config = trained
    assert report["status"] == "PASSED"
    assert set(report["promoted"]) == {"transformer", "lstm"}
    assert registry.active_version("transformer") == report["models"]["transformer"]["model_version"]
    assert registry.active_version("lstm") == report["models"]["lstm"]["model_version"]
    for name in ("transformer", "lstm"):
        artifact = tmp_path / "models" / f"{name}.pt"
        manifest = json.loads((tmp_path / "models" / f"{name}.pt.metadata.json").read_text())
        assert artifact.is_file()
        assert manifest["model_name"] == name
        assert manifest["oos_validation_passed"] is True
        assert manifest["production_eligible"] is False
        assert manifest["promotion_scope"] == "synthetic_pipeline_validation"
        assert len(manifest["feature_mean"]) == config.input_dim
        assert len(manifest["feature_std"]) == config.input_dim
        assert manifest["target_scale"] > 0
        metrics = manifest["validation_metrics"]
        assert metrics["validation"]["directional_accuracy"] >= config.min_directional_accuracy
        assert metrics["test"]["directional_accuracy"] >= config.min_directional_accuracy
        assert metrics["validation"]["net_return_sum"] > 0
        assert metrics["test"]["net_return_sum"] > 0
        assert registry.verify_active_artifact(name, manifest["model_version"], manifest["artifact_sha256"])
    db.engine.dispose()


def test_engine_loads_active_neural_artifacts_with_scaler(trained):
    tmp_path, db, registry, report, config = trained
    settings = Settings(
        DATABASE_URL=f"sqlite:///{tmp_path / 'registry.db'}",
        NEURAL_MODELS_ENABLED=True,
        TRANSFORMER_INPUT_DIM=config.input_dim,
        TRANSFORMER_D_MODEL=config.transformer_d_model,
        TRANSFORMER_NHEAD=config.transformer_nhead,
        TRANSFORMER_NUM_ENCODER_LAYERS=config.transformer_layers,
        LSTM_INPUT_DIM=config.input_dim,
        LSTM_HIDDEN_DIM=config.lstm_hidden_dim,
        LSTM_NUM_LAYERS=config.lstm_layers,
        LSTM_OUTPUT_DIM=1,
        TRANSFORMER_WEIGHTS_PATH=str(tmp_path / "models" / "transformer.pt"),
        LSTM_WEIGHTS_PATH=str(tmp_path / "models" / "lstm.pt"),
    )
    engine = RoboTraderUnified.__new__(RoboTraderUnified)
    engine.settings = settings
    engine.db_manager = db
    engine.transformer_model = PriceTransformerModel(
        config.input_dim, config.transformer_d_model,
        config.transformer_nhead, config.transformer_layers,
    )
    engine.lstm_model = PriceLSTMModel(
        config.input_dim, config.lstm_hidden_dim, config.lstm_layers, 1
    )
    engine.risk_ai = SimpleNamespace(_parse_utc=lambda value: datetime.fromisoformat(value))

    assert engine._load_neural_weights() is True
    assert set(engine.neural_model_versions) == {"transformer", "lstm"}
    assert engine.neural_preprocessing["transformer"]["feature_mean"].shape == (config.input_dim,)
    assert engine.neural_preprocessing["lstm"]["target_scale"] > 0
    db.engine.dispose()


def test_engine_rejects_tampered_neural_artifact(trained):
    tmp_path, db, registry, report, config = trained
    artifact = tmp_path / "models" / "transformer.pt"
    artifact.write_bytes(artifact.read_bytes() + b"tamper")
    settings = Settings(
        DATABASE_URL=f"sqlite:///{tmp_path / 'registry.db'}",
        NEURAL_MODELS_ENABLED=True,
        TRANSFORMER_INPUT_DIM=config.input_dim,
        TRANSFORMER_D_MODEL=config.transformer_d_model,
        TRANSFORMER_NHEAD=config.transformer_nhead,
        TRANSFORMER_NUM_ENCODER_LAYERS=config.transformer_layers,
        LSTM_INPUT_DIM=config.input_dim,
        LSTM_HIDDEN_DIM=config.lstm_hidden_dim,
        LSTM_NUM_LAYERS=config.lstm_layers,
        TRANSFORMER_WEIGHTS_PATH=str(artifact),
        LSTM_WEIGHTS_PATH=str(tmp_path / "models" / "lstm.pt"),
    )
    engine = RoboTraderUnified.__new__(RoboTraderUnified)
    engine.settings = settings
    engine.db_manager = db
    engine.transformer_model = PriceTransformerModel(
        config.input_dim, config.transformer_d_model,
        config.transformer_nhead, config.transformer_layers,
    )
    engine.lstm_model = PriceLSTMModel(
        config.input_dim, config.lstm_hidden_dim, config.lstm_layers, 1
    )
    engine.risk_ai = SimpleNamespace(_parse_utc=lambda value: datetime.fromisoformat(value))

    assert engine._load_neural_weights() is False
    assert engine.neural_model_versions == {}
    assert engine.neural_preprocessing == {}
    db.engine.dispose()


def test_active_neural_inference_is_deterministic_and_weighted(trained):
    tmp_path, db, registry, report, config = trained
    ohlcv = pd.read_csv(tmp_path / "dataset.csv", parse_dates=["timestamp"], index_col="timestamp")
    features = FeaturePipeline().build_features(ohlcv).dropna().tail(config.seq_len).to_numpy(dtype=np.float32)
    predictions = {}
    for name, model_cls, args in (
        ("transformer", PriceTransformerModel, (config.input_dim, config.transformer_d_model, config.transformer_nhead, config.transformer_layers)),
        ("lstm", PriceLSTMModel, (config.input_dim, config.lstm_hidden_dim, config.lstm_layers, 1)),
    ):
        manifest = json.loads((tmp_path / "models" / f"{name}.pt.metadata.json").read_text())
        model = model_cls(*args)
        model.load_state_dict(torch.load(tmp_path / "models" / f"{name}.pt", map_location="cpu", weights_only=True))
        scaler = {
            "feature_mean": manifest["feature_mean"],
            "feature_std": manifest["feature_std"],
            "target_mean": manifest["target_mean"],
            "target_scale": manifest["target_scale"],
        }
        first = predict_neural_return(model, name, features, scaler)
        second = predict_neural_return(model, name, features, scaler)
        assert first == second
        assert np.isfinite(first)
        action = "buy" if first > 0.001 else "sell" if first < -0.001 else "hold"
        predictions[name] = {
            "model": name, "action": action, "confidence": min(1.0, abs(first) * 100),
            "version": manifest["model_version"],
        }
    predictions["ensemble"] = {"model": "ensemble", "action": "hold", "confidence": 0.5, "version": "ensemble-test"}
    vote = aggregate_model_votes(list(predictions.values()), {"transformer": 0.3, "lstm": 0.3, "ensemble": 0.4}, minimum_action_confidence=0.0)
    assert vote["status"] in {"ready", "model_disagreement", "model_vote_tie_hold", "low_confidence_hold"}
    assert set(vote.get("active_models", [])) == {"transformer", "lstm", "ensemble"}
    assert vote["action"] in {"buy", "sell", "hold"}
    db.engine.dispose()


def test_ensemble_training_promotes_and_registers_active_artifact(tmp_path):
    dataset = write_synthetic_csv(tmp_path / "dataset.csv", rows=900, seed=42, timeframe="1h")
    db = DatabaseManager(f"sqlite:///{tmp_path / 'registry.db'}")
    db.create_tables()
    registry = ModelRegistryStore(db)
    report = train_ensemble_artifact(
        dataset, tmp_path / "models",
        config=EnsembleTrainingConfig(seed=42), registry=registry,
    )
    assert report["status"] == "PASSED"
    manifest = json.loads((tmp_path / "models" / "ensemble_metadata.json").read_text())
    assert manifest["model_version"] == report["model_version"]
    assert manifest["decision"] == "accepted"
    assert manifest["registry_status"] == "active"
    assert manifest["production_eligible"] is False
    assert manifest["promotion_scope"] == "synthetic_pipeline_validation"
    assert registry.active_version("ensemble") == report["model_version"]
    assert registry.verify_active_artifact("ensemble", report["model_version"], report["artifact_sha256"])
    db.engine.dispose()


def test_missing_approved_ensemble_forces_hold():
    predictions = [
        {"model": "transformer", "action": "buy", "confidence": 0.9, "version": "t"},
        {"model": "lstm", "action": "buy", "confidence": 0.9, "version": "l"},
    ]
    vote = aggregate_model_votes(
        predictions,
        {"transformer": 0.3, "lstm": 0.3, "ensemble": 0.4},
        minimum_available_weight=1.0,
        minimum_action_confidence=0.0,
    )
    assert vote["action"] == "hold"
    assert vote["status"] == "insufficient_model_coverage"
    assert vote["available_weight"] == pytest.approx(0.6)


def test_engine_rejects_production_artifact_without_versioned_scaler(trained):
    tmp_path, db, registry, report, config = trained
    manifest_path = tmp_path / "models" / "transformer.pt.metadata.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["production_eligible"] = True
    manifest.pop("scaler_version", None)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    settings = Settings(
        DATABASE_URL=f"sqlite:///{tmp_path / 'registry.db'}",
        NEURAL_MODELS_ENABLED=True,
        TRANSFORMER_INPUT_DIM=config.input_dim,
        TRANSFORMER_D_MODEL=config.transformer_d_model,
        TRANSFORMER_NHEAD=config.transformer_nhead,
        TRANSFORMER_NUM_ENCODER_LAYERS=config.transformer_layers,
        LSTM_INPUT_DIM=config.input_dim,
        LSTM_HIDDEN_DIM=config.lstm_hidden_dim,
        LSTM_NUM_LAYERS=config.lstm_layers,
        LSTM_OUTPUT_DIM=1,
        TRANSFORMER_WEIGHTS_PATH=str(tmp_path / "models" / "transformer.pt"),
        LSTM_WEIGHTS_PATH=str(tmp_path / "models" / "lstm.pt"),
    )
    engine = RoboTraderUnified.__new__(RoboTraderUnified)
    engine.settings = settings
    engine.db_manager = db
    engine.transformer_model = PriceTransformerModel(
        config.input_dim, config.transformer_d_model,
        config.transformer_nhead, config.transformer_layers,
    )
    engine.lstm_model = PriceLSTMModel(
        config.input_dim, config.lstm_hidden_dim, config.lstm_layers, 1
    )
    engine.risk_ai = SimpleNamespace(_parse_utc=lambda value: datetime.fromisoformat(value))
    assert engine._load_neural_weights() is False
    db.engine.dispose()
