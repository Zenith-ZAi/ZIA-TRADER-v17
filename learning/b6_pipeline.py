"""Orquestração B6: três pipelines, staging e promoção somente se todos passarem.

O treino real nunca sobrescreve o runtime por acidente. Os candidatos são
gravados em um diretório de staging e registrados em um registry de staging; a
promoção para `models/` e para o registry principal é uma operação separada,
com backup e restauração se qualquer etapa falhar.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from learning.dataset_provenance import DatasetProvenance, load_b1_dataset
from learning.ensemble_training import EnsembleTrainingConfig, train_ensemble_artifact
from learning.model_registry import ModelRegistryStore, artifact_sha256
from learning.neural_training import NeuralTrainingConfig, train_neural_models

NEURAL_FILES = ("transformer.pt", "transformer.pt.metadata.json", "lstm.pt", "lstm.pt.metadata.json")
ENSEMBLE_FILES = ("rf_model.joblib", "xgb_model.joblib", "ensemble_metadata.json")
MODEL_NAMES = ("transformer", "lstm", "ensemble")


@dataclass(frozen=True)
class B6TrainingConfig:
    symbol: str
    timeframe: str = "1h"
    neural: NeuralTrainingConfig = NeuralTrainingConfig()
    ensemble: EnsembleTrainingConfig = EnsembleTrainingConfig()


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_b6_training(
    dataset_path: str | Path,
    manifest_path: str | Path,
    candidate_dir: str | Path,
    registry: ModelRegistryStore,
    *,
    config: B6TrainingConfig,
) -> dict[str, Any]:
    """Treina os três modelos em staging; não promove nada ao runtime."""
    frame, provenance = load_b1_dataset(
        dataset_path, manifest_path, config.symbol, min_coverage=0.995
    )
    if provenance.timeframe != config.timeframe:
        raise ValueError(f"timeframe do dataset {provenance.timeframe} != {config.timeframe}")
    candidate = Path(candidate_dir)
    candidate.mkdir(parents=True, exist_ok=True)
    provenance_dict = provenance.to_dict()
    neural = train_neural_models(
        dataset_path,
        candidate,
        config=config.neural,
        registry=registry,
        dataset_sha256=provenance.dataset_sha256,
        provenance=provenance_dict,
    )
    ensemble = train_ensemble_artifact(
        dataset_path,
        candidate,
        config=config.ensemble,
        registry=registry,
        dataset_sha256=provenance.dataset_sha256,
        provenance=provenance_dict,
    )
    all_passed = bool(
        neural.get("all_promoted") is True
        and ensemble.get("status") == "PASSED"
        and all((candidate / name).is_file() for name in NEURAL_FILES + ENSEMBLE_FILES)
    )
    return {
        "status": "PASSED" if all_passed else "PARTIALLY_COMPLETED",
        "symbol": config.symbol,
        "dataset": provenance_dict,
        "rows": len(frame),
        "candidate_dir": str(candidate.resolve()),
        "neural": neural,
        "ensemble": ensemble,
        "all_passed": all_passed,
        "note": (
            "candidatos reais aprovados; promoção explícita ainda é necessária"
            if all_passed
            else "ao menos um modelo não passou; nada deve ser promovido"
        ),
    }


def _backup_files(target: Path, names: tuple[str, ...], backup: Path) -> None:
    backup.mkdir(parents=True, exist_ok=True)
    for name in names:
        source = target / name
        if source.is_file():
            shutil.copy2(source, backup / name)


def _restore_files(target: Path, names: tuple[str, ...], backup: Path) -> None:
    for name in names:
        source = backup / name
        if source.is_file():
            shutil.copy2(source, target / name)
        else:
            (target / name).unlink(missing_ok=True)


def promote_b6_candidate(
    candidate_dir: str | Path,
    target_dir: str | Path,
    candidate_registry: ModelRegistryStore,
    target_registry: ModelRegistryStore,
    report: dict[str, Any],
) -> dict[str, Any]:
    """Promove os três artefatos somente quando o relatório está PASSED.

    A cópia acontece antes da ativação. Se registrar ou ativar qualquer modelo
    falhar, os arquivos anteriores do runtime são restaurados.
    """
    if report.get("status") != "PASSED" or report.get("all_passed") is not True:
        raise ValueError("promoção recusada: candidato B6 não passou nos três pipelines")
    source = Path(candidate_dir)
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    required = NEURAL_FILES + ENSEMBLE_FILES
    missing = [name for name in required if not (source / name).is_file()]
    if missing:
        raise FileNotFoundError(f"artefatos B6 ausentes: {missing}")

    neural_models = report["neural"]["models"]
    ensemble = report["ensemble"]
    if ensemble.get("status") != "PASSED":
        raise ValueError("promoção recusada: Ensemble não aprovado")
    for name in ("transformer", "lstm"):
        manifest = _read_json(source / f"{name}.pt.metadata.json")
        if manifest.get("production_eligible") is not True:
            raise ValueError(f"{name} não está elegível para produção")
        if manifest.get("model_version") != neural_models[name]["model_version"]:
            raise ValueError(f"versão de {name} diverge do relatório")
    ensemble_meta = _read_json(source / "ensemble_metadata.json")
    if ensemble_meta.get("production_eligible") is not True:
        raise ValueError("Ensemble não está elegível para produção")
    if ensemble_meta.get("model_version") != ensemble["model_version"]:
        raise ValueError("versão do Ensemble diverge do relatório")

    versions: dict[str, str] = {}
    old_active = {name: target_registry.active_version(name) for name in MODEL_NAMES}
    registered: list[str] = []
    activated: list[tuple[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="zia-b6-promote-") as temp:
        backup = Path(temp)
        _backup_files(target, required, backup)
        try:
            for name in required:
                shutil.copy2(source / name, target / name)
            for name in ("transformer", "lstm"):
                manifest = _read_json(target / f"{name}.pt.metadata.json")
                artifact = target / f"{name}.pt"
                current_hash = hashlib.sha256(artifact.read_bytes()).hexdigest()
                if current_hash != manifest["artifact_sha256"]:
                    raise RuntimeError(f"hash copiado divergente para {name}")
                target_registry.register(
                    model_name=name,
                    version=str(manifest["model_version"]),
                    artifact_hash=current_hash,
                    dataset_hash=str(manifest["dataset_sha256"]),
                    metrics_oos=manifest.get("validation_metrics", {}),
                    training_config=manifest.get("training_config", {}),
                    status="candidate",
                )
                registered.append(str(manifest["model_version"]))

            current_ensemble_hash = artifact_sha256(target)
            target_registry.register(
                model_name="ensemble",
                version=str(ensemble["model_version"]),
                artifact_hash=current_ensemble_hash,
                dataset_hash=str(ensemble_meta["dataset_sha256"]),
                metrics_oos=ensemble_meta.get("validation_metrics", {}),
                training_config=ensemble_meta.get("training_config", {}),
                status="candidate",
            )
            registered.append(str(ensemble["model_version"]))

            for name in ("transformer", "lstm"):
                version = str(_read_json(target / f"{name}.pt.metadata.json")["model_version"])
                target_registry.activate(version)
                activated.append((name, version))
                versions[name] = version
            ensemble_version = str(ensemble["model_version"])
            target_registry.activate(ensemble_version)
            activated.append(("ensemble", ensemble_version))
            versions["ensemble"] = ensemble_version
            for name, version in activated:
                if not target_registry.verify_active_artifact(name, version, (
                    hashlib.sha256((target / f"{name}.pt").read_bytes()).hexdigest()
                    if name != "ensemble" else artifact_sha256(target)
                )):
                    raise RuntimeError(f"{name} não ficou ativo no registry principal")
        except Exception:
            for name, version in reversed(activated):
                try:
                    target_registry.mark_rollback(version, old_active.get(name))
                except Exception:
                    pass
            for version in registered:
                if version not in {item[1] for item in activated}:
                    try:
                        target_registry.set_status(version, "rejected")
                    except Exception:
                        pass
            _restore_files(target, required, backup)
            raise
    return {
        "status": "PROMOTED",
        "versions": versions,
        "target_dir": str(target.resolve()),
        "promoted_at": datetime.now(timezone.utc).isoformat(),
    }
