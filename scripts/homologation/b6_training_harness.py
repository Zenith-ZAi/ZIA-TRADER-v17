#!/usr/bin/env python3
"""Harness de treino B6 sobre dataset sintético determinístico.

Exercita o caminho real `train_oos` (features → treino → validação → walk-forward
→ gates → registry) sem o dataset autorizado do B1. Prova reprodutibilidade:
duas execuções com a mesma seed produzem o mesmo fingerprint de dataset e as
mesmas métricas.

**Dados sintéticos não são evidência de performance de mercado.** O harness
existe para validar o pipeline e o comportamento dos gates.

Uso:
    python scripts/homologation/b6_training_harness.py \
        --rows 1500 --seed 42 --repeat 2 --json /tmp/b6.json

Saída: JSON com fingerprint, métricas, decisão e hash do artefato.
Códigos: 0 ok, 1 falha de execução/gate inconsistente, 2 configuração inválida.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from database_manager import DatabaseManager  # noqa: E402
from learning.model_registry import ModelRegistryStore, artifact_sha256  # noqa: E402
from learning.synthetic_dataset import (  # noqa: E402
    SYNTHETIC_SOURCE_TAG,
    generate_synthetic_ohlcv,
    synthetic_fingerprint,
    write_synthetic_csv,
)
from learning.training_pipeline import train_oos  # noqa: E402

_METRIC_KEYS = ("f1_macro", "precision_macro", "recall_macro")


def _metrics_block(report: dict[str, Any]) -> dict[str, Any]:
    validation = report.get("validation_metrics") or {}
    test = report.get("test_metrics") or {}
    return {
        "validation": {k: validation.get(k) for k in _METRIC_KEYS},
        "oos_sharpe_proxy": test.get("sharpe_proxy"),
        "brier": report.get("calibration_brier"),
        "ece": report.get("calibration_ece"),
    }


def _run_once(rows: int, seed: int, timeframe: str, workdir: Path, tag: str) -> dict[str, Any]:
    dataset_path = write_synthetic_csv(
        workdir / f"synthetic-{tag}.csv", rows=rows, seed=seed, timeframe=timeframe
    )
    fingerprint = synthetic_fingerprint(generate_synthetic_ohlcv(rows=rows, seed=seed, timeframe=timeframe))

    manager = DatabaseManager(f"sqlite:///{workdir / f'registry-{tag}.db'}")
    manager.create_tables()
    registry = ModelRegistryStore(manager)
    model_dir = workdir / f"models-{tag}"

    started = time.monotonic()
    report = train_oos(
        dataset_path,
        model_dir=model_dir,
        seed=seed,
        registry_store=registry,
        report_path=workdir / f"report-{tag}.md",
    )
    elapsed = round(time.monotonic() - started, 2)

    persisted = (model_dir / "ensemble_metadata.json").is_file()
    active = registry.active_version("ensemble")
    artifact = artifact_sha256(model_dir) if persisted else None
    manager.engine.dispose()

    return {
        "dataset_fingerprint": fingerprint,
        "dataset_rows": rows,
        "decision": report.get("decision"),
        "registry_status": report.get("registry_status"),
        "model_version": report.get("model_version"),
        "metrics": _metrics_block(report),
        "training_class_distribution": report.get("training_class_distribution"),
        "artifact_persisted": persisted,
        "artifact_sha256": artifact,
        "active_version": active,
        "gate_consistent": (report.get("decision") == "promoted") == persisted,
        "elapsed_seconds": elapsed,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Harness B6 de treino sintético determinístico")
    parser.add_argument("--rows", type=int, default=1500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--repeat", type=int, default=2, help="execuções para provar determinismo")
    parser.add_argument("--json", dest="json_out", default="")
    parser.add_argument("--keep", action="store_true", help="mantém o diretório de trabalho")
    args = parser.parse_args(argv)

    if args.repeat < 1:
        print(json.dumps({"status": "INVALID", "reason": "--repeat deve ser >= 1"}))
        return 2

    print(
        f"[B6] dataset SINTÉTICO rows={args.rows} seed={args.seed} timeframe={args.timeframe} "
        f"repeat={args.repeat} — não é evidência de performance",
        file=sys.stderr,
    )

    workdir = Path(tempfile.mkdtemp(prefix="zia-b6-"))
    runs: list[dict[str, Any]] = []
    try:
        for index in range(args.repeat):
            runs.append(_run_once(args.rows, args.seed, args.timeframe, workdir, f"r{index + 1}"))
            print(
                f"[B6] execução {index + 1}: decision={runs[-1]['decision']} "
                f"fingerprint={runs[-1]['dataset_fingerprint'][:12]}… "
                f"{runs[-1]['elapsed_seconds']}s",
                file=sys.stderr,
            )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "FAILED", "reason": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    finally:
        if not args.keep:
            import shutil

            shutil.rmtree(workdir, ignore_errors=True)

    first = runs[0]
    fingerprints = {run["dataset_fingerprint"] for run in runs}
    decisions = {run["decision"] for run in runs}
    f1_values = [run["metrics"]["validation"]["f1_macro"] for run in runs]

    deterministic = len(fingerprints) == 1 and len(decisions) == 1
    if len(f1_values) > 1 and all(value is not None for value in f1_values):
        deterministic = deterministic and max(f1_values) - min(f1_values) <= 1e-9
    gates_consistent = all(run["gate_consistent"] for run in runs)

    evidence = {
        "status": "PASSED" if deterministic and gates_consistent else "FAILED",
        "source": SYNTHETIC_SOURCE_TAG,
        "note": "dataset sintetico; nao e evidencia de performance de mercado",
        "parameters": {
            "rows": args.rows,
            "seed": args.seed,
            "timeframe": args.timeframe,
            "repeat": args.repeat,
        },
        "deterministic": deterministic,
        "gates_consistent": gates_consistent,
        "runs": runs,
    }
    payload = json.dumps(evidence, ensure_ascii=False, indent=2)
    print(payload)
    if args.json_out:
        Path(args.json_out).write_text(payload + "\n", encoding="utf-8")
    return 0 if evidence["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
