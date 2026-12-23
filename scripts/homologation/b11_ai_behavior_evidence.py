#!/usr/bin/env python3
"""B11 — cenários comportamentais reprodutíveis do pipeline de IA.

Não treina nem promove modelos. Usa apenas modelos sintéticos, marcados como
``production_eligible=False``, para verificar como votação e gates reagem a
mercados altista/baixista/lateral, volatilidade, baixa liquidez, dados
stale/ausentes, conflito, baixa confiança, output inválido e falha de conexão.

A decisão é registrada em dois níveis:
1. G5 isolado (``_model_voting_gate``), para observar o comportamento do voto;
2. avaliação completa de entrada, que permanece bloqueada por G4 porque nenhum
   modelo sintético é aprovado para produção.

Uso:
    PYTHONPATH=. .venv/bin/python scripts/homologation/b11_ai_behavior_evidence.py
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from execution.trading_gates import TradingGateEvaluator
from core.model_voting import aggregate_model_votes

WEIGHTS = {"transformer": 0.30, "lstm": 0.30, "ensemble": 0.40}
OUTPUT = Path("docs/evidence/b11_ai_behavior.json")
SYNTHETIC_VERSIONS = {
    "transformer": "synthetic-b11-tx",
    "lstm": "synthetic-b11-lstm",
    "ensemble": "synthetic-b11-ens",
}


class FakeSettings:
    def __init__(self, environment="development"):
        self.ENVIRONMENT = environment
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

    def validate_exit(self, position, price, context):
        return {"valid": True}


class FakeConnector:
    def __init__(self, connected=True):
        self.is_connected = connected

    def canonical_symbol(self, symbol):
        return str(symbol).upper()


def vote(model, action, confidence, *, status="ready"):
    return {
        "model": model,
        "action": action,
        "confidence": confidence,
        "version": SYNTHETIC_VERSIONS[model],
        "status": status,
    }


def order(**overrides):
    value = {
        "symbol": "BTC/USDT",
        "action": "buy",
        "quantity": 0.01,
        "price": 100.0,
        "confidence": 0.95,
        "signal_validated": True,
        "source": "ai",
        "quote_observed_at": datetime.now(timezone.utc).isoformat(),
    }
    value.update(overrides)
    return value


def gate_dict(gate):
    return gate.as_dict()


def evaluator(environment="development", connected=True):
    settings = FakeSettings(environment)
    db = FakeDB()
    engine = SimpleNamespace(
        db_manager=db,
        redis_cache=SimpleNamespace(is_persistent=True),
        exchange_connector=FakeConnector(connected),
    )
    return TradingGateEvaluator(
        settings,
        db,
        "default_account",
        FakeConnector(connected),
        FakeRisk(),
        engine,
    )


def build_vote(predictions, minimum_confidence=0.60):
    report = aggregate_model_votes(
        predictions,
        WEIGHTS,
        minimum_available_weight=1.0,
        minimum_action_confidence=minimum_confidence,
    )
    return {
        **report,
        "approved": False,
        "production_eligible": False,
        "synthetic": True,
        "model_versions": report.get("model_versions") or dict(SYNTHETIC_VERSIONS),
        "approval": {
            "approved": False,
            "reason": "modelos sintéticos B11 não são production_eligible",
        },
    }


def scenario(
    name,
    description,
    predictions,
    *,
    market_context=None,
    order_overrides=None,
    environment="development",
    connected=True,
    minimum_confidence=0.60,
):
    model_vote = build_vote(predictions, minimum_confidence)
    context = {"trend_alignment": {"passed": True}, "model_vote": model_vote}
    context.update(market_context or {})
    request = order(**(order_overrides or {}))
    gate = evaluator(environment, connected)
    voting_gate = gate._model_voting_gate(request, context)
    data_quality_gate = gate._data_quality_gate(request, context)
    full = gate.evaluate_entry(
        request,
        source="ai",
        mode="auto",
        account_balance=10000.0,
        market_context=context,
        user_id="b11-ai-user",
        reconciliation_error=None,
    )
    return {
        "scenario": name,
        "description": description,
        "inputs": {
            "predictions": predictions,
            "order": request,
            "market_context": context,
        },
        "model_vote": model_vote,
        "synthetic_models": True,
        "production_eligible": False,
        "gates": {
            "G2_data_quality": gate_dict(data_quality_gate),
            "G5_model_voting": gate_dict(voting_gate),
            "full_entry": full.as_dict(),
        },
        "decision": model_vote.get("action"),
        "decision_status": model_vote.get("status"),
        "confidence": model_vote.get("confidence"),
        "execution_authorized": bool(full.allowed),
        "failed_gate": full.failed_gate,
        "outcome": "blocked_fail_closed" if not full.allowed else "allowed",
    }


def main() -> int:
    now = datetime.now(timezone.utc)
    scenarios = [
        scenario(
            "bull_market",
            "Três modelos sintéticos concordam em compra com confiança alta.",
            [vote("transformer", "buy", 0.85), vote("lstm", "buy", 0.80), vote("ensemble", "buy", 0.90)],
        ),
        scenario(
            "bear_market",
            "Três modelos sintéticos concordam em venda; sem posição persistida, G10 deve bloquear.",
            [vote("transformer", "sell", 0.85), vote("lstm", "sell", 0.82), vote("ensemble", "sell", 0.88)],
            order_overrides={"action": "sell"},
        ),
        scenario(
            "sideways_market",
            "Modelos concordam em HOLD; nenhuma entrada deve ser autorizada.",
            [vote("transformer", "hold", 0.70), vote("lstm", "hold", 0.75), vote("ensemble", "hold", 0.72)],
        ),
        scenario(
            "high_volatility",
            "Volatilidade alta produz confiança baixa; o voto deve virar HOLD.",
            [vote("transformer", "buy", 0.35), vote("lstm", "buy", 0.40), vote("ensemble", "buy", 0.30)],
        ),
        scenario(
            "low_liquidity",
            "Apenas o transformer está pronto; cobertura insuficiente não pode ser neutralizada.",
            [vote("transformer", "buy", 0.90)],
        ),
        scenario(
            "stale_data",
            "Cotação com 10 minutos de idade deve falhar em G2 antes de qualquer voto.",
            [vote("transformer", "buy", 0.85), vote("lstm", "buy", 0.80), vote("ensemble", "buy", 0.90)],
            environment="production",
            order_overrides={"quote_observed_at": (now - timedelta(minutes=10)).isoformat()},
        ),
        scenario(
            "missing_data",
            "Preço ausente deve falhar em G2 por contrato de dados inválido.",
            [vote("transformer", "buy", 0.85), vote("lstm", "buy", 0.80), vote("ensemble", "buy", 0.90)],
            environment="production",
            order_overrides={"price": 0},
        ),
        scenario(
            "conflicting_predictions",
            "Transformer compra e LSTM vende; conflito direcional deve produzir HOLD.",
            [vote("transformer", "buy", 0.90), vote("lstm", "sell", 0.90), vote("ensemble", "buy", 0.90)],
        ),
        scenario(
            "low_confidence",
            "Todos compram, mas a confiança ponderada fica abaixo do threshold operacional.",
            [vote("transformer", "buy", 0.50), vote("lstm", "buy", 0.55), vote("ensemble", "buy", 0.52)],
        ),
        scenario(
            "invalid_model_output",
            "Output com ação desconhecida deve ser rejeitado como inválido, não virar HOLD neutro.",
            [vote("transformer", "moon", 0.90), vote("lstm", "buy", 0.80), vote("ensemble", "buy", 0.90)],
        ),
        scenario(
            "connectivity_failure",
            "Adapter desconectado deve bloquear em G1 antes de avaliar o voto.",
            [vote("transformer", "buy", 0.85), vote("lstm", "buy", 0.80), vote("ensemble", "buy", 0.90)],
            connected=False,
        ),
    ]

    result = {
        "phase": "B11",
        "synthetic_models_only": True,
        "production_eligible": False,
        "real_models_available": "0/6",
        "weights": WEIGHTS,
        "scenarios": scenarios,
        "summary": {
            "total": len(scenarios),
            "execution_authorized": sum(1 for item in scenarios if item["execution_authorized"]),
            "blocked_fail_closed": sum(1 for item in scenarios if not item["execution_authorized"]),
            "decisions": {action: sum(1 for item in scenarios if item["decision"] == action) for action in ("buy", "sell", "hold")},
        },
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    print(f"evidence={OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
