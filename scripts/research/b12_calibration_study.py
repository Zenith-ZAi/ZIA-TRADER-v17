#!/usr/bin/env python3
"""B12 — calibração reprodutível do Ensemble em BTCUSDT/ETHUSDT reais.

Fluxo por símbolo:

1. certifica o dataset B1 pelo manifesto (hash, cobertura, UTC);
2. cria features causais e labels de horizonte;
3. separa treino/validação/teste com purga e embargo;
4. treina um candidato Ensemble somente no treino;
5. ajusta temperature/isotonic somente na validação;
6. escolhe o método pelo Brier de validação e reporta o teste intacto;
7. grava candidato + calibrador + model card em ``models/b12_candidates``.

Nada é promovido ao runtime, registrado como ativo ou marcado como
``production_eligible``. O estudo mede probabilidade e custos simulados; não
alega edge de mercado nem autoriza Mainnet.

Uso:
    PYTHONPATH=. .venv/bin/python scripts/research/b12_calibration_study.py \
      --symbols BTCUSDT,ETHUSDT --json docs/evidence/b12_calibration_study.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai.ensemble_model import EnsembleModel  # noqa: E402
from ai.feature_pipeline import FEATURE_SCHEMA_VERSION  # noqa: E402
from core.feature_pipeline import FeaturePipeline  # noqa: E402
from learning.calibration import compare_calibration_methods  # noqa: E402
from learning.dataset_provenance import load_b1_dataset  # noqa: E402
from learning.model_registry import artifact_sha256  # noqa: E402
from learning.model_validation import probability_metrics  # noqa: E402


def _symbols(raw: str) -> list[str]:
    values = [item.strip().upper() for item in raw.split(",") if item.strip()]
    if not values:
        raise ValueError("nenhum símbolo informado")
    return values


def _economic_metrics(
    probabilities: np.ndarray,
    targets: np.ndarray,
    forward_returns: np.ndarray,
    *,
    cost_bps: float,
) -> dict[str, Any]:
    """Métricas econômicas com custo explícito, sem alegar lucro real."""
    actions = np.argmax(probabilities, axis=1)
    positions = np.where(actions == 2, 1.0, np.where(actions == 0, -1.0, 0.0))
    cost = float(cost_bps) / 10_000.0
    net = np.empty(len(positions), dtype=float)
    previous = 0.0
    for index, (position, result) in enumerate(zip(positions, forward_returns)):
        turnover = abs(float(position) - previous)
        net[index] = float(position) * float(result) - turnover * cost
        previous = float(position)
    if len(net) and previous:
        net[-1] -= abs(previous) * cost
    std = float(net.std(ddof=1)) if len(net) > 1 else 0.0
    sharpe = float(net.mean() / std * np.sqrt(24.0 * 365.0)) if std > 0 else 0.0
    directional = net[np.isin(actions, [0, 2])]
    return {
        "rows": int(len(targets)),
        "signal_count": int(np.isin(actions, [0, 2]).sum()),
        "coverage": float(np.isin(actions, [0, 2]).mean()) if len(targets) else 0.0,
        "net_return_sum": float(net.sum()),
        "mean_net_return": float(net.mean()) if len(net) else 0.0,
        "sharpe_proxy": sharpe,
        "directional_win_rate": float((directional > 0).mean()) if directional.size else None,
        "cost_assumption_bps": float(cost_bps),
    }


def _split(
    features: pd.DataFrame,
    labels: pd.Series,
    forward_returns: pd.Series,
    *,
    train_fraction: float,
    validation_fraction: float,
    horizon: int,
) -> dict[str, Any]:
    n = len(features)
    train_cut = int(n * train_fraction)
    valid_cut = int(n * (train_fraction + validation_fraction))
    train_end = train_cut - horizon
    valid_start = train_cut
    valid_end = valid_cut - horizon
    test_start = valid_cut
    if train_end < 60 or valid_end <= valid_start or test_start >= n:
        raise ValueError("divisão cronológica insuficiente para B12")
    return {
        "train": (features.iloc[:train_end], labels.iloc[:train_end], forward_returns.iloc[:train_end]),
        "validation": (
            features.iloc[valid_start:valid_end],
            labels.iloc[valid_start:valid_end],
            forward_returns.iloc[valid_start:valid_end],
        ),
        "test": (features.iloc[test_start:], labels.iloc[test_start:], forward_returns.iloc[test_start:]),
        "indices": {
            "train": [0, train_end],
            "validation": [valid_start, valid_end],
            "test": [test_start, n],
        },
        "purge_gap_rows": int(horizon),
        "embargo_rows": int(horizon),
        "rows": {"train": int(train_end), "validation": int(valid_end - valid_start), "test": int(n - test_start)},
    }


def _metric_block(
    probabilities: np.ndarray,
    targets: np.ndarray,
    forward_returns: np.ndarray,
    *,
    train_priors: np.ndarray,
    cost_bps: float,
) -> dict[str, Any]:
    return {
        "probability": probability_metrics(targets, probabilities, reference_priors=train_priors),
        "economic": _economic_metrics(
            probabilities, targets, forward_returns, cost_bps=cost_bps
        ),
    }


def run_symbol(
    symbol: str,
    *,
    dataset_dir: Path,
    manifest: Path,
    artifact_root: Path,
    run_id: str,
    seed: int,
    horizon: int,
    buy_threshold: float,
    sell_threshold: float,
    train_fraction: float,
    validation_fraction: float,
    cost_bps: float,
) -> dict[str, Any]:
    dataset = dataset_dir / f"{symbol}-1h-2022-01_2025-11.csv.gz"
    ohlcv, provenance = load_b1_dataset(dataset, manifest, symbol, min_coverage=0.995)
    features, labels = FeaturePipeline().build_supervised(
        ohlcv, horizon, buy_threshold, sell_threshold
    )
    if set(labels.unique()) != {0, 1, 2}:
        raise ValueError(f"{symbol}: labels não contêm sell/hold/buy")
    forward = (
        pd.to_numeric(ohlcv["close"], errors="coerce").shift(-horizon)
        / pd.to_numeric(ohlcv["close"], errors="coerce")
        - 1.0
    ).reindex(features.index).fillna(0.0)
    split = _split(
        features,
        labels,
        forward,
        train_fraction=train_fraction,
        validation_fraction=validation_fraction,
        horizon=horizon,
    )
    x_train, y_train, forward_train = split["train"]
    x_valid, y_valid, forward_valid = split["validation"]
    x_test, y_test, forward_test = split["test"]
    train_priors = (
        y_train.value_counts(normalize=True).reindex([0, 1, 2]).fillna(0.0).to_numpy(dtype=float)
    )

    artifact_dir = artifact_root / run_id / symbol
    artifact_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"zia-b12-{symbol.lower()}-") as temp:
        model = EnsembleModel(temp, random_state=seed)
        model.train(
            x_train,
            y_train,
            metadata={
                "pipeline": "scripts.research.b12_calibration_study",
                "model_version": f"b12-ensemble-{provenance.dataset_sha256[:12]}-{run_id}-{symbol}",
                "trained_at": datetime.now(timezone.utc).isoformat(),
                "source": str(dataset.resolve()),
                "dataset_sha256": provenance.dataset_sha256,
                "dataset_manifest_sha256": provenance.manifest_sha256,
                "dataset_provenance": provenance.to_dict(),
                "dataset_period": {
                    "start": provenance.first_timestamp,
                    "end": provenance.last_timestamp,
                    "timezone": "UTC",
                },
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "inference_contract_version": EnsembleModel.INFERENCE_CONTRACT_VERSION,
                "promotion_scope": "real_market_research_not_production",
                "qualification_status": "sandbox_research",
                "production_eligible": False,
                "decision": "research_candidate",
                "registry_status": "not_registered",
                "training_config": {
                    "seed": int(seed),
                    "horizon": int(horizon),
                    "buy_threshold": float(buy_threshold),
                    "sell_threshold": float(sell_threshold),
                    "train_fraction": float(train_fraction),
                    "validation_fraction": float(validation_fraction),
                    "purge_gap_rows": int(horizon),
                    "embargo_rows": int(horizon),
                    "transaction_cost_bps": float(cost_bps),
                    "model": "RandomForest(200) + XGBoost(200), média de probabilidades",
                },
            },
        )
        raw_valid = model.predict_proba(x_valid)
        raw_test = model.predict_proba(x_test)
        calibration = compare_calibration_methods(
            raw_valid,
            y_valid.to_numpy(dtype=int),
            raw_test,
            y_test.to_numpy(dtype=int),
            metadata={"symbol": symbol, "seed": seed, "horizon": horizon},
        )
        selected_method = str(calibration["selected_method"])
        # Reajusta o calibrador selecionado para persistir o artefato exato.
        from learning.calibration import ProbabilityCalibrator

        persisted_calibrator = ProbabilityCalibrator.fit(
            raw_valid,
            y_valid.to_numpy(dtype=int),
            method=selected_method,
            metadata={"symbol": symbol, "seed": seed, "horizon": horizon},
        )
        calibrated_valid = persisted_calibrator.predict_proba(raw_valid)
        calibrated_test = persisted_calibrator.predict_proba(raw_test)
        calibration["methods"][selected_method]["test"] = probability_metrics(
            y_test.to_numpy(dtype=int), calibrated_test, reference_priors=train_priors
        )
        calibration["methods"][selected_method]["validation"] = probability_metrics(
            y_valid.to_numpy(dtype=int), calibrated_valid, reference_priors=train_priors
        )
        calibration["selected_test_delta"] = {
            "brier": float(
                calibration["methods"][selected_method]["test"]["brier_score"]
                - calibration["methods"]["none"]["test"]["brier_score"]
            ),
            "ece": float(
                calibration["methods"][selected_method]["test"]["ece"]
                - calibration["methods"]["none"]["test"]["ece"]
            ),
            "f1_macro": float(
                calibration["methods"][selected_method]["test"]["f1_macro"]
                - calibration["methods"]["none"]["test"]["f1_macro"]
            ),
        }

        calibration_hash = persisted_calibrator.save(artifact_dir / "calibration.json")
        validation_block = _metric_block(
            calibrated_valid,
            y_valid.to_numpy(dtype=int),
            forward_valid.to_numpy(dtype=float),
            train_priors=train_priors,
            cost_bps=cost_bps,
        )
        test_block = _metric_block(
            calibrated_test,
            y_test.to_numpy(dtype=int),
            forward_test.to_numpy(dtype=float),
            train_priors=train_priors,
            cost_bps=cost_bps,
        )
        raw_test_block = _metric_block(
            raw_test,
            y_test.to_numpy(dtype=int),
            forward_test.to_numpy(dtype=float),
            train_priors=train_priors,
            cost_bps=cost_bps,
        )
        model.metadata.update(
            {
                "b12_calibration": {
                    "method": selected_method,
                    "calibration_sha256": calibration_hash,
                    "selection_rule": calibration["selection_rule"],
                    "selected_test_delta": calibration["selected_test_delta"],
                },
                "validation_metrics": validation_block,
                "test_metrics": test_block,
                "raw_test_metrics": raw_test_block,
                "calibration_methods": {
                    name: {
                        "validation": item["validation"],
                        "test": item["test"],
                    }
                    for name, item in calibration["methods"].items()
                },
            }
        )
        (Path(temp) / "ensemble_metadata.json").write_text(
            json.dumps(model.metadata, ensure_ascii=False, indent=2, default=str, allow_nan=False),
            encoding="utf-8",
        )
        for name in ("rf_model.joblib", "xgb_model.joblib", "ensemble_metadata.json"):
            shutil.copy2(Path(temp) / name, artifact_dir / name)
        model_hash = artifact_sha256(artifact_dir)

    model_card = {
        "schema_version": "b12_model_card_v1",
        "symbol": symbol,
        "model_version": f"b12-ensemble-{provenance.dataset_sha256[:12]}-{run_id}-{symbol}",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "artifact_dir": str(artifact_dir.resolve()),
        "artifact_sha256": model_hash,
        "calibration_sha256": calibration_hash,
        "dataset": provenance.to_dict(),
        "splits": {
            **split["rows"],
            "indices": split["indices"],
            "purge_gap_rows": split["purge_gap_rows"],
            "embargo_rows": split["embargo_rows"],
            "test_used_for_fit": False,
            "selection_uses": "validation_only",
        },
        "calibration": {
            "selected_method": selected_method,
            "selection_rule": calibration["selection_rule"],
            "selected_test_delta": calibration["selected_test_delta"],
            "methods": {
                name: {
                    "validation": item["validation"],
                    "test": item["test"],
                }
                for name, item in calibration["methods"].items()
            },
        },
        "validation_metrics": validation_block,
        "test_metrics": test_block,
        "raw_test_metrics": raw_test_block,
        "qualification": {
            "implementation": "sandbox_research",
            "sandbox_qualified": False,
            "production_eligible": False,
            "production_qualified": False,
            "reason": (
                "calibração medida em pesquisa; sem soak, load test, VPS, "
                "monitoramento operacional ou autorização de produção"
            ),
        },
        "safety": {
            "mainnet_used": False,
            "orders_submitted": 0,
            "live_trading_enabled": False,
            "autonomous_trading_enabled": False,
            "promotion": "none",
        },
        "note": (
            "Candidato de pesquisa B12; Brier/ECE medem probabilidade, não lucro. "
            "Não promover sem nova qualificação operacional."
        ),
    }
    (artifact_dir / "b12_model_card.json").write_text(
        json.dumps(model_card, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return model_card


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT")
    parser.add_argument("--dataset-dir", default="data/raw/binance/spot")
    parser.add_argument("--manifest", default="data/manifests/binance_spot_1h_2022-01_2025-11.json")
    parser.add_argument("--artifact-root", default="models/b12_candidates")
    parser.add_argument("--json", dest="json_out", default="docs/evidence/b12_calibration_study.json")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--horizon", type=int, default=3)
    parser.add_argument("--buy-threshold", type=float, default=0.001)
    parser.add_argument("--sell-threshold", type=float, default=-0.001)
    parser.add_argument("--train-fraction", type=float, default=0.60)
    parser.add_argument("--validation-fraction", type=float, default=0.20)
    parser.add_argument("--cost-bps", type=float, default=15.0)
    args = parser.parse_args(argv)
    if not (0.4 <= args.train_fraction <= 0.8 and 0.1 <= args.validation_fraction <= 0.4):
        raise ValueError("frações fora do intervalo seguro")
    if args.train_fraction + args.validation_fraction >= 1.0:
        raise ValueError("treino + validação precisa deixar teste não vazio")
    if args.cost_bps < 0 or not np.isfinite(args.cost_bps):
        raise ValueError("custo inválido")

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    reports: dict[str, Any] = {}
    for symbol in _symbols(args.symbols):
        report = run_symbol(
            symbol,
            dataset_dir=Path(args.dataset_dir),
            manifest=Path(args.manifest),
            artifact_root=Path(args.artifact_root),
            run_id=run_id,
            seed=args.seed,
            horizon=args.horizon,
            buy_threshold=args.buy_threshold,
            sell_threshold=args.sell_threshold,
            train_fraction=args.train_fraction,
            validation_fraction=args.validation_fraction,
            cost_bps=args.cost_bps,
        )
        reports[symbol] = report
        print(
            f"[B12] {symbol}: calibração={report['calibration']['selected_method']} "
            f"Brier teste={report['test_metrics']['probability']['brier_score']:.4f} "
            f"ECE={report['test_metrics']['probability']['ece']:.4f}",
            file=sys.stderr,
        )

    payload = {
        "schema_version": "b12_calibration_study_v1",
        "status": "COMPLETED_RESEARCH_ONLY",
        "run_id": run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": args.seed,
        "horizon": args.horizon,
        "cost_bps": args.cost_bps,
        "symbols": reports,
        "safety": {
            "production_eligible": False,
            "mainnet_used": False,
            "orders_submitted": 0,
            "models_promoted": 0,
            "active_runtime_modified": False,
        },
        "note": (
            "Calibração pós-treino em dados reais B1, sem promoção. "
            "Métricas de Brier/ECE não provam edge econômico."
        ),
    }
    output = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    if args.json_out:
        destination = Path(args.json_out)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
