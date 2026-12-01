"""Aceitação do B1: roda o treino real sobre o dataset ingerido e reporta o gate."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from database_manager import DatabaseManager  # noqa: E402
from learning.model_registry import ModelRegistryStore, artifact_sha256  # noqa: E402
from learning.training_pipeline import load_ohlcv, train_oos  # noqa: E402

DATASET = Path(sys.argv[1])
SYMBOL = sys.argv[2]
WORK = Path("/tmp/b1-validation") / SYMBOL
WORK.mkdir(parents=True, exist_ok=True)

frame = load_ohlcv(DATASET)
manager = DatabaseManager(f"sqlite:///{WORK / 'registry.db'}")
manager.create_tables()
registry = ModelRegistryStore(manager)

report = train_oos(
    DATASET,
    model_dir=WORK / "models",
    seed=42,
    registry_store=registry,
    report_path=WORK / "validation-report.md",
)
evidence = {
    "symbol": SYMBOL,
    "dataset": str(DATASET),
    "rows": len(frame),
    "first_bar": str(frame.index.min()),
    "last_bar": str(frame.index.max()),
    "decision": report.get("decision"),
    "registry_status": report.get("registry_status"),
    "model_version": report.get("model_version"),
    "validation_f1": (report.get("validation_metrics") or {}).get("f1_macro"),
    "oos_sharpe_proxy": (report.get("test_metrics") or {}).get("sharpe_proxy"),
    "brier": report.get("calibration_brier"),
    "ece": report.get("calibration_ece"),
    "baseline_brier_climatology": (report.get("calibration") or {}).get("baseline_brier_climatology"),
    "brier_skill_climatology": (report.get("calibration") or {}).get("brier_skill_climatology"),
    "class_distribution": report.get("training_class_distribution"),
    "artifact_persisted": (WORK / "models" / "ensemble_metadata.json").is_file(),
    "artifact_sha256": artifact_sha256(WORK / "models")
    if (WORK / "models" / "ensemble_metadata.json").is_file()
    else None,
}
manager.engine.dispose()
print(json.dumps(evidence, ensure_ascii=False, indent=2))
