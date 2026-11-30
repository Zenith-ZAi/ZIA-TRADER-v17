"""B6 — harness de treino com dataset sintético determinístico.

Cobre: gerador reprodutível e válido para o pipeline, e execução real de
`train_oos` duas vezes com a mesma seed produzindo o mesmo fingerprint, a mesma
decisão e artefatos coerentes com o gate (promovido ⇔ persistido).

Dados sintéticos não são evidência de performance; os testes verificam o
funcionamento do pipeline, não a qualidade do modelo.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

from learning.synthetic_dataset import (
    generate_synthetic_ohlcv,
    synthetic_fingerprint,
    write_synthetic_csv,
)

HARNESS = Path(__file__).resolve().parents[1] / "scripts" / "homologation" / "b6_training_harness.py"


def _load_harness():
    spec = importlib.util.spec_from_file_location("b6_training_harness", HARNESS)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_synthetic_dataset_is_deterministic_per_seed():
    first = generate_synthetic_ohlcv(rows=400, seed=7)
    second = generate_synthetic_ohlcv(rows=400, seed=7)
    other = generate_synthetic_ohlcv(rows=400, seed=8)

    pd.testing.assert_frame_equal(first, second)
    assert synthetic_fingerprint(first) == synthetic_fingerprint(second)
    assert synthetic_fingerprint(first) != synthetic_fingerprint(other)


def test_synthetic_dataset_respects_ohlcv_invariants_and_grid():
    frame = generate_synthetic_ohlcv(rows=500, seed=11, timeframe="1h")

    assert frame.index.tz is not None
    assert str(frame.index.tz) == "UTC"
    assert frame.index.is_monotonic_increasing and frame.index.is_unique
    assert (frame.index.to_series().diff().dropna() == pd.Timedelta(hours=1)).all()
    assert not frame.isna().any().any()
    assert (frame[["open", "high", "low", "close"]] > 0).all().all()
    assert (frame["high"] >= frame[["open", "close"]].max(axis=1)).all()
    assert (frame["low"] <= frame[["open", "close"]].min(axis=1)).all()
    assert (frame["volume"] > 0).all()


def test_synthetic_csv_is_accepted_by_ohlcv_validator(tmp_path):
    from ai.train_ensemble import load_ohlcv
    from core.dataset_integrity import validate_ohlcv

    path = write_synthetic_csv(tmp_path / "synthetic.csv", rows=400, seed=3)
    frame = load_ohlcv(path)
    report = validate_ohlcv(frame, require_closed=True, reject_gaps=True, min_coverage=0.95)

    assert len(frame) == 400
    assert report is not None


def test_generator_rejects_invalid_parameters():
    with pytest.raises(ValueError, match="rows"):
        generate_synthetic_ohlcv(rows=10)
    with pytest.raises(ValueError, match="seed"):
        generate_synthetic_ohlcv(rows=300, seed=-1)
    with pytest.raises(ValueError, match="base_price"):
        generate_synthetic_ohlcv(rows=300, base_price=0)


def test_harness_trains_twice_with_identical_outcome(tmp_path):
    harness = _load_harness()

    first = harness._run_once(400, 21, "1h", tmp_path, "a")
    second = harness._run_once(400, 21, "1h", tmp_path, "b")

    assert first["dataset_fingerprint"] == second["dataset_fingerprint"]
    assert first["decision"] == second["decision"]
    assert first["registry_status"] == second["registry_status"]
    assert first["metrics"]["validation"]["f1_macro"] == pytest.approx(
        second["metrics"]["validation"]["f1_macro"], abs=1e-9
    )
    # Gate coerente: artefato só existe quando promovido, e o registry concorda.
    for run in (first, second):
        assert run["gate_consistent"] is True
        assert run["artifact_persisted"] is (run["decision"] == "promoted")
        if run["decision"] == "promoted":
            assert run["artifact_sha256"]
            assert run["active_version"] == run["model_version"]
        else:
            assert run["artifact_sha256"] is None
            assert run["active_version"] is None
