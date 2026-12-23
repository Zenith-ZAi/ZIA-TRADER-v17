#!/usr/bin/env python3
"""B6 — treina Transformer/LSTM/Ensemble em dataset B1 real e valida os gates.

Uso:
    PYTHONPATH=. python scripts/homologation/b6_real_market_training.py \
      --symbols BTCUSDT,ETHUSDT --epochs 8 --seed 42 \
      --json docs/evidence/b6_real_market_training.json

Sem `--promote`, os candidatos ficam em `models/b6_candidates/` e no registry de
staging. Com `--promote`, só promove se todos os símbolos solicitados passarem.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402
from database_manager import DatabaseManager  # noqa: E402
from learning.b6_pipeline import B6TrainingConfig, promote_b6_candidate, run_b6_training  # noqa: E402
from learning.ensemble_training import EnsembleTrainingConfig  # noqa: E402
from learning.model_registry import ModelRegistryStore  # noqa: E402
from learning.neural_training import NeuralTrainingConfig  # noqa: E402


def _symbols(raw: str) -> list[str]:
    values = [item.strip().upper() for item in raw.split(",") if item.strip()]
    if not values:
        raise ValueError("nenhum símbolo informado")
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    parser.add_argument("--dataset-dir", default="data/raw/binance/spot")
    parser.add_argument("--manifest", default="data/manifests/binance_spot_1h_2022-01_2025-11.json")
    parser.add_argument("--candidate-root", default="models/b6_candidates")
    parser.add_argument("--staging-db", default="data/b6_staging.db")
    parser.add_argument("--target-dir", default="models")
    parser.add_argument("--target-db", default="")
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--json", dest="json_out", default="")
    parser.add_argument("--promote", action="store_true")
    parser.add_argument("--promote-symbol", default="")
    args = parser.parse_args(argv)

    settings = Settings()
    target_db_url = args.target_db or settings.DATABASE_URL
    target_db = DatabaseManager(target_db_url)
    target_db.create_tables()
    target_registry = ModelRegistryStore(target_db)
    staging_db = DatabaseManager(f"sqlite:///{Path(args.staging_db).resolve()}")
    staging_db.create_tables()
    staging_registry = ModelRegistryStore(staging_db)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    reports: dict[str, dict] = {}
    try:
        for symbol in _symbols(args.symbols):
            dataset = Path(args.dataset_dir) / f"{symbol}-1h-2022-01_2025-11.csv.gz"
            candidate_dir = Path(args.candidate_root) / f"{symbol}-{run_id}"
            candidate_dir.mkdir(parents=True, exist_ok=True)
            neural = NeuralTrainingConfig(
                seed=args.seed,
                epochs=args.epochs,
                transformer_d_model=32,
                transformer_nhead=4,
                transformer_layers=1,
                lstm_hidden_dim=64,
                lstm_layers=1,
            )
            ensemble = EnsembleTrainingConfig(seed=args.seed)
            report = run_b6_training(
                dataset,
                args.manifest,
                candidate_dir,
                staging_registry,
                config=B6TrainingConfig(
                    symbol=symbol,
                    timeframe="1h",
                    neural=neural,
                    ensemble=ensemble,
                ),
            )
            report["dataset_path"] = str(dataset)
            reports[symbol] = report
            print(
                f"[B6] {symbol}: {report['status']} "
                f"neural={report['neural']['status']} "
                f"ensemble={report['ensemble']['status']}",
                file=sys.stderr,
            )

        all_passed = all(item["status"] == "PASSED" for item in reports.values())
        payload = {
            "status": "PASSED" if all_passed else "PARTIALLY_COMPLETED",
            "run_id": run_id,
            "symbols": reports,
            "all_symbols_passed": all_passed,
            "promotion": None,
            "note": (
                "candidatos reais aprovados; runtime só muda com --promote"
                if all_passed
                else "um ou mais modelos falharam; nenhum artefato deve ser promovido"
            ),
        }
        if args.promote:
            promote_symbol = (args.promote_symbol or _symbols(args.symbols)[0]).upper()
            if not all_passed:
                raise ValueError("--promote recusado: nem todos os símbolos passaram")
            if promote_symbol not in reports:
                raise ValueError("--promote-symbol não foi treinado nesta execução")
            payload["promotion"] = promote_b6_candidate(
                reports[promote_symbol]["candidate_dir"],
                args.target_dir,
                staging_registry,
                target_registry,
                reports[promote_symbol],
            )
            payload["promoted_symbol"] = promote_symbol

        output = json.dumps(payload, indent=2, ensure_ascii=False)
        print(output)
        if args.json_out:
            Path(args.json_out).write_text(output + "\n", encoding="utf-8")
        return 0 if all_passed else 1
    finally:
        staging_db.engine.dispose()
        target_db.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
