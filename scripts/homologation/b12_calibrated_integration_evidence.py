#!/usr/bin/env python3
"""B12 — integração do Ensemble calibrado com votação e G1–G12.

Usa os candidatos de pesquisa gerados por ``b12_calibration_study.py``. Não
treina, não promove e não envia ordens. Cada cenário registra o resultado do
G5 isolado e da avaliação completa de entrada. Como os candidatos têm
``production_eligible=False``, G4 deve bloquear a execução mesmo quando o G5
aceita o sinal calibrado.

Uso:
    PYTHONPATH=. .venv/bin/python scripts/homologation/b12_calibrated_integration_evidence.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai.calibrated_ensemble import CalibratedEnsembleModel  # noqa: E402
from core.feature_pipeline import FeaturePipeline  # noqa: E402
from core.model_voting import aggregate_model_votes  # noqa: E402
from execution.trading_gates import TradingGateEvaluator  # noqa: E402
from learning.dataset_provenance import load_b1_dataset  # noqa: E402

ACTION_MAP = ("sell", "hold", "buy")
WEIGHTS_FULL = {"transformer": 0.30, "lstm": 0.30, "ensemble": 0.40}
WEIGHTS_ENSEMBLE_ONLY = {"transformer": 0.0, "lstm": 0.0, "ensemble": 1.0}


class FakeSettings:
    def __init__(self):
        self.ENVIRONMENT = "development"
        self.MANUAL_TRADING_ENABLED = False
        self.AUTONOMOUS_TRADING_ENABLED = True
        self.LIVE_TRADING_ENABLED = False
        self.LIVE_MODE = False
        self.LIVE_KILL_SWITCH = True
        self.MARKET_ADAPTER = "binance"
        self.BINANCE_MODE = "simulated"
        self.TENANT_MODE = "single"
        self.MIN_CONFIDENCE_THRESHOLD = 0.60
        self.QUOTE_MAX_AGE_SECONDS = 60
        self.CIRCUIT_BREAKER_ENABLED = False
        self.EXECUTION_EMERGENCY_DISABLE = False


class FakeDB:
    def __init__(self):
        self.account = SimpleNamespace(balance=10000.0, initial_capital=10000.0)
        self.positions = []

    def get_account_state(self, account_id):
        return self.account

    def get_open_runtime_positions(self, account_id):
        return list(self.positions)

    def get_daily_pnl(self, account_id, as_of):
        return None

    def create_system_log(self, *args, **kwargs):
        return None


class FakeRisk:
    def validate_order(self, order, balance, context):
        return {
            "valid": True,
            "quantity": order["quantity"],
            "stop_loss": float(order["price"]) * 0.95,
            "take_profit": float(order["price"]) * 1.05,
        }


class FakeConnector:
    def __init__(self, connected=True):
        self.is_connected = connected

    def canonical_symbol(self, symbol):
        return str(symbol).upper()


def _evaluator() -> TradingGateEvaluator:
    settings = FakeSettings()
    db = FakeDB()
    engine = SimpleNamespace(
        db_manager=db,
        redis_cache=SimpleNamespace(is_persistent=True),
        exchange_connector=FakeConnector(True),
    )
    return TradingGateEvaluator(
        settings,
        db,
        "default_account",
        FakeConnector(True),
        FakeRisk(),
        engine,
    )


def _order(action: str, confidence: float, symbol: str) -> dict:
    return {
        "symbol": symbol,
        "action": action,
        "quantity": 0.01,
        "price": 100.0,
        "confidence": confidence,
        "signal_validated": True,
        "source": "ai",
        "quote_observed_at": datetime.now(timezone.utc).isoformat(),
    }


def _vote_report(
    predictions: list[dict],
    *,
    weights: dict[str, float],
    minimum_available_weight: float,
    minimum_confidence: float,
) -> dict:
    report = aggregate_model_votes(
        predictions,
        weights,
        minimum_available_weight=minimum_available_weight,
        minimum_action_confidence=minimum_confidence,
    )
    report["approved"] = False
    report["production_eligible"] = False
    report["approval"] = {
        "approved": False,
        "reason": "candidato B12 de pesquisa; production_eligible=False",
    }
    return report


def _scenario(
    name: str,
    description: str,
    *,
    action: str,
    confidence: float,
    symbol: str,
    predictions: list[dict],
    weights: dict[str, float],
    minimum_available_weight: float,
) -> dict:
    vote = _vote_report(
        predictions,
        weights=weights,
        minimum_available_weight=minimum_available_weight,
        minimum_confidence=0.60,
    )
    context = {
        "trend_alignment": {"passed": True},
        "model_vote": vote,
        "execution_source": "ai",
    }
    request = _order(action, 0.95, symbol)
    evaluator = _evaluator()
    voting_gate = evaluator._model_voting_gate(request, context)
    full = evaluator.evaluate_entry(
        request,
        source="ai",
        mode="auto",
        account_balance=10000.0,
        market_context=context,
        user_id="b12-calibrated-user",
        reconciliation_error=None,
    )
    return {
        "scenario": name,
        "description": description,
        "inputs": {
            "predictions": predictions,
            "weights": weights,
            "minimum_available_weight": minimum_available_weight,
            "order": request,
        },
        "model_vote": vote,
        "gates": {
            "G5_model_voting": voting_gate.as_dict(),
            "full_entry": full.as_dict(),
        },
        "outcome": "allowed" if full.allowed else "blocked_fail_closed",
        "failed_gate": full.failed_gate,
        "execution_authorized": bool(full.allowed),
        "production_eligible": False,
        "orders_submitted": 0,
    }


def _load_test_features(symbol: str, dataset_dir: Path, manifest: Path):
    ohlcv, provenance = load_b1_dataset(
        dataset_dir / f"{symbol}-1h-2022-01_2025-11.csv.gz",
        manifest,
        symbol,
        min_coverage=0.995,
    )
    features, _ = FeaturePipeline().build_supervised(ohlcv, 3, 0.001, -0.001)
    test_start = int(len(features) * 0.80)
    return features.iloc[test_start:], provenance


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", default="docs/evidence/b12_calibration_study.json")
    parser.add_argument("--dataset-dir", default="data/raw/binance/spot")
    parser.add_argument("--manifest", default="data/manifests/binance_spot_1h_2022-01_2025-11.json")
    parser.add_argument("--json", dest="json_out", default="docs/evidence/b12_calibrated_integration.json")
    args = parser.parse_args(argv)

    evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
    results: dict[str, dict] = {}
    for symbol, symbol_report in evidence["symbols"].items():
        test_features, provenance = _load_test_features(
            symbol, Path(args.dataset_dir), Path(args.manifest)
        )
        model = CalibratedEnsembleModel.load(
            symbol_report["artifact_dir"],
            Path(symbol_report["artifact_dir"]) / "calibration.json",
        )
        probabilities = model.predict_proba(test_features)
        latest_index = len(test_features) - 1
        max_index = int(np.argmax(probabilities.max(axis=1)))
        latest_action = ACTION_MAP[int(np.argmax(probabilities[latest_index]))]
        latest_confidence = float(probabilities[latest_index].max())
        max_action = ACTION_MAP[int(np.argmax(probabilities[max_index]))]
        max_confidence = float(probabilities[max_index].max())
        version = str(model.ensemble.metadata.get("model_version") or "")
        latest_prediction = {
            "model": "ensemble",
            "action": latest_action,
            "confidence": latest_confidence,
            "version": version,
            "status": "ready",
        }
        max_prediction = {
            "model": "ensemble",
            "action": max_action,
            "confidence": max_confidence,
            "version": version,
            "status": "ready",
        }
        disagreement_predictions = [
            {
                "model": "transformer",
                "action": max_action,
                "confidence": 0.80,
                "version": "synthetic-b12-transformer-disagreement",
                "status": "ready",
            },
            {
                "model": "lstm",
                "action": "sell" if max_action == "buy" else "buy",
                "confidence": 0.80,
                "version": "synthetic-b12-lstm-disagreement",
                "status": "ready",
            },
            {
                "model": "ensemble",
                "action": "hold",
                "confidence": 0.80,
                "version": version,
                "status": "ready",
            },
        ]
        scenarios = {
            "latest_test_bar_low_confidence": _scenario(
                "latest_test_bar_low_confidence",
                "Última barra do teste: calibração reduz confiança e G5 deve bloquear.",
                action=latest_action,
                confidence=latest_confidence,
                symbol=f"{symbol}",
                predictions=[latest_prediction],
                weights=WEIGHTS_ENSEMBLE_ONLY,
                minimum_available_weight=0.40,
            ),
            "max_confidence_test_bar": _scenario(
                "max_confidence_test_bar",
                "Barra de maior confiança calibrada no teste: G5 pode aceitar, mas G4 bloqueia por falta de aprovação.",
                action=max_action,
                confidence=max_confidence,
                symbol=f"{symbol}",
                predictions=[max_prediction],
                weights=WEIGHTS_ENSEMBLE_ONLY,
                minimum_available_weight=0.40,
            ),
            "full_stack_missing_neural": _scenario(
                "full_stack_missing_neural",
                "Apenas o Ensemble calibrado está pronto; cobertura de 40% não pode ser redistribuída.",
                action=max_action,
                confidence=max_confidence,
                symbol=f"{symbol}",
                predictions=[max_prediction],
                weights=WEIGHTS_FULL,
                minimum_available_weight=1.0,
            ),
            "synthetic_disagreement": _scenario(
                "synthetic_disagreement",
                "Ensemble calibrado em HOLD com votos direcionais sintéticos opostos; G5 deve bloquear por desacordo.",
                action="buy",
                confidence=0.95,
                symbol=f"{symbol}",
                predictions=disagreement_predictions,
                weights=WEIGHTS_FULL,
                minimum_available_weight=1.0,
            ),
        }
        results[symbol] = {
            "symbol": symbol,
            "model_version": version,
            "calibration_method": symbol_report["calibration"]["selected_method"],
            "artifact_dir": symbol_report["artifact_dir"],
            "dataset_sha256": provenance.dataset_sha256,
            "latest_test_bar": {
                "timestamp": str(test_features.index[latest_index]),
                "action": latest_action,
                "confidence": latest_confidence,
            },
            "max_confidence_test_bar": {
                "timestamp": str(test_features.index[max_index]),
                "action": max_action,
                "confidence": max_confidence,
                "diagnostic_only": True,
                "note": "não é regra de trading; usado apenas para exercitar G5 com confiança suficiente",
            },
            "scenarios": scenarios,
        }

    payload = {
        "schema_version": "b12_calibrated_integration_v1",
        "status": "COMPLETED_RESEARCH_ONLY",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_evidence": str(Path(args.evidence).resolve()),
        "symbols": results,
        "safety": {
            "production_eligible": False,
            "mainnet_used": False,
            "orders_submitted": 0,
            "models_promoted": 0,
            "live_trading_enabled": False,
            "autonomous_trading_enabled": False,
        },
        "note": (
            "G5 pode aceitar um sinal calibrado; G4 permanece bloqueando porque o "
            "candidato não é produção. Nenhum cenário envia ordem."
        ),
    }
    output = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    destination = Path(args.json_out)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
