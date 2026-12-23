"""B6 — proveniência B1, purge/embargo, overfitting e promoção fail-closed."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from learning.b6_pipeline import promote_b6_candidate
from learning.dataset_provenance import (
    DatasetProvenanceError,
    canonical_fingerprint,
    load_b1_dataset,
)
from learning.ensemble_training import EnsembleTrainingConfig, _ensemble_overfitting
from learning.model_registry import artifact_sha256
from learning.neural_training import NeuralTrainingConfig, _overfitting, _split


def _frame(rows: int = 240) -> pd.DataFrame:
    index = pd.date_range("2024-01-01", periods=rows, freq="1h", tz="UTC")
    base = 100 + np.arange(rows) * 0.1
    frame = pd.DataFrame(
        {
            "open": base,
            "high": base + 1.0,
            "low": base - 1.0,
            "close": base + 0.5,
            "volume": np.full(rows, 10.0),
        },
        index=index,
    )
    frame.index.name = "timestamp"
    return frame


def _manifest(frame: pd.DataFrame, *, provider: str = "binance") -> dict:
    return {
        "manifest_version": 1,
        "source": {
            "provider": provider,
            "dataset": "spot_monthly_klines",
            "base_url": "https://data.binance.vision/data/spot/monthly/klines",
            "authentication": "none",
        },
        "parameters": {
            "symbols": ["BTCUSDT"],
            "timeframe": "1h",
            "start": "2024-01",
            "end": "2024-01",
            "timezone": "UTC",
            "storage_format": "csv.gz",
            "min_coverage": 0.995,
        },
        "symbols": {
            "BTCUSDT": {
                "dataset_sha256": canonical_fingerprint(frame),
                "rows": len(frame),
                "expected_bars": len(frame),
                "gaps": 0,
                "coverage": 1.0,
                "consolidated_rows": len(frame),
                "first_bar": frame.index[0].isoformat(),
                "last_bar": frame.index[-1].isoformat(),
            }
        },
    }


@pytest.fixture()
def b1_files(tmp_path):
    frame = _frame()
    dataset = tmp_path / "BTCUSDT-1h.csv"
    frame.to_csv(dataset, index_label="timestamp", float_format="%.10f")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(_manifest(frame)), encoding="utf-8")
    return dataset, manifest, frame


def test_b1_dataset_is_certified_and_hash_matches(b1_files):
    dataset, manifest, frame = b1_files
    loaded, provenance = load_b1_dataset(dataset, manifest, "BTCUSDT")
    pd.testing.assert_frame_equal(loaded, frame, check_freq=False)
    assert provenance.real_market_certified is True
    assert provenance.dataset_sha256 == canonical_fingerprint(frame)
    assert provenance.rows == len(frame)
    assert provenance.gaps == 0


def test_b1_dataset_tamper_is_rejected(b1_files):
    dataset, manifest, frame = b1_files
    tampered = frame.copy()
    tampered.iloc[-1, tampered.columns.get_loc("volume")] += 1.0
    tampered.to_csv(dataset, index_label="timestamp", float_format="%.10f")
    with pytest.raises(DatasetProvenanceError, match="hash canônico"):
        load_b1_dataset(dataset, manifest, "BTCUSDT")


def test_synthetic_manifest_is_not_real_market_certification(b1_files):
    dataset, manifest, frame = b1_files
    manifest.write_text(json.dumps(_manifest(frame, provider="synthetic")), encoding="utf-8")
    with pytest.raises(DatasetProvenanceError, match="provider"):
        load_b1_dataset(dataset, manifest, "BTCUSDT")


def test_out_of_order_b1_file_is_rejected_before_sorting(b1_files):
    dataset, manifest, frame = b1_files
    frame.iloc[::-1].to_csv(dataset, index_label="timestamp", float_format="%.10f")
    with pytest.raises(DatasetProvenanceError, match="fora de ordem"):
        load_b1_dataset(dataset, manifest, "BTCUSDT")


def test_split_purges_horizon_at_both_boundaries():
    config = NeuralTrainingConfig(horizon=3, train_fraction=0.6, validation_fraction=0.2)
    train, valid, test = _split(1000, config)
    assert train.stop + config.horizon == valid.start
    assert valid.stop + config.horizon == test.start
    assert train.stop >= 50 and valid.stop - valid.start >= 20 and test.stop - test.start >= 20


def test_overfitting_gate_detects_train_test_divergence():
    config = NeuralTrainingConfig(max_directional_gap=0.2, max_mse_ratio=3.0)
    train = {"directional_accuracy": 0.90, "mse": 0.001}
    validation = {"directional_accuracy": 0.55, "mse": 0.002}
    test = {"directional_accuracy": 0.54, "mse": 0.002}
    report = _overfitting(train, validation, test, config)
    assert report["overfit"] is True
    healthy = _overfitting(
        {"directional_accuracy": 0.60, "mse": 0.001},
        {"directional_accuracy": 0.56, "mse": 0.002},
        {"directional_accuracy": 0.55, "mse": 0.002},
        config,
    )
    assert healthy["overfit"] is False


def test_ensemble_overfitting_separates_memorization_from_oos_gap():
    cfg = EnsembleTrainingConfig(max_directional_gap=0.2)
    report = _ensemble_overfitting(
        {"accuracy": 0.99},
        {"accuracy": 0.55},
        {"accuracy": 0.54},
        cfg,
    )
    assert report["out_of_sample_overfit"] is False
    assert report["memorization_warning"] is True
    assert report["overfit"] is False
    bad_oos = _ensemble_overfitting(
        {"accuracy": 0.70},
        {"accuracy": 0.60},
        {"accuracy": 0.35},
        cfg,
    )
    assert bad_oos["out_of_sample_overfit"] is True
    assert bad_oos["overfit"] is True


class _FakeRegistry:
    def __init__(self, *, fail_activate: str | None = None):
        self.active: dict[str, str] = {}
        self.registered: dict[str, tuple[str, str]] = {}
        self.fail_activate = fail_activate

    def active_version(self, name):
        return self.active.get(name)

    def register(self, *, model_name, version, artifact_hash, dataset_hash, metrics_oos, training_config, status):
        self.registered[version] = (model_name, artifact_hash)

    def activate(self, version):
        if self.fail_activate and version.startswith(self.fail_activate):
            raise RuntimeError("falha simulada de ativação")
        model_name, artifact_hash = self.registered[version]
        self.active[model_name] = version

    def verify_active_artifact(self, name, version, artifact_hash):
        return self.active.get(name) == version and self.registered[version][1] == artifact_hash

    def mark_rollback(self, current_version, restored_version):
        name, _ = self.registered[current_version]
        if restored_version:
            self.active[name] = restored_version
        else:
            self.active.pop(name, None)

    def set_status(self, version, status):
        self.registered.pop(version, None)


def _candidate(tmp_path: Path) -> tuple[Path, dict]:
    source = tmp_path / "candidate"
    source.mkdir()
    neural_versions = {}
    for name in ("transformer", "lstm"):
        artifact = source / f"{name}.pt"
        artifact.write_bytes(f"model-{name}".encode())
        version = f"{name}-candidate"
        manifest = {
            "model_name": name,
            "model_version": version,
            "artifact_sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
            "dataset_sha256": "a" * 64,
            "production_eligible": True,
            "dataset_manifest_sha256": "b" * 64,
            "scaler_version": "scaler-test",
            "scaler_sha256": "c" * 64,
            "validation_metrics": {"test": {"directional_accuracy": 0.6}},
            "training_config": {"seed": 42},
        }
        (source / f"{name}.pt.metadata.json").write_text(json.dumps(manifest))
        neural_versions[name] = version
    for name in ("rf_model.joblib", "xgb_model.joblib"):
        (source / name).write_bytes(f"ensemble-{name}".encode())
    ensemble_meta = {
        "model_version": "ensemble-candidate",
        "dataset_sha256": "a" * 64,
        "production_eligible": True,
        "dataset_manifest_sha256": "b" * 64,
        "validation_metrics": {"test": {"accuracy": 0.6}},
        "training_config": {"seed": 42},
    }
    (source / "ensemble_metadata.json").write_text(json.dumps(ensemble_meta))
    report = {
        "status": "PASSED",
        "all_passed": True,
        "neural": {"models": {name: {"model_version": version} for name, version in neural_versions.items()}},
        "ensemble": {"status": "PASSED", "model_version": "ensemble-candidate"},
    }
    return source, report


def test_promotion_is_atomic_and_publishes_all_three(tmp_path):
    source, report = _candidate(tmp_path)
    target = tmp_path / "models"
    target.mkdir()
    (target / "transformer.pt").write_bytes(b"old-transformer")
    registry = _FakeRegistry()
    result = promote_b6_candidate(source, target, registry, registry, report)
    assert result["status"] == "PROMOTED"
    assert set(result["versions"]) == {"transformer", "lstm", "ensemble"}
    assert (target / "transformer.pt").read_bytes() == b"model-transformer"
    assert registry.active["ensemble"] == "ensemble-candidate"


def test_promotion_failure_restores_previous_files(tmp_path):
    source, report = _candidate(tmp_path)
    target = tmp_path / "models"
    target.mkdir()
    for name in ("transformer.pt", "lstm.pt", "rf_model.joblib", "xgb_model.joblib", "ensemble_metadata.json"):
        (target / name).write_bytes(f"old-{name}".encode())
    registry = _FakeRegistry(fail_activate="ensemble")
    with pytest.raises(RuntimeError, match="falha simulada"):
        promote_b6_candidate(source, target, registry, registry, report)
    assert (target / "transformer.pt").read_bytes() == b"old-transformer.pt"
    assert (target / "ensemble_metadata.json").read_bytes() == b"old-ensemble_metadata.json"


def test_promotion_refuses_non_passed_candidate(tmp_path):
    with pytest.raises(ValueError, match="não passou"):
        promote_b6_candidate(tmp_path, tmp_path / "models", None, None, {"status": "PARTIALLY_COMPLETED"})
