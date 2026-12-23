"""B17.2 decision trace: explicit evidence, never an order authorization.

BUY/SELL mean a directional candidate, not a completed trade. HOLD means no
actionable candidate; BLOCKED means a candidate failed or could not complete
evidence/Gates. Every persisted trace explicitly has execution_authorized=False
and orders_sent=0; the existing OrderManager remains the execution authority.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from ai.refined_features import RefinedFeatureSet, build_refined_features, deterministic_json_hash

DECISION_TRACE_SCHEMA_VERSION = "b17_2_decision_trace_v1"
CONFIDENCE_SEMANTICS = "uncalibrated_evidence_strength_not_probability"
REQUIRED_GATE_NAMES = (
    "data_quality", "model_vote", "model_approval", "strategy_signal", "pullback",
    "pattern_memory", "event_guard", "multi_timeframe", "news", "pre_market",
    "risk", "trend_alignment", "microstructure", "circuit_breaker",
)
MAX_TRACE_BYTES = 65536


def _text(value: Any, limit: int = 500) -> str:
    return str(value or "")[:limit]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _utc(value: datetime | None) -> datetime:
    current = value or datetime.now(timezone.utc)
    return current.astimezone(timezone.utc) if current.tzinfo else current.replace(tzinfo=timezone.utc)


def _bounded(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "<bounded>"
    if isinstance(value, Mapping):
        return {str(key)[:100]: _bounded(item, depth + 1) for key, item in list(value.items())[:100]}
    if isinstance(value, (list, tuple)):
        return [_bounded(item, depth + 1) for item in value[:32]]
    if isinstance(value, datetime):
        return _utc(value).isoformat()
    if isinstance(value, (float, int)):
        return value if math.isfinite(float(value)) else None
    if value is None or isinstance(value, bool):
        return value
    return str(value)[:1000]


def _signal_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    return _bounded(value) if isinstance(value, Mapping) else {}


def _gate(passed: bool, reason: str) -> dict[str, Any]:
    return {"passed": passed is True, "reason": _text(reason)}


def gate_evidence(values: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Unknown/missing gates are blocking; truthy non-bools do not pass."""
    source = values if isinstance(values, Mapping) else {}
    result = {}
    for name in REQUIRED_GATE_NAMES:
        value = source.get(name)
        if isinstance(value, Mapping) and value.get("not_applicable") is True:
            result[name] = {"passed": None, "not_applicable": True, "reason": _text(value.get("reason") or "não aplicável neste modo")}
        else:
            reason = "gate indisponível/não aprovado" if name not in source else ("aprovado" if value is True else "gate não aprovado")
            result[name] = _gate(value is True, reason)
    return result


def blocking_gates(gates: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return [name for name in REQUIRED_GATE_NAMES
            if gates.get(name, {}).get("passed") is not True and gates.get(name, {}).get("not_applicable") is not True]


def classify_decision(action: str, gates: Mapping[str, Mapping[str, Any]], *, blocked: bool = False) -> str:
    requested = str(action or "hold").lower()
    if blocked:
        return "BLOCKED"
    if requested not in {"buy", "sell"}:
        return "HOLD"
    return "BLOCKED" if blocking_gates(gates) else requested.upper()


def _detected_patterns(strategy: Mapping[str, Any]) -> list[str]:
    patterns: list[str] = []
    candidate = strategy.get("patterns")
    if isinstance(candidate, list):
        for item in candidate[:32]:
            if isinstance(item, Mapping) and item.get("name"):
                patterns.append(_text(item["name"], 128))
            elif isinstance(item, str):
                patterns.append(_text(item, 128))
    pullback = strategy.get("pullback_signal")
    if isinstance(pullback, Mapping):
        for key in ("false_breakout", "breakout", "volume_confirmed", "trendline_touch", "exhaustion"):
            if pullback.get(key) is True:
                patterns.append(f"pullback:{key}")
    return list(dict.fromkeys(patterns))


def build_decision_trace(
    *,
    symbol: str,
    timeframe: str,
    observed_at: datetime | None = None,
    mode: str = "shadow",
    action: str = "hold",
    candidate_action: str | None = None,
    confidence: float = 0.0,
    market_regime: str | None = None,
    historical_data: pd.DataFrame | None = None,
    refined_features: RefinedFeatureSet | None = None,
    market_signal: Any = None,
    regime_info: Mapping[str, Any] | None = None,
    model_outputs: Mapping[str, Any] | None = None,
    strategy_evidence: Mapping[str, Any] | None = None,
    risk_assessment: Mapping[str, Any] | None = None,
    gates: Mapping[str, Any] | None = None,
    justification: list[str] | None = None,
    data_quality: Mapping[str, Any] | None = None,
    dataset_sha256: str | None = None,
    dataset_path: str | None = None,
    snapshot_id: str | None = None,
    feed_error: str | None = None,
) -> dict[str, Any]:
    observed = _utc(observed_at)
    signal = _signal_dict(market_signal)
    strategy = _bounded(dict(strategy_evidence or {}))
    if signal:
        strategy["market_signal"] = {key: signal.get(key) for key in ("action", "candidate_action", "score", "status", "reasons", "components")}
    features = refined_features
    feature_error = ""
    if features is None and historical_data is not None:
        try:
            features = build_refined_features(historical_data)
        except (ValueError, TypeError, OverflowError) as exc:
            feature_error = _text(exc)
    gate_results = gate_evidence(gates)
    if feed_error:
        gate_results["data_quality"] = _gate(False, feed_error)
    requested = str(action or "hold").lower()
    candidate = str(candidate_action or requested).lower()
    blocking = blocking_gates(gate_results)
    decision = classify_decision(requested, gate_results, blocked=bool(feed_error))
    regime = market_regime or (regime_info or {}).get("regime") or signal.get("regime") or "unknown"
    risk = _bounded(dict(risk_assessment or {}))
    outputs = _bounded(dict(model_outputs or {}))
    quality = _bounded(dict(data_quality or {}))
    closed_at = features.last_candle_closed_at if features else None
    if closed_at is None and isinstance(historical_data, pd.DataFrame) and not historical_data.empty:
        try:
            stamp = pd.Timestamp(historical_data.index[-1])
            closed_at = (stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")).isoformat()
        except (TypeError, ValueError):
            closed_at = None
    frame_hash = dataset_sha256
    if not frame_hash and isinstance(historical_data, pd.DataFrame) and not historical_data.empty:
        frame_hash = hashlib.sha256(historical_data.to_csv(index=True, date_format="%Y-%m-%dT%H:%M:%S.%fZ").encode("utf-8")).hexdigest()
    reasons = [_text(item) for item in (justification or signal.get("reasons") or [])][:64]
    reasons.extend(gate_results[name]["reason"] for name in blocking if name != "data_quality")
    reasons = list(dict.fromkeys(reasons))[:64]
    if blocking and not reasons:
        reasons = [f"gates bloqueantes: {', '.join(blocking)}"]
    record = {
        "schema_version": DECISION_TRACE_SCHEMA_VERSION,
        "trace_id": None,
        "snapshot_id": snapshot_id,
        "timestamp": observed.isoformat(),
        "symbol": _text(symbol, 64) or "unknown",
        "timeframe": _text(timeframe, 16) or "1h",
        "mode": _text(mode, 32),
        "decision": decision,
        "action": requested if requested in {"buy", "sell", "hold"} else "hold",
        "candidate_action": candidate if candidate in {"buy", "sell", "hold"} else "hold",
        "confidence": _number(confidence) or 0.0,
        "confidence_semantics": CONFIDENCE_SEMANTICS,
        "market_regime": _text(regime, 64),
        "detected_patterns": _detected_patterns(strategy),
        "indicator_values": {
            "price": _number(strategy.get("price")),
            "market_signal": {key: _number(signal.get("indicators", {}).get(key)) for key in
                              ("ema_fast", "ema_slow", "rsi", "atr_pct", "volume_ratio")},
        },
        "model_outputs": outputs,
        "strategy_evidence": strategy,
        "risk_assessment": risk,
        "decision_justification": reasons,
        "gate_results": gate_results,
        "blocking_gates": blocking,
        "not_applicable_gates": [name for name, result in gate_results.items() if result.get("not_applicable") is True],
        "data_provenance": {
            "dataset_path": dataset_path,
            "dataset_sha256": frame_hash,
            "last_candle_closed_at": closed_at,
            "rows": int(len(historical_data)) if isinstance(historical_data, pd.DataFrame) else 0,
            "quality": quality,
            "feature_error": feature_error,
        },
        "refinements": features.to_dict() if features else {"schema_version": None, "latest": None, "model_ready": False, "error": feature_error},
        "execution_authorized": False,
        "orders_sent": 0,
        "evaluation_stage": "pre_execution_evidence_only",
        "limitations": [
            "BUY/SELL são candidatos, não ordens executadas.",
            "Confiança não é probabilidade calibrada.",
            "Contexto refinado v3 exige novo artefato compatível e validação OOS; não altera pesos v2.",
            "Padrões gráficos geométricos nomeados permanecem ausentes; padrões de vela são somente leitura.",
        ],
    }
    # Retry of the same snapshot/evidence is the same trace, not a new record.
    # Different evidence (or a different snapshot_id) gets a different identity.
    identity = deterministic_json_hash(record)
    record["trace_id"] = f"trace_{identity[:32]}"
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_TRACE_BYTES:
        raise ValueError("registro de decisão excede limite de 64 KiB")
    record["record_hash"] = deterministic_json_hash({key: value for key, value in record.items() if key != "record_hash"})
    return record


def build_feed_blocked_trace(symbol: str, timeframe: str, reason: str, observed_at: datetime | None = None) -> dict[str, Any]:
    return build_decision_trace(
        symbol=symbol, timeframe=timeframe, observed_at=observed_at, mode="shadow",
        action="hold", candidate_action="hold", confidence=0.0, market_regime="unknown",
        feed_error=_text(reason),
        risk_assessment={"valid": False, "reason": _text(reason)},
        justification=["feed inválido/indisponível; nenhum candle ou sinal foi fabricado", _text(reason)],
    )
