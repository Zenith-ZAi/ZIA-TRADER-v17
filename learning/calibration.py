"""Calibração pós-treino de probabilidades multiclasses para a B12.

O módulo implementa dois métodos sem vazamento futuro:

* ``temperature``: divide os logits por uma temperatura positiva ajustada
  somente no bloco de validação, minimizando log-loss;
* ``isotonic``: ajusta uma regressão isotônica one-vs-rest por classe na
  validação e renormaliza as três probabilidades.

O bloco de teste nunca participa do ajuste. A calibração mede probabilidade
(Brier, ECE, NLL), não garante edge econômico nem autoriza promoção para
produção. ``method="none"`` preserva as probabilidades originais e serve como
controle.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar
from sklearn.isotonic import IsotonicRegression

from learning.model_validation import probability_metrics

CALIBRATION_SCHEMA_VERSION = "b12_calibration_v1"
CALIBRATION_METHODS = ("none", "temperature", "isotonic")


class CalibrationError(ValueError):
    """Probabilidades, alvos ou configuração de calibração inválidos."""


def _validate_probabilities(probabilities: np.ndarray | list[list[float]]) -> np.ndarray:
    probs = np.asarray(probabilities, dtype=float)
    if probs.ndim != 2 or probs.shape[1] != 3 or len(probs) == 0:
        raise CalibrationError("probabilidades devem ter shape (n, 3) e n > 0")
    if not np.isfinite(probs).all():
        raise CalibrationError("probabilidades contêm valores não finitos")
    if (probs < 0.0).any() or (probs > 1.0).any():
        raise CalibrationError("probabilidades fora de [0, 1]")
    if not np.allclose(probs.sum(axis=1), 1.0, atol=1e-6):
        raise CalibrationError("probabilidades multiclasses precisam somar 1")
    return probs


def _validate_targets(targets: np.ndarray | pd.Series, rows: int) -> np.ndarray:
    y = np.asarray(targets, dtype=int).reshape(-1)
    if len(y) != rows:
        raise CalibrationError("alvos desalinhados das probabilidades")
    if not np.isin(y, [0, 1, 2]).all():
        raise CalibrationError("alvos devem pertencer a sell=0, hold=1, buy=2")
    return y


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=1, keepdims=True)
    exp = np.exp(shifted)
    total = exp.sum(axis=1, keepdims=True)
    if not np.isfinite(exp).all() or np.any(total <= 0):
        raise CalibrationError("falha numérica ao normalizar logits")
    return exp / total


def _negative_log_likelihood(y: np.ndarray, probabilities: np.ndarray, epsilon: float) -> float:
    selected = probabilities[np.arange(len(y)), y]
    return float(-np.mean(np.log(np.clip(selected, epsilon, 1.0))))


class ProbabilityCalibrator:
    """Calibrador serializável, ajustado exclusivamente em validação."""

    def __init__(
        self,
        method: str,
        *,
        temperature: float | None = None,
        isotonic: dict[str, dict[str, list[float]]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if method not in CALIBRATION_METHODS:
            raise CalibrationError(f"método inválido: {method}")
        self.method = method
        self.temperature = float(temperature) if temperature is not None else None
        self.isotonic = isotonic or {}
        self.metadata = metadata or {}

    @classmethod
    def fit(
        cls,
        probabilities: np.ndarray | list[list[float]],
        targets: np.ndarray | pd.Series,
        *,
        method: str = "temperature",
        temperature_bounds: tuple[float, float] = (0.05, 20.0),
        epsilon: float = 1e-9,
        metadata: dict[str, Any] | None = None,
    ) -> "ProbabilityCalibrator":
        """Ajusta o calibrador no bloco recebido; o caller deve passar validação."""
        probs = _validate_probabilities(probabilities)
        y = _validate_targets(targets, len(probs))
        if method not in CALIBRATION_METHODS:
            raise CalibrationError(f"método inválido: {method}")
        if len(probs) < 30:
            raise CalibrationError("calibração exige pelo menos 30 amostras de validação")
        if method == "none":
            return cls("none", metadata={**(metadata or {}), "rows": len(probs)})

        before = probability_metrics(y, probs)
        if method == "temperature":
            logits = np.log(np.clip(probs, epsilon, 1.0))
            lower, upper = float(temperature_bounds[0]), float(temperature_bounds[1])
            if not (0.0 < lower < upper and np.isfinite([lower, upper]).all()):
                raise CalibrationError("limites de temperatura inválidos")

            def objective(value: float) -> float:
                return _negative_log_likelihood(y, _softmax(logits / float(value)), epsilon)

            result = minimize_scalar(
                objective,
                bounds=(lower, upper),
                method="bounded",
                options={"xatol": 1e-5, "maxiter": 500},
            )
            temperature = float(result.x) if result.success else 1.0
            if not np.isfinite(temperature) or temperature <= 0:
                temperature = 1.0
            calibrator = cls(
                "temperature",
                temperature=temperature,
                metadata={
                    **(metadata or {}),
                    "rows": len(probs),
                    "nll_before": _negative_log_likelihood(y, probs, epsilon),
                    "nll_after": objective(temperature),
                    "optimizer_success": bool(result.success),
                },
            )
        else:
            params: dict[str, dict[str, list[float]]] = {}
            for class_index in range(3):
                binary = (y == class_index).astype(float)
                if binary.min() == binary.max():
                    # Classe ausente na validação: constante suavizada evita
                    # extrapolação e mantém o artefato serializável.
                    constant = float(np.clip(binary.mean(), 1e-6, 1.0 - 1e-6))
                    params[str(class_index)] = {"x": [0.0, 1.0], "y": [constant, constant]}
                    continue
                model = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
                model.fit(probs[:, class_index], binary)
                params[str(class_index)] = {
                    "x": [float(value) for value in model.X_thresholds_],
                    "y": [float(value) for value in model.y_thresholds_],
                }
            calibrator = cls(
                "isotonic",
                isotonic=params,
                metadata={**(metadata or {}), "rows": len(probs)},
            )

        after = probability_metrics(y, calibrator.predict_proba(probs))
        calibrator.metadata["validation_before"] = before
        calibrator.metadata["validation_after"] = after
        calibrator.metadata["brier_improvement"] = float(
            before["brier_score"] - after["brier_score"]
        )
        calibrator.metadata["ece_improvement"] = float(before["ece"] - after["ece"])
        return calibrator

    def predict_proba(self, probabilities: np.ndarray | list[list[float]]) -> np.ndarray:
        probs = _validate_probabilities(probabilities)
        if self.method == "none":
            return probs.copy()
        if self.method == "temperature":
            if self.temperature is None or not np.isfinite(self.temperature) or self.temperature <= 0:
                raise CalibrationError("temperatura ausente ou inválida")
            logits = np.log(np.clip(probs, 1e-9, 1.0))
            return _softmax(logits / self.temperature)
        if self.method == "isotonic":
            columns: list[np.ndarray] = []
            for class_index in range(3):
                params = self.isotonic.get(str(class_index))
                if not params or len(params.get("x", [])) != len(params.get("y", [])):
                    raise CalibrationError("parâmetros isotônicos ausentes ou incompatíveis")
                columns.append(
                    np.interp(probs[:, class_index], params["x"], params["y"])
                )
            calibrated = np.column_stack(columns)
            calibrated = np.clip(calibrated, 1e-9, 1.0)
            totals = calibrated.sum(axis=1, keepdims=True)
            if not np.isfinite(totals).all() or np.any(totals <= 0):
                raise CalibrationError("isotonic produziu linhas sem massa de probabilidade")
            return calibrated / totals
        raise CalibrationError(f"método inválido: {self.method}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": CALIBRATION_SCHEMA_VERSION,
            "method": self.method,
            "temperature": self.temperature,
            "isotonic": self.isotonic,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ProbabilityCalibrator":
        if payload.get("schema_version") != CALIBRATION_SCHEMA_VERSION:
            raise CalibrationError("schema de calibração incompatível")
        return cls(
            str(payload.get("method")),
            temperature=payload.get("temperature"),
            isotonic=payload.get("isotonic"),
            metadata=payload.get("metadata") or {},
        )

    def save(self, path: str | Path) -> str:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(
            self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        )
        destination.write_text(serialized + "\n", encoding="utf-8")
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @classmethod
    def load(cls, path: str | Path) -> "ProbabilityCalibrator":
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(payload)


def compare_calibration_methods(
    validation_probabilities: np.ndarray,
    validation_targets: np.ndarray | pd.Series,
    test_probabilities: np.ndarray,
    test_targets: np.ndarray | pd.Series,
    *,
    methods: tuple[str, ...] = ("none", "temperature", "isotonic"),
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compara métodos na validação e reporta o teste sem usá-lo na seleção.

    A escolha é feita pelo menor Brier de validação; o ECE é o critério de
    desempate. O teste é avaliado depois da escolha e nunca influencia o ajuste.
    """
    valid_probs = _validate_probabilities(validation_probabilities)
    valid_y = _validate_targets(validation_targets, len(valid_probs))
    test_probs = _validate_probabilities(test_probabilities)
    test_y = _validate_targets(test_targets, len(test_probs))
    if not methods:
        raise CalibrationError("informe ao menos um método")
    results: dict[str, Any] = {}
    for method in methods:
        calibrator = ProbabilityCalibrator.fit(
            valid_probs, valid_y, method=method, metadata=metadata
        )
        validation_metrics = probability_metrics(valid_y, calibrator.predict_proba(valid_probs))
        test_metrics = probability_metrics(test_y, calibrator.predict_proba(test_probs))
        results[method] = {
            "method": method,
            "calibrator": calibrator.to_dict(),
            "validation": validation_metrics,
            "test": test_metrics,
        }
    selected = min(
        methods,
        key=lambda name: (
            results[name]["validation"]["brier_score"],
            results[name]["validation"]["ece"],
        ),
    )
    baseline = results.get("none")
    selected_test = results[selected]["test"]
    return {
        "selected_method": selected,
        "selection_rule": "menor Brier na validação; ECE como desempate; teste não participa",
        "methods": results,
        "selected_test_delta": {
            "brier": float(selected_test["brier_score"] - baseline["test"]["brier_score"])
            if baseline
            else None,
            "ece": float(selected_test["ece"] - baseline["test"]["ece"])
            if baseline
            else None,
            "f1_macro": float(selected_test["f1_macro"] - baseline["test"]["f1_macro"])
            if baseline
            else None,
        },
    }
