"""Treino controlado dos modelos neurais Transformer e LSTM (B5/B6).

O pipeline é determinístico em CPU, usa apenas features causais e valida em
blocos cronológicos separados. A promoção exige acurácia direcional mínima em
validação e teste, MSE melhor que o preditor trivial e retorno líquido positivo
após custos. O artefato é registrado no ``ModelRegistry`` e só é copiado para
``model_dir`` se aprovado; caso contrário, permanece rejeitado.

Limite explícito: o dataset sintético prova o caminho de engenharia e a
reprodutibilidade, **não** edge de mercado. O manifesto marca
``production_eligible=false`` e ``promotion_scope=synthetic_pipeline_validation``.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd
import torch
from torch import nn

from ai.feature_pipeline import FEATURE_SCHEMA_VERSION
from ai.price_lstm_model import PriceLSTMModel
from ai.price_transformer_model import PriceTransformerModel
from core.dataset_integrity import sha256_file
from core.feature_pipeline import FeaturePipeline
from learning.model_registry import ModelRegistryStore, artifact_sha256


OUTPUT_CONTRACT = "future_return_v1"


@dataclass(frozen=True)
class NeuralTrainingConfig:
    seq_len: int = 30
    horizon: int = 3
    epochs: int = 12
    batch_size: int = 64
    learning_rate: float = 1e-3
    train_fraction: float = 0.60
    validation_fraction: float = 0.20
    seed: int = 42
    transaction_cost_bps: float = 15.0
    min_directional_accuracy: float = 0.52
    max_directional_gap: float = 0.20
    max_mse_ratio: float = 3.0
    input_dim: int = 10
    transformer_d_model: int = 64
    transformer_nhead: int = 4
    transformer_layers: int = 2
    lstm_hidden_dim: int = 128
    lstm_layers: int = 2
    lstm_output_dim: int = 1

    def validate(self) -> None:
        if self.seq_len < 2 or self.horizon < 1 or self.epochs < 1:
            raise ValueError("seq_len/horizon/epochs inválidos")
        if not 0.4 <= self.train_fraction <= 0.8:
            raise ValueError("train_fraction fora do intervalo seguro")
        if not 0.1 <= self.validation_fraction <= 0.4:
            raise ValueError("validation_fraction fora do intervalo seguro")
        if self.train_fraction + self.validation_fraction >= 1.0:
            raise ValueError("treino + validação precisa deixar teste não vazio")
        if not 0.0 <= self.min_directional_accuracy <= 1.0:
            raise ValueError("min_directional_accuracy fora de [0,1]")
        if self.transaction_cost_bps < 0:
            raise ValueError("transaction_cost_bps não pode ser negativo")
        if not 0.0 <= self.max_directional_gap <= 1.0:
            raise ValueError("max_directional_gap fora de [0,1]")
        if self.max_mse_ratio <= 1.0:
            raise ValueError("max_mse_ratio deve ser > 1")


def _seed_everything(seed: int) -> None:
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True, warn_only=True)
    torch.set_num_threads(1)


def _target_series(ohlcv: pd.DataFrame, horizon: int) -> pd.Series:
    close = pd.to_numeric(ohlcv["close"], errors="raise").astype(float)
    return close.shift(-horizon) / close - 1.0


def _build_sequences(features: pd.DataFrame, target: pd.Series, seq_len: int) -> Tuple[np.ndarray, np.ndarray, pd.Index]:
    aligned = features.join(target.rename("__target__"), how="inner").dropna()
    aligned = aligned[np.isfinite(aligned.to_numpy(dtype=float)).all(axis=1)]
    values = aligned[features.columns].to_numpy(dtype=np.float32)
    labels = aligned["__target__"].to_numpy(dtype=np.float32)
    if len(aligned) <= seq_len:
        raise ValueError("amostras insuficientes para montar sequências")
    xs, ys, ends = [], [], []
    for end in range(seq_len - 1, len(aligned)):
        xs.append(values[end - seq_len + 1:end + 1])
        ys.append(labels[end])
        ends.append(aligned.index[end])
    return np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.float32), pd.Index(ends)


def _split(total: int, config: NeuralTrainingConfig) -> Tuple[slice, slice, slice]:
    """Split cronológico com purge nas duas fronteiras.

    O alvo de um exemplo termina em ``t + horizon``. Remover as últimas
    ``horizon`` amostras de treino e validação impede que o label de um bloco
    invada o bloco seguinte.
    """
    raw_train_end = int(total * config.train_fraction)
    raw_valid_end = int(total * (config.train_fraction + config.validation_fraction))
    train_end = raw_train_end - config.horizon
    valid_start = raw_train_end
    valid_end = raw_valid_end - config.horizon
    test_start = raw_valid_end
    if train_end < 50 or valid_end - valid_start < 20 or total - test_start < 20:
        raise ValueError("divisão cronológica insuficiente para treino neural")
    return slice(0, train_end), slice(valid_start, valid_end), slice(test_start, total)


def _forward(model: nn.Module, name: str, batch: torch.Tensor) -> torch.Tensor:
    if name == "transformer":
        # Contrato público: (seq_len, batch, input_dim) -> (seq_len, batch, 1)
        output = model(batch.transpose(0, 1))
        return output[-1, :, 0]
    return model(batch).reshape(-1)


def _fit(model: nn.Module, name: str, x: np.ndarray, y: np.ndarray, config: NeuralTrainingConfig) -> None:
    optimizer = torch.optim.Adam(model.parameters(), lr=config.learning_rate)
    loss_fn = nn.MSELoss()
    generator = torch.Generator().manual_seed(config.seed)
    x_tensor = torch.from_numpy(x)
    y_tensor = torch.from_numpy(y)
    model.train()
    for _ in range(config.epochs):
        order = torch.randperm(len(x_tensor), generator=generator)
        for start in range(0, len(order), config.batch_size):
            index = order[start:start + config.batch_size]
            optimizer.zero_grad()
            loss = loss_fn(_forward(model, name, x_tensor[index]), y_tensor[index])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()
    model.eval()


def _metrics(
    model: nn.Module,
    name: str,
    x: np.ndarray,
    y: np.ndarray,
    config: NeuralTrainingConfig,
    target_mean: float = 0.0,
    target_scale: float = 1.0,
) -> Dict[str, Any]:
    with torch.no_grad():
        predictions = _forward(model, name, torch.from_numpy(x)).numpy().astype(float)
    predictions = predictions * target_scale + target_mean
    truth = y.astype(float) * target_scale + target_mean
    mse = float(np.mean((predictions - truth) ** 2))
    baseline_mse = float(np.mean(truth ** 2))
    sign_accuracy = float(np.mean(np.sign(predictions) == np.sign(truth)))
    active = np.abs(predictions) >= 0.0005
    positions = np.sign(predictions) * active.astype(float)
    cost = config.transaction_cost_bps / 10_000.0
    net = positions * truth - np.abs(positions) * cost
    directional = net[active]
    sharpe = 0.0
    if directional.size > 1 and float(directional.std(ddof=1)) > 0:
        sharpe = float(directional.mean() / directional.std(ddof=1) * math.sqrt(24.0 * 365.0))
    return {
        "rows": int(len(truth)),
        "mse": mse,
        "baseline_mse_zero": baseline_mse,
        "mse_better_than_zero": bool(mse < baseline_mse),
        "directional_accuracy": sign_accuracy,
        "active_signals": int(active.sum()),
        "coverage": float(active.mean()) if len(active) else 0.0,
        "net_return_sum": float(net.sum()),
        "net_return_mean": float(net.mean()) if len(net) else 0.0,
        "sharpe_proxy": sharpe,
        "cost_assumption_bps": float(config.transaction_cost_bps),
    }


def _overfitting(
    train: Dict[str, Any],
    validation: Dict[str, Any],
    test: Dict[str, Any],
    config: NeuralTrainingConfig,
) -> Dict[str, Any]:
    """Sinaliza ajuste excessivo sem usar o teste para escolher hiperparâmetros."""
    directional_gap = float(train["directional_accuracy"]) - min(
        float(validation["directional_accuracy"]), float(test["directional_accuracy"])
    )
    mse_ratio = max(float(validation["mse"]), float(test["mse"])) / max(
        float(train["mse"]), 1e-12
    )
    overfit = bool(
        directional_gap > config.max_directional_gap or mse_ratio > config.max_mse_ratio
    )
    return {
        "directional_gap": directional_gap,
        "mse_ratio": mse_ratio,
        "max_directional_gap": config.max_directional_gap,
        "max_mse_ratio": config.max_mse_ratio,
        "overfit": overfit,
    }


def _gate(
    train: Dict[str, Any],
    validation: Dict[str, Any],
    test: Dict[str, Any],
    config: NeuralTrainingConfig,
) -> bool:
    overfitting = _overfitting(train, validation, test, config)
    return bool(
        validation["mse_better_than_zero"]
        and test["mse_better_than_zero"]
        and validation["directional_accuracy"] >= config.min_directional_accuracy
        and test["directional_accuracy"] >= config.min_directional_accuracy
        and validation["net_return_sum"] > 0.0
        and test["net_return_sum"] > 0.0
        and not overfitting["overfit"]
    )


def _build_model(name: str, config: NeuralTrainingConfig) -> nn.Module:
    if name == "transformer":
        return PriceTransformerModel(
            config.input_dim, config.transformer_d_model,
            config.transformer_nhead, config.transformer_layers,
        )
    return PriceLSTMModel(
        config.input_dim, config.lstm_hidden_dim,
        config.lstm_layers, config.lstm_output_dim,
    )


def _artifact_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scaler_sha256(
    feature_mean: np.ndarray,
    feature_std: np.ndarray,
    target_mean: float,
    target_scale: float,
) -> str:
    payload = json.dumps(
        {
            "feature_mean": [float(value) for value in feature_mean.reshape(-1)],
            "feature_std": [float(value) for value in feature_std.reshape(-1)],
            "target_mean": float(target_mean),
            "target_scale": float(target_scale),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _target_distribution(values: np.ndarray) -> Dict[str, int]:
    return {
        "positive": int((values > 0).sum()),
        "negative": int((values < 0).sum()),
        "zero": int((values == 0).sum()),
        "rows": int(len(values)),
    }


def predict_neural_return(
    model: nn.Module,
    name: str,
    features: np.ndarray,
    scaler: Dict[str, Any],
) -> float:
    """Inferência determinística com o scaler salvo no manifesto.

    ``features`` deve ter shape (seq_len, input_dim); o retorno é a variação
    prevista já na unidade original (não padronizada).
    """
    array = np.asarray(features, dtype=np.float32)
    mean = np.asarray(scaler["feature_mean"], dtype=np.float32)
    std = np.asarray(scaler["feature_std"], dtype=np.float32)
    if array.ndim != 2 or array.shape[1] != mean.shape[0] or std.shape != mean.shape:
        raise ValueError("features/scaler incompatíveis")
    normalized = (array - mean) / std
    model.eval()
    with torch.no_grad():
        if name == "transformer":
            raw = _forward(model, name, torch.from_numpy(normalized).unsqueeze(1)).reshape(-1)[0].item()
        else:
            raw = _forward(model, name, torch.from_numpy(normalized).unsqueeze(0)).item()
    return float(raw * float(scaler["target_scale"]) + float(scaler["target_mean"]))


def train_neural_models(
    source: str | Path,
    model_dir: str | Path,
    *,
    config: NeuralTrainingConfig | None = None,
    registry: ModelRegistryStore,
    dataset_sha256: str | None = None,
    provenance: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Treina e promove Transformer/LSTM somente se os gates passarem."""
    cfg = config or NeuralTrainingConfig()
    cfg.validate()
    _seed_everything(cfg.seed)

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
    features = FeaturePipeline().build_features(ohlcv).dropna()
    target = _target_series(ohlcv, cfg.horizon)
    x, y, ends = _build_sequences(features, target, cfg.seq_len)
    train_slice, valid_slice, test_slice = _split(len(x), cfg)

    # Padronização calculada somente no bloco de treino (sem vazamento).
    feature_mean = x[train_slice].mean(axis=(0, 1), keepdims=True)
    feature_std = x[train_slice].std(axis=(0, 1), keepdims=True)
    feature_std = np.where(feature_std < 1e-8, 1.0, feature_std)
    x = (x - feature_mean) / feature_std
    target_mean = float(y[train_slice].mean())
    target_std = float(y[train_slice].std())
    if not np.isfinite(target_std) or target_std < 1e-12:
        target_std = 1.0
    y_scaled = (y - target_mean) / target_std
    scaler_hash = _scaler_sha256(feature_mean, feature_std, target_mean, target_std)
    scaler_version = f"scaler-{scaler_hash[:16]}"

    destination = Path(model_dir)
    destination.mkdir(parents=True, exist_ok=True)
    results: Dict[str, Any] = {}
    promoted: list[str] = []
    rejected: list[str] = []

    with tempfile.TemporaryDirectory(prefix="zia-neural-") as temp:
        temp_dir = Path(temp)
        for name in ("transformer", "lstm"):
            model = _build_model(name, cfg)
            _fit(model, name, x[train_slice], y_scaled[train_slice], cfg)
            training = _metrics(model, name, x[train_slice], y_scaled[train_slice], cfg, target_mean, target_std)
            validation = _metrics(model, name, x[valid_slice], y_scaled[valid_slice], cfg, target_mean, target_std)
            test = _metrics(model, name, x[test_slice], y_scaled[test_slice], cfg, target_mean, target_std)
            overfitting = _overfitting(training, validation, test, cfg)
            accepted = _gate(training, validation, test, cfg)
            version = f"{name}-{dataset_hash[:12]}-s{cfg.seed}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"

            candidate_path = temp_dir / f"{name}.pt"
            torch.save(model.state_dict(), candidate_path)
            file_hash = _artifact_hash(candidate_path)
            manifest = {
                "model_name": name,
                "model_version": version,
                "artifact_sha256": file_hash,
                "dataset_sha256": dataset_hash,
                "dataset_source": str(source),
                "trained_at": datetime.now(timezone.utc).isoformat(),
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "input_dim": cfg.input_dim,
                "sequence_length": cfg.seq_len,
                "output_contract": OUTPUT_CONTRACT,
                "oos_validation_passed": bool(accepted),
                "validation_metrics": {
                    "train": training,
                    "validation": validation,
                    "test": test,
                    "overfitting": overfitting,
                },
                "training_config": asdict(cfg),
                "class_distribution": {
                    "train": _target_distribution(y[train_slice]),
                    "validation": _target_distribution(y[valid_slice]),
                    "test": _target_distribution(y[test_slice]),
                },
                "feature_mean": feature_mean.reshape(-1).tolist(),
                "feature_std": feature_std.reshape(-1).tolist(),
                "target_mean": target_mean,
                "target_scale": target_std,
                "scaler_version": scaler_version,
                "scaler_sha256": scaler_hash,
                "dataset_manifest_sha256": (provenance or {}).get("manifest_sha256"),
                "dataset_provenance": provenance or {},
                "promotion_scope": promotion_scope,
                "production_eligible": bool(real_market and accepted),
                "note": (
                    "artefato de mercado real certificado pelo B1"
                    if real_market
                    else "artefato sintético para validar runtime; não é evidência de edge de mercado"
                ),
            }

            registry.register(
                model_name=name,
                version=version,
                artifact_hash=file_hash,
                dataset_hash=dataset_hash,
                metrics_oos={
                    "train": training,
                    "validation": validation,
                    "test": test,
                    "overfitting": overfitting,
                },
                training_config=manifest["training_config"],
                status="candidate" if accepted else "rejected",
            )
            if accepted:
                shutil.copy2(candidate_path, destination / f"{name}.pt")
                if _artifact_hash(destination / f"{name}.pt") != file_hash:
                    raise RuntimeError(f"hash copiado divergente para {name}")
                (destination / f"{name}.pt.metadata.json").write_text(
                    json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
                )
                registry.activate(version)
                promoted.append(name)
            else:
                rejected.append(name)
            results[name] = {
                "decision": "promoted" if accepted else "rejected",
                "model_version": version,
                "artifact_sha256": file_hash,
                "validation": validation,
                "test": test,
                "train": training,
                "overfitting": overfitting,
                "scaler_version": scaler_version,
                "gate": {
                    "min_directional_accuracy": cfg.min_directional_accuracy,
                    "requires_positive_net_return": True,
                    "requires_mse_better_than_zero": True,
                    "requires_no_overfitting": True,
                },
            }

    return {
        "status": "PASSED" if promoted else "REJECTED",
        "dataset_sha256": dataset_hash,
        "samples": int(len(x)),
        "sequence_length": cfg.seq_len,
        "splits": {
            "train": int(train_slice.stop),
            "validation": int(valid_slice.stop - valid_slice.start),
            "test": int(test_slice.stop - test_slice.start),
        },
        "promoted": promoted,
        "rejected": rejected,
        "all_promoted": len(promoted) == 2 and not rejected,
        "models": results,
        "artifact_dir": str(destination.resolve()),
        "provenance": provenance or {},
        "promotion_scope": promotion_scope,
    }
