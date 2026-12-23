"""B17.4 closed-bar preflight; does not replace RiskAI, Gates or OrderManager."""
from __future__ import annotations

import math
from datetime import datetime, timezone, timedelta
from typing import Any

import pandas as pd

from core.candle_analysis import analyze_candles
from core.decision_snapshot import build_decision_snapshot
from core.market_signals import calculate_market_signal


def _hold(reason: str, evidence: dict, reasons: list[str]) -> dict:
    return {"schema_version": "b17_4_pipeline_preflight_v1", "decision": "BLOCKED" if reason != "hold_no_direction" else "HOLD",
            "action": "hold", "candidate_action": evidence.get("market_signal", {}).get("candidate_action", "hold"),
            "status": reason, "reasons": reasons, "preflight_passed": False, "execution_authorized": False,
            "orders_sent": 0, "evidence": evidence, "production_eligible": False}


def integrated_closed_bar_decision(frame: pd.DataFrame, *, symbol: str, as_of: datetime, model_vote: dict[str, Any],
                                   provenance: dict[str, Any], allow_controlled_model_fixture: bool = False,
                                   minimum_confidence: float = .55, max_volatility: float = 1.0,
                                   max_age_seconds: float = 3600) -> dict[str, Any]:
    """Only a closed, UTC, causal prefix can inform a BUY/SELL candidate.

    The approved backend Gates still re-evaluate authorization. A controlled
    vote fixture can exercise the authorized E2E path but never appears in a
    production-qualified report or updates any model weight.
    """
    if not isinstance(provenance, dict) or not provenance.get("dataset_sha256"):
        raise ValueError("proveniência SHA256 obrigatória para pipeline integrado")
    if not isinstance(frame, pd.DataFrame) or frame.empty or not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
        return _hold("invalid_or_empty_data", {}, ["prefixo UTC não vazio é obrigatório"])
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        return _hold("non_causal_data", {}, ["prefixo deve ser cronológico e sem duplicatas"])
    current = as_of if as_of.tzinfo else as_of.replace(tzinfo=timezone.utc)
    current = current.astimezone(timezone.utc)
    closed = frame.index + pd.Timedelta(hours=1)
    if (closed > current).any():
        return _hold("future_or_open_candle", {}, ["barra aberta ou futura proibida"])
    if (current - closed[-1]).total_seconds() > max_age_seconds or (closed[-1] - current).total_seconds() > 1:
        return _hold("stale_closed_candle", {}, ["barra deve estar fechada e dentro do freshness declarado"])
    prefix = frame.loc[frame.index + pd.Timedelta(hours=1) <= current]
    signal = calculate_market_signal(prefix, min_confidence=float(minimum_confidence), max_volatility=float(max_volatility)).to_dict()
    candle = analyze_candles(prefix, "1h", as_of=current, max_age_seconds=max_age_seconds)
    evidence = {"schema_version": "b17_4_pipeline_preflight_v1", "symbol": symbol, "market_signal": signal, "candle_intelligence": candle,
                "model_vote": model_vote, "closed_at": closed[-1].isoformat(), "as_of": current.isoformat(),
                "candidate_action": signal["candidate_action"], "model_action": model_vote.get("action", "hold"),
                "model_confidence": model_vote.get("confidence", 0.0),
                "controlled_model_fixture": bool(allow_controlled_model_fixture), "weights_updated": False,
                "provenance": dict(provenance), "production_eligible": False}
    if signal["action"] not in {"buy", "sell"}:
        return _hold("hold_no_direction", evidence, list(signal.get("reasons", [])))
    action = signal["action"]
    reasons = []
    if not isinstance(model_vote, dict) or model_vote.get("approved") is not True:
        reasons.append("modelos reais sem aprovação B16; entrada proibida")
    if model_vote.get("status") != "ready" or model_vote.get("action") != action:
        reasons.append("voto de modelos ausente, inválido ou divergente")
    versions = model_vote.get("model_versions") or {}
    if not isinstance(versions, dict) or not versions or any(not str(value) for value in versions.values()):
        reasons.append("versões de modelos não verificáveis")
    try:
        confidence = float(model_vote.get("confidence", 0.0))
        if not math.isfinite(confidence) or confidence < 0 or confidence > 1 or confidence < float(minimum_confidence):
            reasons.append("confiança de modelos abaixo do limiar existente")
    except (ValueError, TypeError):
        reasons.append("confiança de modelos inválida")
    if candle.get("status") not in {"good", "neutral"} or candle.get("execution_authorized") is not False:
        reasons.append("inteligência de vela ausente, inválida ou contraditória")
    if candle.get("action") != action:
        reasons.append("inteligência B15 contradiz o sinal técnico; HOLD")
    if allow_controlled_model_fixture:
        approval = model_vote.get("approval") or {}
        if approval.get("scope") != "test_double" or model_vote.get("production_eligible", False):
            reasons.append("fixture controlada exige escopo test_double explícito")
    else:
        approval = model_vote.get("approval") or {}
        if approval.get("approved") is not True or approval.get("production_eligible") is not True:
            reasons.append("produção requer aprovação B16 verificável; Sandbox permanece fail-closed")
    if reasons:
        result = _hold("preflight_fail_closed", evidence, reasons)
        result["candidate_action"] = action
        return result
    snapshot = build_decision_snapshot(symbol=symbol, timeframe="1h", mode="shadow", action=action,
                                       candidate_action=action, confidence=float(model_vote.get("confidence", 0)),
                                       gate_status="preflight_passed", before_context=evidence, observed_at=current,
                                       dataset_path=provenance.get("dataset"), dataset_sha256=provenance["dataset_sha256"],
                                       feature_context=evidence["market_signal"]["indicators"])
    # The preflight authorizes nothing; the central Gate evaluator must still allow it.
    context = {"model_vote": model_vote, "decision_snapshot": snapshot, "pipeline_preflight": evidence,
               "trend_alignment": {"passed": True, "evidence": "causal preflight directional agreement"},
               "execution_source": "ai"}
    return {"schema_version": "b17_4_pipeline_preflight_v1", "decision": action.upper(), "action": action,
            "candidate_action": action, "status": "preflight_passed", "reasons": ["inteligência causal convergente"],
            "preflight_passed": True, "execution_authorized": False, "orders_sent": 0,
            "production_eligible": False, "evidence": evidence, "market_context": context,
            "snapshot_id": snapshot["snapshot_id"], "closed_at": closed[-1].isoformat()}
