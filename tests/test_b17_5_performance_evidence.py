"""B17.5: deterministic performance metrics, not claims of profitability."""
from __future__ import annotations

import json
import math

import pytest

from core.performance_evidence import CATEGORIES, combine_evidence, performance_evidence


def traces():
    return [
        {"decision": "BUY", "action": "buy", "candidate_action": "buy", "timestamp": "2026-01-01T01:00:00+00:00",
         "market_regime": "bullish", "model_outputs": {"status": "ready", "action": "buy"}, "gate_results": {"data_quality": {"passed": True}}},
        {"decision": "SELL", "action": "sell", "candidate_action": "sell", "timestamp": "2026-01-01T02:00:00+00:00",
         "market_regime": "bearish", "model_outputs": {"status": "ready", "action": "hold"}, "gate_results": {}},
        {"decision": "HOLD", "action": "hold", "candidate_action": "hold", "timestamp": "2026-01-01T03:00:00+00:00"},
        {"decision": "BLOCKED", "action": "buy", "candidate_action": "buy", "timestamp": "2026-01-01T04:00:00+00:00",
         "model_outputs": {"status": "invalid_output", "action": "hold"}, "gate_results": {"data_quality": {"passed": False}}},
    ]


def result():
    return {"initial_capital": 10000, "final_capital": 10040, "maximum_drawdown": -.02,
            "trades": [{"pnl": 30, "fees": 3, "entry_index": "2026-01-01T02:00:00+00:00"},
                       {"pnl": -10, "fees": 1, "entry_index": "2026-01-01T03:00:00+00:00"},
                       {"pnl": 20, "fees": 2, "entry_index": "unknown"}]}


def test_metric_definitions_match_independent_arithmetic_and_json_contract():
    report = performance_evidence(result(), traces(), category="synthetic_controlled", compute_latency_ms=200)
    assert report["closed_directional_trades"] == 3 and report["winning_trades"] == 2
    assert report["win_rate"] == pytest.approx(2 / 3)
    assert report["false_signal_rate"] == pytest.approx(1 / 3)
    assert report["net_expectancy"] == pytest.approx(40 / 3)
    assert report["profit_factor"] == pytest.approx(50 / 10)
    assert report["net_simulated_return"] == pytest.approx(.004)
    assert report["maximum_drawdown"] == pytest.approx(-.02)
    assert report["evaluated_signals"] == 4
    assert report["buy_sell_hold_distribution"] == {"BUY": 1, "SELL": 1, "HOLD": 1, "BLOCKED": 1}
    assert report["risk_rejections"] == 1 and report["risk_rejection_rate"] == pytest.approx(1 / 3)
    assert report["model_agreement_rate"] == pytest.approx(1 / 3)
    assert report["data_quality_failures"] == 1
    assert report["replay_decision_compute_ms"] == pytest.approx(50)
    assert report["operational_execution_latency_ms"] is None
    assert report["profitability_claim"] is False and report["production_eligible"] is False
    assert report["strategy_by_regime"]["bullish"]["net_pnl"] == pytest.approx(30)
    assert report["strategy_by_regime"]["bearish"]["net_pnl"] == pytest.approx(-10)
    assert report["strategy_by_regime"]["unknown"]["trades"] == 1
    assert math.isfinite(json.loads(json.dumps(report, allow_nan=False))["net_expectancy"])


def test_no_trades_does_not_invent_win_rate_or_return():
    report = performance_evidence({"initial_capital": 10000, "final_capital": 10000}, [], category="historical_market_replay")
    assert report["closed_directional_trades"] == 0
    assert report["win_rate"] is None and report["false_signal_rate"] is None
    assert report["net_expectancy"] is None and report["net_simulated_return"] == 0
    json.dumps(report, allow_nan=False)


def test_no_losses_profit_factor_is_unbounded_not_infinity_json():
    report = performance_evidence({"trades": [{"pnl": 10, "fees": 1}]}, [], category="synthetic_controlled")
    assert report["profit_factor"] is None and report["profit_factor_unbounded"] is True
    assert json.loads(json.dumps(report, allow_nan=False))["profit_factor"] is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), None, "invalid"])
def test_non_finite_backtest_values_never_enter_json_evidence(bad):
    report = performance_evidence({"trades": [{"pnl": bad}], "initial_capital": bad, "final_capital": bad, "maximum_drawdown": bad}, traces(), category="historical_market_replay", compute_latency_ms=bad)
    assert report["replay_compute_latency_ms"] is None and report["replay_decision_compute_ms"] is None
    json.dumps(report, allow_nan=False)


def test_categories_are_explicit_and_mixing_is_refused():
    with pytest.raises(ValueError, match="categoria"):
        performance_evidence({}, [], category="real_money_live")
    synthetic = performance_evidence(result(), traces(), category="synthetic_controlled")
    historical = performance_evidence(result(), traces(), category="historical_market_replay")
    with pytest.raises(ValueError, match="categorias diferentes"):
        combine_evidence([synthetic, historical])
    combined = combine_evidence([historical, historical])
    assert combined["category"] == "historical_market_replay"
    assert combined["counts"]["evaluated_signals"] == 8
    assert combined["counts"]["closed_directional_trades"] == 6
    assert combined["counts"]["win_rate"] == pytest.approx(2 / 3)
    assert combined["counts"]["profit_factor"] == pytest.approx(5)
    zero = performance_evidence({"trades": [{"pnl": 0, "fees": 1}, {"pnl": 10, "fees": 1}]}, [], category="synthetic_controlled")
    assert zero["false_signal_rate"] == pytest.approx(.5)
    assert zero["profit_factor_unbounded"] is True
    assert zero["profit_factor"] is None
    assert combined["profitability_claim"] is False
    json.dumps(combined, allow_nan=False)


def test_explicit_causal_audit_is_counted_and_unmeasured_risk_gates_are_null():
    payload = result()
    payload["trades"][0]["market_regime"] = "bullish"
    payload["evaluation_audit"] = {
        "source": "in_memory_causal_backtest_counters", "evaluated_decisions": 100,
        "decision_distribution": {"BUY": 40, "SELL": 20, "HOLD": 40, "BLOCKED": 0},
        "directional_candidates": 60, "risk_gates_evaluated": False,
        "strategy_signal_counts_by_regime": {"bullish": {"evaluated": 100, "buy": 40, "sell": 20, "hold": 40}},
    }
    report = performance_evidence(payload, [], category="historical_market_replay", compute_latency_ms=1000)
    assert report["evaluated_signals"] == 100
    assert report["buy_sell_hold_distribution"] == payload["evaluation_audit"]["decision_distribution"]
    assert report["replay_decision_compute_ms"] == pytest.approx(10)
    assert report["risk_rejection_rate"] is None and report["risk_rejections"] is None
    assert report["risk_gates_evaluated"] is False
    assert report["strategy_by_regime"]["bullish"]["signal_counts"]["buy"] == 40
    payload["evaluation_audit"]["evaluated_decisions"] = 99
    with pytest.raises(ValueError, match="inconsistente"):
        performance_evidence(payload, [], category="historical_market_replay")
    payload["evaluation_audit"]["evaluated_decisions"] = 100
    payload["evaluation_audit"]["source"] = "invented"
    with pytest.raises(ValueError, match="causal"):
        performance_evidence(payload, [], category="historical_market_replay")
