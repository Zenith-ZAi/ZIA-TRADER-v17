"""Interface de inferência para Ensemble + calibrador B12.

O wrapper não altera o Ensemble ativo. Ele permite que um candidato calibrado
seja carregado em um diretório separado, com contrato explícito de fail-closed:
qualquer erro de calibração ou schema retorna HOLD/0.5, nunca uma ordem.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ai.ensemble_model import EnsembleModel
from learning.calibration import ProbabilityCalibrator

CALIBRATED_INFERENCE_CONTRACT_VERSION = "sell_hold_buy_calibrated_v1"


class CalibratedEnsembleModel:
    """Ensemble carregado com um calibrador pós-treino versionado."""

    def __init__(
        self,
        ensemble: EnsembleModel,
        calibrator: ProbabilityCalibrator,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not isinstance(ensemble, EnsembleModel):
            raise TypeError("ensemble deve ser um EnsembleModel")
        if not isinstance(calibrator, ProbabilityCalibrator):
            raise TypeError("calibrator deve ser um ProbabilityCalibrator")
        self.ensemble = ensemble
        self.calibrator = calibrator
        self.metadata = metadata or {}

    @classmethod
    def load(
        cls,
        model_dir: str | Path,
        calibration_path: str | Path,
        *,
        random_state: int = 42,
        metadata_path: str | Path | None = None,
    ) -> "CalibratedEnsembleModel":
        root = Path(model_dir)
        ensemble = EnsembleModel(root, random_state=random_state)
        if not ensemble.is_trained:
            raise RuntimeError(f"Ensemble indisponível para calibração: {ensemble.load_status}")
        calibrator = ProbabilityCalibrator.load(calibration_path)
        metadata: dict[str, Any] = {}
        if metadata_path is not None:
            import json

            metadata = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
        return cls(ensemble, calibrator, metadata=metadata)

    def predict_proba(self, features: pd.DataFrame) -> np.ndarray:
        raw = self.ensemble.predict_proba(features)
        calibrated = self.calibrator.predict_proba(raw)
        if (
            calibrated.shape != raw.shape
            or not np.isfinite(calibrated).all()
            or np.any(calibrated < 0.0)
            or np.any(calibrated > 1.0)
            or not np.allclose(calibrated.sum(axis=1), 1.0, atol=1e-6)
        ):
            raise ValueError("probabilidades calibradas inválidas")
        return calibrated

    def predict(self, features: pd.DataFrame) -> tuple[str, float]:
        """Retorna ação/confiança calibradas; qualquer falha vira HOLD/0.5."""
        try:
            probabilities = self.predict_proba(features)[0]
            index = int(np.argmax(probabilities))
            return EnsembleModel.ACTION_MAP[index], float(probabilities[index])
        except Exception:
            return "hold", 0.5
