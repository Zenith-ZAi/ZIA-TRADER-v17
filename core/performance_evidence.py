"""B17.5: auditable performance metrics, never a claim of future profitability."""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import numpy as np

CATEGORIES = ("synthetic_controlled", "historical_market_replay", "live_market_data_simulated_execution", "testnet_authorized_execution")
DEFINITIONS = {
    "false_signal_rate": "closed directional trades with net_pnl <= 0 / closed directional trades; HOLD is not a false trade",
    "win_rate": "closed directional trades with net_pnl > 0 / closed directional trades",
    "net_expectancy": "sum(net_pnl of closed trades) / closed trades; includes fees, not a probability",
    "profit_factor": "sum(positive net_pnl) / abs(sum(negative net_pnl)); undefined when no losses and reported as null",
    "net_simulated_return": "(final_capital / initial_capital - 1) for an isolated replay, never a live account return",
    "risk_rejection_rate": "BLOCKED traces with a buy/sell candidate / all directional candidate traces",
    "model_agreement_rate": "ready model votes matching decision.action / traces with a model-vote status; N/A excluded",
    "drawdown": "maximum peak-to-trough drawdown fraction from the replay equity curve",
    "decision_latency": "measured wall time / decisions for replay computation; operational VPS latency is not measured in Sandbox",
}


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _ratio(num: float, den: float) -> float | None:
    return num / den if den > 0 else None


def _safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value


def performance_evidence(result: dict[str, Any] | None, traces: list[dict[str, Any]], *, category: str,
                         compute_latency_ms: float | None = None) -> dict[str, Any]:
    if category not in CATEGORIES:
        raise ValueError("categoria de evidência desconhecida; nunca misturar execução real/virtual/sintética")
    result = result or {}
    traces = [trace for trace in traces if isinstance(trace, dict)]
    audit = result.get("evaluation_audit")
    if audit is not None:
        if not isinstance(audit, dict) or audit.get("source") != "in_memory_causal_backtest_counters":
            raise ValueError("evaluation_audit inválido; contagens precisam ser do backtest causal")
        distribution = audit.get("decision_distribution") or {}
        if not isinstance(distribution, dict) or set(distribution) != {"BUY", "SELL", "HOLD", "BLOCKED"} or any(not isinstance(v, int) or v < 0 for v in distribution.values()):
            raise ValueError("distribuição de decisões inválida")
        if audit.get("evaluated_decisions") != sum(distribution.values()):
            raise ValueError("contagem de decisões inconsistente")
    evaluated = int(audit["evaluated_decisions"]) if audit else len(traces)
    decisions = Counter(audit["decision_distribution"]) if audit else Counter(str(trace.get("decision") or "HOLD") for trace in traces)
    candidates = [trace for trace in traces if str(trace.get("action")) in {"buy", "sell"}]
    directional_candidates = [trace for trace in candidates if str(trace.get("candidate_action", trace.get("action"))) in {"buy", "sell"}]
    blocked_candidates = [trace for trace in candidates if trace.get("decision") == "BLOCKED"]
    failed_quality = [trace for trace in traces if (trace.get("gate_results") or {}).get("data_quality", {}).get("passed") is False]
    votes = [(trace.get("model_outputs") or {}) for trace in traces]
    votes = [vote for vote in votes if vote.get("status") not in {None, "not_applicable", ""}]
    agreement = [vote for vote, trace in zip(votes, [t for t in traces if (t.get("model_outputs") or {}).get("status") not in {None, "not_applicable", ""}])
                 if vote.get("status") == "ready" and vote.get("action") == trace.get("action")]
    trades = [trade for trade in result.get("trades", []) if isinstance(trade, dict) and _finite(trade.get("pnl")) is not None]
    profits = [float(t["pnl"]) for t in trades if float(t["pnl"]) > 0]
    losses = [float(t["pnl"]) for t in trades if float(t["pnl"]) <= 0]
    wins = len(profits)
    net_pnl = sum(float(t["pnl"]) for t in trades)
    fees = sum(float(t.get("fees", 0.0) or 0.0) for t in trades)
    initial, final = _finite(result.get("initial_capital")), _finite(result.get("final_capital"))
    initial = initial if initial is not None and initial > 0 else None
    # Derive regime performance from the decision that authorized each entry.
    by_timestamp = {trace.get("timestamp"): trace for trace in traces}
    regimes: dict[str, dict[str, float | int]] = {}
    for trade in trades:
        try:
            decision_at = (datetime.fromisoformat(str(trade["entry_index"])) - timedelta(hours=1)).isoformat()
            trace = by_timestamp.get(decision_at, {})
        except (KeyError, TypeError, ValueError):
            trace = {}
        name = str(trade.get("market_regime") or trace.get("market_regime") or "unknown")
        row = regimes.setdefault(name, {"trades": 0, "wins": 0, "net_pnl": 0.0})
        row["trades"] += 1
        row["wins"] += int(float(trade["pnl"]) > 0)
        row["net_pnl"] += float(trade["pnl"])
    for row in regimes.values():
        row["win_rate"] = _ratio(row["wins"], row["trades"])
        row["net_expectancy"] = _ratio(row["net_pnl"], row["trades"])
    if audit:
        for name, counts in (audit.get("strategy_signal_counts_by_regime") or {}).items():
            regimes.setdefault(name, {"trades": 0, "wins": 0, "net_pnl": 0.0})["signal_counts"] = dict(counts)
    latency = _finite(compute_latency_ms)
    output = {
        "schema_version": "b17_5_performance_evidence_v1", "category": category,
        "production_eligible": False, "profitability_claim": False,
        "evaluated_signals": evaluated,
        "buy_sell_hold_distribution": {name: decisions.get(name, 0) for name in ("BUY", "SELL", "HOLD", "BLOCKED")},
        "closed_directional_trades": len(trades), "winning_trades": wins, "losing_trades": len(losses),
        "win_rate": _ratio(wins, len(trades)), "false_signal_rate": _ratio(len(losses), len(trades)),
        "net_expectancy": _ratio(net_pnl, len(trades)) if trades else None,
        "profit_factor": _ratio(sum(profits), abs(sum(value for value in losses if value < 0))),
        "profit_factor_unbounded": bool(profits and not any(value < 0 for value in losses)),
        "gross_profit": sum(profits), "gross_loss": abs(sum(value for value in losses if value < 0)),
        "maximum_drawdown": _finite(result.get("maximum_drawdown", result.get("max_drawdown"))),
        "net_simulated_return": (final / initial - 1.0) if final is not None and initial is not None else None,
        "net_simulated_pnl": net_pnl if trades else (final - initial if final is not None and initial is not None else None),
        "total_fees": fees,
        "strategy_by_regime": dict(sorted(regimes.items())),
        "model_agreement_rate": None if audit else _ratio(len(agreement), len(votes)),
        "model_votes_evaluated": len(votes),
        "directional_candidates": int(audit["directional_candidates"]) if audit else len(directional_candidates),
        "risk_rejections": None if audit else len(blocked_candidates),
        "risk_rejection_rate": None if audit else _ratio(len(blocked_candidates), len(directional_candidates)),
        "data_quality_failures": None if audit else len(failed_quality),
        "data_quality_failure_rate": None if audit else _ratio(len(failed_quality), len(traces)),
        "evaluation_audit_source": audit.get("source") if audit else "decision_traces",
        "risk_gates_evaluated": bool(audit.get("risk_gates_evaluated")) if audit else None,
        "model_gates_evaluated": bool(audit.get("model_gates_evaluated")) if audit else None,
        "replay_compute_latency_ms": latency,
        "replay_decision_compute_ms": latency / evaluated if latency is not None and evaluated else None,
        "operational_execution_latency_ms": None,
        "latency_note": "Operational VPS/Testnet latency is not measured in Sandbox; replay compute time is not exchange latency.",
        "definitions": DEFINITIONS,
        "limitations": ["No profitability claim from backtest or synthetic evidence.",
                         "Model agreement uses existing vote outputs; confidence is not calibrated probability.",
                         "Kelly/period-risk verification remains fail-closed until verified equity/trade evidence exists."],
    }
    return _safe(output)


def combine_evidence(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Reject category mixing; sum counts while leaving ratios derived from counts."""
    if not reports or any(report.get("category") not in CATEGORIES for report in reports):
        raise ValueError("relatórios precisam de categoria explícita")
    categories = {report["category"] for report in reports}
    if len(categories) != 1:
        raise ValueError("categorias diferentes não podem ser agregadas em uma evidência de performance")
    combined = Counter()
    regimes = {}
    trades = 0
    for report in reports:
        for key in ("evaluated_signals", "winning_trades", "losing_trades", "model_votes_evaluated",
                    "directional_candidates"):
            combined[key] += int(report.get(key) or 0)
        trades += int(report.get("closed_directional_trades") or 0)
        for name, row in report.get("strategy_by_regime", {}).items():
            target = regimes.setdefault(name, {"trades": 0, "wins": 0, "net_pnl": 0.0})
            target["trades"] += int(row["trades"]); target["wins"] += int(row["wins"]); target["net_pnl"] += float(row["net_pnl"])
            if "signal_counts" in row:
                signals = target.setdefault("signal_counts", {"evaluated": 0, "buy": 0, "sell": 0, "hold": 0})
                for key in signals:
                    signals[key] += int(row["signal_counts"].get(key, 0))
    for row in regimes.values():
        row["win_rate"] = _ratio(row["wins"], row["trades"]); row["net_expectancy"] = _ratio(row["net_pnl"], row["trades"])
    latency = sum(float(r["replay_compute_latency_ms"]) for r in reports if r.get("replay_compute_latency_ms") is not None)
    combined["closed_directional_trades"] = trades
    combined["win_rate"] = _ratio(combined["winning_trades"], trades)
    combined["false_signal_rate"] = _ratio(combined["losing_trades"], trades)
    combined["gross_profit"] = sum(float(r.get("gross_profit") or 0) for r in reports)
    combined["gross_loss"] = sum(float(r.get("gross_loss") or 0) for r in reports)
    combined["profit_factor"] = _ratio(combined["gross_profit"], combined["gross_loss"])
    combined["risk_rejection_rate"] = None
    combined["model_agreement_rate"] = _ratio(sum((r.get("model_agreement_rate") or 0) * (r.get("model_votes_evaluated") or 0) for r in reports), combined["model_votes_evaluated"])
    combined["data_quality_failure_rate"] = None
    combined["strategy_signal_distribution"] = {
        name: sum(r.get("buy_sell_hold_distribution", {}).get(name, 0) for r in reports)
        for name in ("BUY", "SELL", "HOLD", "BLOCKED")
    }
    combined["replay_compute_latency_ms"] = latency if reports else None
    combined["strategy_by_regime"] = dict(sorted(regimes.items()))
    return _safe({"schema_version": "b17_5_aggregated_counts_v1", "category": categories.pop(),
                  "reports": len(reports), "counts": dict(combined), "production_eligible": False,
                  "profitability_claim": False,
                  "note": "Count-weighted aggregation within one evidence category only; no mixed-category performance."})
