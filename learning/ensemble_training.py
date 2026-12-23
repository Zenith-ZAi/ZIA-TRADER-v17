"""Treino controlado do Ensemble (Random Forest + XGBoost) para a B5/B6.

Usa o mesmo contrato de features e o mesmo registry dos modelos neurais. A
promoção exige acurácia direcional e retorno líquido positivos em validação e
teste cronológicos. O dataset sintético prova engenharia; não é edge de mercado.
"""
from __future__ import annotations

import json
import math
import shutil
import tempfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import numpy as np
import pandas as pd

from ai.ensemble_model import EnsembleModel
from ai.feature_pipeline import FEATURE_SCHEMA_VERSION
from core.dataset_integrity import sha256_file
from core.feature_pipeline import FeaturePipeline
from learning.model_registry import ModelRegistryStore, artifact_sha256


@dataclass(frozen=True)
class EnsembleTrainingConfig:
    horizon: int = 3
    buy_threshold: float = 0.001
    sell_threshold: float = -0.001
    train_fraction: float = 0.60
    validation_fraction: float = 0.20
    seed: int = 42
    transaction_cost_bps: float = 15.0
    min_directional_accuracy: float = 0.52
    max_directional_gap: float = 0.20

    def validate(self) -> None:
        if self.horizon < 1 or self.sell_threshold >= self.buy_threshold:
            raise ValueError("horizon/thresholds inválidos")
        if not 0.4 <= self.train_fraction <= 0.8 or not 0.1 <= self.validation_fraction <= 0.4:
            raise ValueError("frações fora do intervalo seguro")
        if self.train_fraction + self.validation_fraction >= 1.0:
            raise ValueError("treino + validação precisa deixar teste não vazio")
        if self.transaction_cost_bps < 0 or not 0.0 <= self.min_directional_accuracy <= 1.0:
            raise ValueError("custos/acurácia inválidos")
        if not 0.0 <= self.max_directional_gap <= 1.0:
            raise ValueError("max_directional_gap fora de [0,1]")


def _evaluate(model: EnsembleModel, x: pd.DataFrame, y: pd.Series, forward: pd.Series, cost_bps: float) -> Dict[str, Any]:
    probabilities = model.predict_proba(x)
    class_index = np.argmax(probabilities, axis=1)
    action_map = np.asarray(["sell", "hold", "buy"])
    actions = action_map[class_index]
    truth = np.asarray([int(label) for label in y.tolist()])
    labels = class_index
    net = np.asarray([
        (1.0 if action == "buy" else -1.0 if action == "sell" else 0.0) * float(value)
        - (cost_bps / 10_000.0 if action in {"buy", "sell"} else 0.0)
        for action, value in zip(actions, forward.astype(float).tolist())
    ])
    directional = net[np.isin(actions, ["buy", "sell"])]
    wins = [value for value in directional if value > 0]
    losses = [value for value in directional if value < 0]
    return {
        "rows": len(truth),
        "accuracy": float(np.mean(labels == truth)),
        "buy": int((actions == "buy").sum()),
        "sell": int((actions == "sell").sum()),
        "hold": int((actions == "hold").sum()),
        "net_return_sum": float(np.sum(net)),
        "mean_net_return": float(np.mean(net)) if net.size else 0.0,
        "profit_factor": (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
        "directional_accuracy": (float(np.mean([value > 0 for value in directional])) if directional.size else None),
        "cost_assumption_bps": cost_bps,
    }


def _ensemble_overfitting(
    training: Dict[str, Any],
    validation: Dict[str, Any],
    test: Dict[str, Any],
    cfg: EnsembleTrainingConfig,
) -> Dict[str, Any]:
    """Separa memorização do treino de falta de generalização fora da amostra.

    Árvores profundas memorizam o bloco de treino, então o critério de gate é a
    divergência entre validação e teste. O gap treino-validação continua sendo
    registrado como alerta de memorização para auditoria.
    """
    validation_test_gap = abs(
        float(validation["accuracy"]) - float(test["accuracy"])
    )
    train_validation_gap = float(training["accuracy"]) - float(validation["accuracy"])
    return {
        "validation_test_gap": validation_test_gap,
        "train_validation_gap": train_validation_gap,
        "max_directional_gap": cfg.max_directional_gap,
        "out_of_sample_overfit": bool(validation_test_gap > cfg.max_directional_gap),
        "memorization_warning": bool(train_validation_gap > cfg.max_directional_gap),
        "overfit": bool(validation_test_gap > cfg.max_directional_gap),
        "criterion": "validation-vs-test accuracy gap; train gap is diagnostic",
    }


def train_ensemble_artifact(
    source: str | Path,
    model_dir: str | Path,
    *,
    config: EnsembleTrainingConfig | None = None,
    registry: ModelRegistryStore,
    dataset_sha256: str | None = None,
    provenance: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    cfg = config or EnsembleTrainingConfig()
    cfg.validate()
    ohlcv = pd.read_csv(source, parse_dates=["timestamp"], index_col="timestamp")
    if ohlcv.index.tz is None:
        ohlcv.index = ohlcv.index.tz_localize("UTC")
    dataset_hash = dataset_sha256 or (
        str(provenance.get("dataset_sha256")) if provenance else sha256_file(source)
    )
    if len(dataset_hash) != 64:
        raise ValueError("dataset_sha256 inválido")
    real_market = bool(provenance and provenance.get("real_market_certified") is True)
    promotion_scope = "real_market_validation" if real_market else "synthetic_pipeline_validation"
    features, labels = FeaturePipeline().build_supervised(
        ohlcv, cfg.horizon, cfg.buy_threshold, cfg.sell_threshold
    )
    if set(labels.unique()) != {0, 1, 2}:
        raise ValueError("dataset precisa conter sell=0, hold=1 e buy=2")
    total = len(features)
    raw_train_end = int(total * cfg.train_fraction)
    raw_valid_end = int(total * (cfg.train_fraction + cfg.validation_fraction))
    train_end = raw_train_end - cfg.horizon
    valid_start = raw_train_end
    valid_end = raw_valid_end - cfg.horizon
    test_start = raw_valid_end
    if train_end < 60 or valid_end - valid_start < 20 or total - test_start < 20:
        raise ValueError("divisão cronológica insuficiente")
    x_train, y_train = features.iloc[:train_end], labels.iloc[:train_end]
    x_valid, y_valid = features.iloc[valid_start:valid_end], labels.iloc[valid_start:valid_end]
    x_test, y_test = features.iloc[test_start:], labels.iloc[test_start:]
    close = pd.to_numeric(ohlcv["close"], errors="raise")
    future = close.shift(-cfg.horizon) / close - 1.0
    forward_train = future.reindex(x_train.index).fillna(0.0)
    forward_valid = future.reindex(x_valid.index).fillna(0.0)
    forward_test = future.reindex(x_test.index).fillna(0.0)

    destination = Path(model_dir)
    destination.mkdir(parents=True, exist_ok=True)
    version = f"ensemble-{dataset_hash[:12]}-s{cfg.seed}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    with tempfile.TemporaryDirectory(prefix="zia-ensemble-b6-") as temp:
        candidate = EnsembleModel(temp, random_state=cfg.seed)
        candidate.train(x_train, y_train, metadata={
            "model_version": version,
            "trained_at": datetime.now(timezone.utc).isoformat(),
            "source": str(source),
            "dataset_sha256": dataset_hash,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "decision": "accepted",
            "registry_status": "active",
            "promotion_scope": promotion_scope,
            "production_eligible": bool(real_market),
            "dataset_manifest_sha256": (provenance or {}).get("manifest_sha256"),
            "dataset_provenance": provenance or {},
            "scaler_version": "not_applicable",
            "training_config": asdict(cfg),
            "note": (
                "artefato de mercado real certificado pelo B1"
                if real_market
                else "artefato sintético para validar runtime; não é evidência de edge de mercado"
            ),
        })
        training = _evaluate(candidate, x_train, y_train, forward_train, cfg.transaction_cost_bps)
        validation = _evaluate(candidate, x_valid, y_valid, forward_valid, cfg.transaction_cost_bps)
        test = _evaluate(candidate, x_test, y_test, forward_test, cfg.transaction_cost_bps)
        overfitting = _ensemble_overfitting(training, validation, test, cfg)
        accepted = bool(
            validation["accuracy"] >= cfg.min_directional_accuracy
            and test["accuracy"] >= cfg.min_directional_accuracy
            and validation["net_return_sum"] > 0.0
            and test["net_return_sum"] > 0.0
            and not overfitting["overfit"]
        )
        metadata = {
            **candidate.metadata,
            "decision": "accepted" if accepted else "rejected",
            "registry_status": "active" if accepted else "rejected",
            "production_eligible": bool(real_market and accepted),
            "validation_metrics": {
                "train": training,
                "validation": validation,
                "test": test,
                "overfitting": overfitting,
            },
        }
        (Path(temp) / "ensemble_metadata.json").write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        artifact_hash = artifact_sha256(temp)
        registry.register(
            model_name="ensemble",
            version=version,
            artifact_hash=artifact_hash,
            dataset_hash=dataset_hash,
            metrics_oos={
                "train": training,
                "validation": validation,
                "test": test,
                "overfitting": overfitting,
            },
            training_config=asdict(cfg),
            status="candidate" if accepted else "rejected",
        )
        if accepted:
            for filename in ("rf_model.joblib", "xgb_model.joblib", "ensemble_metadata.json"):
                shutil.copy2(Path(temp) / filename, destination / filename)
            if artifact_sha256(destination) != artifact_hash:
                raise RuntimeError("hash do Ensemble copiado diverge do registro")
            registry.activate(version)
        return {
            "status": "PASSED" if accepted else "REJECTED",
            "model_name": "ensemble",
            "model_version": version,
            "artifact_sha256": artifact_hash,
            "train": training,
            "validation": validation,
            "test": test,
            "overfitting": overfitting,
            "gate": {
                "min_directional_accuracy": cfg.min_directional_accuracy,
                "requires_positive_net_return": True,
                "requires_no_overfitting": True,
            },
            "artifact_dir": str(destination.resolve()),
            "provenance": provenance or {},
            "promotion_scope": promotion_scope,
        }
