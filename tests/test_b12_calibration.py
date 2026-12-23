from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ai.calibrated_ensemble import CalibratedEnsembleModel
from ai.ensemble_model import EnsembleModel
from ai.feature_pipeline import MODEL_FEATURE_COLUMNS
from learning.calibration import (
    CalibrationError,
    ProbabilityCalibrator,
    compare_calibration_methods,
)
from scripts.research.b12_calibration_study import _split


def _overconfident_sample(seed: int = 7, rows: int = 2400) -> tuple[np.ndarray, np.ndarray]:
    """Modelo superconfiante: verdade ~[0.5,0.3,0.2], saída ~[0.8,0.15,0.05]."""
    rng = np.random.default_rng(seed)
    true = np.array([0.50, 0.30, 0.20])
    sharp = np.array([0.80, 0.15, 0.05])
    y = rng.choice([0, 1, 2], size=rows, p=true)
    probabilities = np.tile(sharp, (rows, 1))
    return probabilities, y


def test_probability_calibrator_rejects_invalid_probabilities():
    with pytest.raises(CalibrationError):
        ProbabilityCalibrator.fit(np.array([[0.7, 0.3, 0.1]] * 40), np.zeros(40))
    with pytest.raises(CalibrationError):
        ProbabilityCalibrator.fit(np.array([[0.7, 0.4, 0.0]] * 40), np.zeros(40))
    with pytest.raises(CalibrationError):
        ProbabilityCalibrator.fit(np.full((10, 3), 1 / 3), np.zeros(10))


def test_temperature_reduces_brier_on_held_out_overconfident_data():
    probabilities, targets = _overconfident_sample()
    train = slice(0, 1600)
    test = slice(1600, None)
    calibrator = ProbabilityCalibrator.fit(probabilities[train], targets[train], method="temperature")
    calibrated = calibrator.predict_proba(probabilities[test])
    assert calibrator.temperature is not None
    assert calibrator.temperature > 1.0
    assert calibrated.shape == probabilities[test].shape
    assert np.allclose(calibrated.sum(axis=1), 1.0)
    assert calibrator.metadata["brier_improvement"] > 0.0
    from learning.model_validation import probability_metrics

    raw = probability_metrics(targets[test], probabilities[test])
    adjusted = probability_metrics(targets[test], calibrated)
    assert adjusted["brier_score"] < raw["brier_score"]
    assert adjusted["ece"] <= raw["ece"]


def test_isotonic_outputs_normalized_probabilities():
    probabilities, targets = _overconfident_sample(seed=11)
    calibrator = ProbabilityCalibrator.fit(
        probabilities[:1800], targets[:1800], method="isotonic"
    )
    calibrated = calibrator.predict_proba(probabilities[1800:])
    assert calibrated.shape == probabilities[1800:].shape
    assert np.isfinite(calibrated).all()
    assert np.all(calibrated >= 0.0)
    assert np.allclose(calibrated.sum(axis=1), 1.0, atol=1e-6)


def test_method_selection_does_not_use_test_labels():
    probabilities, targets = _overconfident_sample(seed=23)
    validation = slice(0, 1800)
    test = slice(1800, None)
    first = compare_calibration_methods(
        probabilities[validation], targets[validation], probabilities[test], targets[test]
    )
    flipped = targets.copy()
    flipped[test] = 0
    second = compare_calibration_methods(
        probabilities[validation], targets[validation], probabilities[test], flipped[test]
    )
    assert first["selected_method"] == second["selected_method"]
    assert first["selection_rule"].startswith("menor Brier na validação")


def test_calibration_artifact_roundtrip_and_hash(tmp_path: Path):
    probabilities, targets = _overconfident_sample(seed=31)
    calibrator = ProbabilityCalibrator.fit(
        probabilities[:1800], targets[:1800], method="temperature"
    )
    path = tmp_path / "calibration.json"
    first_hash = calibrator.save(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "b12_calibration_v1"
    assert payload["method"] == "temperature"
    loaded = ProbabilityCalibrator.load(path)
    second_hash = loaded.save(tmp_path / "calibration-2.json")
    assert first_hash == second_hash
    assert np.allclose(
        calibrator.predict_proba(probabilities[1800:]),
        loaded.predict_proba(probabilities[1800:]),
    )


def test_calibration_requires_minimum_validation_rows():
    with pytest.raises(CalibrationError):
        ProbabilityCalibrator.fit(np.full((29, 3), 1 / 3), np.zeros(29), method="temperature")


def test_b12_split_has_purge_embargo_and_no_overlap():
    index = pd.date_range("2024-01-01", periods=1000, freq="h", tz="UTC")
    features = pd.DataFrame(
        np.random.default_rng(2).normal(size=(1000, len(MODEL_FEATURE_COLUMNS))),
        index=index,
        columns=MODEL_FEATURE_COLUMNS,
    )
    labels = pd.Series(np.tile([0, 1, 2], 334)[:1000], index=index)
    forward = pd.Series(0.001, index=index)
    split = _split(
        features,
        labels,
        forward,
        train_fraction=0.60,
        validation_fraction=0.20,
        horizon=3,
    )
    train = split["indices"]["train"]
    validation = split["indices"]["validation"]
    test = split["indices"]["test"]
    assert train[1] + split["purge_gap_rows"] <= validation[0]
    assert validation[1] + split["embargo_rows"] <= test[0]
    assert set(range(*train)).isdisjoint(range(*validation))
    assert set(range(*validation)).isdisjoint(range(*test))
    assert split["rows"] == {
        "train": train[1] - train[0],
        "validation": validation[1] - validation[0],
        "test": test[1] - test[0],
    }


def test_ensemble_training_is_deterministic_with_same_seed(tmp_path: Path):
    rng = np.random.default_rng(5)
    features = pd.DataFrame(
        rng.normal(size=(360, len(MODEL_FEATURE_COLUMNS))),
        columns=MODEL_FEATURE_COLUMNS,
    )
    labels = pd.Series(np.tile([0, 1, 2], 120))
    first = EnsembleModel(tmp_path / "first", random_state=42)
    second = EnsembleModel(tmp_path / "second", random_state=42)
    first.train(features, labels)
    second.train(features, labels)
    assert np.array_equal(
        first.predict_proba(features.iloc[:30]),
        second.predict_proba(features.iloc[:30]),
    )


def test_calibrated_ensemble_wrapper_uses_calibrator(tmp_path: Path):
    rng = np.random.default_rng(9)
    features = pd.DataFrame(
        rng.normal(size=(360, len(MODEL_FEATURE_COLUMNS))),
        columns=MODEL_FEATURE_COLUMNS,
    )
    labels = pd.Series(np.tile([0, 1, 2], 120))
    base = EnsembleModel(tmp_path / "base", random_state=42)
    base.train(features, labels)
    calibrator = ProbabilityCalibrator.fit(
        base.predict_proba(features.iloc[:180]),
        labels.iloc[:180].to_numpy(),
        method="temperature",
    )
    wrapped = CalibratedEnsembleModel(base, calibrator)
    expected = calibrator.predict_proba(base.predict_proba(features.iloc[180:]))
    assert np.allclose(wrapped.predict_proba(features.iloc[180:]), expected)
    action, confidence = wrapped.predict(features.iloc[180:181])
    assert action in {"buy", "sell", "hold"}
    assert 0.0 <= confidence <= 1.0
