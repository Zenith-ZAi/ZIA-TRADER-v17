"""B14: verifica artefatos antes da inferência; não promove modelos."""
from __future__ import annotations
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import torch

from ai.feature_pipeline import FEATURE_SCHEMA_VERSION, MODEL_FEATURE_COLUMNS
from ai.price_lstm_model import PriceLSTMModel
from ai.price_transformer_model import PriceTransformerModel
from learning.calibration import ProbabilityCalibrator
from learning.model_registry import artifact_sha256

STATUSES = {"READY_FOR_SANDBOX_INFERENCE", "PARTIAL", "BLOCKED", "INVALID_ARTIFACT", "SCHEMA_MISMATCH", "PENDING_VPS_TRAINING", "PRODUCTION_BLOCKED"}


class PreflightError(ValueError):
    pass


def file_sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def calibrator_sha256(path):
    d = json.loads(Path(path).read_text())
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False).encode()).hexdigest()


def neural_scaler_sha256(metadata):
    values = {k: metadata[k] for k in ("feature_mean", "feature_std", "target_mean", "target_scale")}
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class ModelPreflight:
    """Lê somente metadados quando há incompatibilidade; nunca gera modelos."""
    def __init__(self, root):
        self.root = Path(root)

    def _envelope(self, model_id, scenario, expected, **kwargs):
        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(), "code_version": "working_tree",
            "dataset_id": "preflight_no_market_rows", "model_id": model_id,
            "execution_mode": "inference_only", "scenario": scenario,
            "expected": expected, "actual": kwargs.get("actual"), "result": kwargs.get("result", "BLOCKED"),
            "errors": kwargs.get("errors", []), "limitations": kwargs.get("limitations", []),
        }

    def neural(self, name):
        base = self.root / "models" / f"{name}.pt"
        metadata = {}
        try:
            metadata = json.loads(Path(str(base) + ".metadata.json").read_text())
            if not base.is_file() or not metadata:
                raise PreflightError("artifact_missing")
            if file_sha256(base) != metadata.get("artifact_sha256"):
                return self._envelope(name, "artifact_integrity", "raw_file_hash_matches", errors=["INVALID_ARTIFACT"], limitations=["No artifact executed"])
            if metadata.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
                return self._envelope(name, "schema", "feature_schema_match", errors=["SCHEMA_MISMATCH"])
            if metadata.get("input_dim") != len(MODEL_FEATURE_COLUMNS) or metadata.get("sequence_length") != metadata.get("training_config", {}).get("seq_len"):
                return self._envelope(name, "dimensions", "input_and_sequence_match", errors=["SCHEMA_MISMATCH"])
            config = metadata["training_config"]
            if name == "transformer":
                model = PriceTransformerModel(config["input_dim"], config["transformer_d_model"], config["transformer_nhead"], config["transformer_layers"])
            else:
                model = PriceLSTMModel(config["input_dim"], config["lstm_hidden_dim"], config["lstm_layers"], config["lstm_output_dim"])
            state = torch.load(base, map_location="cpu", weights_only=True)
            incompatible = model.load_state_dict(state, strict=True)
            if incompatible.missing_keys or incompatible.unexpected_keys:
                raise PreflightError("state_dict_mismatch")
            mean = np.asarray(metadata["feature_mean"], dtype=np.float32)
            std = np.asarray(metadata["feature_std"], dtype=np.float32)
            if mean.shape != (len(MODEL_FEATURE_COLUMNS),) or std.shape != mean.shape or not np.isfinite(mean).all() or not np.isfinite(std).all() or (std <= 0).any():
                raise PreflightError("invalid_scaler")
            scaler = {"feature_mean": mean, "feature_std": std, "target_mean": metadata["target_mean"], "target_scale": metadata["target_scale"]}
            from learning.neural_training import predict_neural_return
            x = np.zeros((config["seq_len"], config["input_dim"]), dtype=np.float32)
            with torch.no_grad():
                normalized = (x - mean) / std
                if name == "transformer":
                    raw = model(torch.from_numpy(normalized).unsqueeze(1))
                    output_shape = list(raw.shape)
                else:
                    raw = model(torch.from_numpy(normalized).unsqueeze(0))
                    output_shape = list(raw.shape)
            prediction = predict_neural_return(model, name, x, scaler)
            prediction_repeat = predict_neural_return(model, name, x, scaler)
            if not math.isfinite(prediction) or prediction != prediction_repeat:
                raise PreflightError("invalid_or_nondeterministic_output")
            # B6 equivalence intentionally preserves native sequence-first output
            # (seq_len, batch, scalar); inference selects the last causal token.
            if name == "transformer" and output_shape != [config["seq_len"], 1, 1]:
                raise PreflightError("output_shape_mismatch")
            return self._envelope(name, "valid_contract", "load/schema/state/inference_valid; output_scalar_return", actual={"artifact_sha256": metadata["artifact_sha256"], "dataset_sha256": metadata.get("dataset_sha256"), "model_version": metadata["model_version"], "input_dimensions": config["input_dim"], "output_dimensions": output_shape, "prediction": prediction, "deterministic_repeat": prediction == prediction_repeat, "confidence_range": "not_probability", "model_class": "synthetic_price_return_regression", "calibration_available": False, "production_eligible": False}, result="PENDING_VPS_TRAINING", limitations=["Scalar return is not calibrated three-class BUY/SELL/HOLD probability.", "Neural flags disabled; no trading authorization.", "PRODUCTION_BLOCKED"])
        except Exception as exc:
            code = "INVALID_ARTIFACT" if "invalid" in str(exc) or "state_dict" in str(exc) else "SCHEMA_MISMATCH" if "schema" in str(exc) or "scaler" in str(exc) or "shape" in str(exc) else "BLOCKED"
            return self._envelope(name, "safe_failure", "reject_invalid_artifact", errors=[code, str(exc)], actual={"model_version": metadata.get("model_version"), "production_eligible": False}, result="PRODUCTION_BLOCKED")

    def ensemble(self, directory, calibration_path=None, candidate_card=None):
        directory = Path(directory)
        actual = {"production_eligible": False, "model_class": "three_class_probability_candidate"}
        try:
            metadata = json.loads((directory / "ensemble_metadata.json").read_text())
            if metadata.get("feature_columns") != MODEL_FEATURE_COLUMNS or metadata.get("classes") != {"sell": 0, "hold": 1, "buy": 2} or metadata.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
                raise PreflightError("SCHEMA_MISMATCH: feature_columns/classes/schema")
            if metadata.get("production_eligible") is not False:
                raise PreflightError("SCHEMA_MISMATCH: production_eligible_must_remain_false")
            current_hash = artifact_sha256(directory)
            actual.update(model_version=metadata.get("model_version"), artifact_sha256=current_hash, dataset_sha256=metadata.get("dataset_sha256"))
            if candidate_card:
                card = json.loads(Path(candidate_card).read_text())
                if card.get("artifact_sha256") != current_hash or card.get("model_version") != metadata["model_version"]:
                    raise PreflightError("INVALID_ARTIFACT: model_card_hash_or_version_mismatch")
                if card.get("dataset", {}).get("dataset_sha256") != metadata.get("dataset_sha256"):
                    raise PreflightError("SCHEMA_MISMATCH: dataset_hash_mismatch")
            if calibration_path is None:
                return self._envelope("ensemble", "missing_calibration", "calibration_required", actual=actual, errors=["PENDING_VPS_TRAINING"], result="PENDING_VPS_TRAINING")
            expected_hash = metadata.get("b12_calibration", {}).get("calibration_sha256")
            current_calibrator_hash = calibrator_sha256(calibration_path)
            actual["calibration_sha256"] = current_calibrator_hash
            if expected_hash != current_calibrator_hash:
                raise PreflightError("INVALID_ARTIFACT: calibration_hash_mismatch")
            calibrator = ProbabilityCalibrator.load(calibration_path)
            calibration_metadata = calibrator.metadata
            config = metadata.get("training_config", {})
            if calibration_metadata.get("seed") != config.get("seed") or calibration_metadata.get("horizon") != config.get("horizon"):
                raise PreflightError("SCHEMA_MISMATCH: calibration_seed_or_horizon_mismatch")
            provider = metadata.get("dataset_provenance", {})
            if calibration_metadata.get("symbol") != provider.get("symbol"):
                raise PreflightError("SCHEMA_MISMATCH: calibration_symbol_mismatch")
            from ai.ensemble_model import EnsembleModel
            model = EnsembleModel(directory, require_active_registry=False)
            if not model.is_trained:
                raise PreflightError("INVALID_ARTIFACT: " + str(model.load_error))
            raw = model.predict_proba(pd.DataFrame(np.zeros((2, len(MODEL_FEATURE_COLUMNS))), columns=MODEL_FEATURE_COLUMNS))
            calibrated = calibrator.predict_proba(raw)
            if raw.shape != (2, 3) or calibrated.shape != (2, 3) or not np.isfinite(calibrated).all() or (calibrated < 0).any() or (calibrated > 1).any() or not np.allclose(calibrated.sum(axis=1), 1.0, atol=1e-6):
                raise PreflightError("INVALID_ARTIFACT: invalid_probability_distribution")
            actual.update(calibration_method=calibrator.method, input_dimensions=len(MODEL_FEATURE_COLUMNS), output_dimensions=[2, 3], confidence_min=float(calibrated.min()), confidence_max=float(calibrated.max()), prediction_valid=True, deterministic_repeat=np.array_equal(calibrated, calibrator.predict_proba(raw)))
            return self._envelope("ensemble", "candidate_probability_preflight", "schema/hash/calibrator/inference_valid; research_only", actual=actual, result="READY_FOR_SANDBOX_INFERENCE", limitations=["Synthetic active model and real research candidate are separate.", "No promotion or economic edge claim.", "PRODUCTION_BLOCKED"])
        except Exception as exc:
            code = "SCHEMA_MISMATCH" if "SCHEMA" in str(exc) or "hash" in str(exc) or "seed" in str(exc) else "INVALID_ARTIFACT"
            actual["errors"] = [str(exc)]
            return self._envelope("ensemble", "safe_failure", "reject_incompatible_candidate", actual=actual, errors=[code, str(exc)], result="PRODUCTION_BLOCKED")

    def report(self, *, include_candidates=False):
        reports = [self.neural(name) for name in ("transformer", "lstm")]
        reports.append(self.ensemble(self.root / "models"))
        if include_candidates:
            for directory in sorted((self.root / "models/b12_candidates").glob("*/*")):
                if directory.is_dir() and (directory / "ensemble_metadata.json").is_file():
                    reports.append(self.ensemble(directory, directory / "calibration.json", directory / "b12_model_card.json"))
        return {"schema_version": "b14_model_preflight_v1", "timestamp_utc": datetime.now(timezone.utc).isoformat(), "execution_mode": "inference_only", "production_eligible": False, "models": reports, "limitations": ["Neural models remain scalar synthetic regressions.", "No load/stress/soak tests.", "No VPS training or model promotion."]}
