#!/usr/bin/env python3
"""B5 — benchmark determinístico dos algoritmos de estratégia (sem ordens).

Avalia `calculate_market_signal` e `calculate_pullback_signal` em cenários
sintéticos de alta, baixa e lateral. O sinal é calculado somente com barras
fechadas até `i`; o retorno é o da barra seguinte, líquido de 10 bps por lado.
Não é backtest de produção nem evidência de lucratividade.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.market_signals import calculate_market_signal  # noqa: E402
from core.pullback_strategy import calculate_pullback_signal  # noqa: E402


def make_scenario(kind: str, rows: int = 320, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    index = pd.date_range("2026-01-01", periods=rows, freq="h", tz="UTC")
    drift, sigma = {
        "bull": (0.0008, 0.002),
        "bear": (-0.0008, 0.002),
        "sideways": (0.0, 0.003),
    }[kind]
    close = 100.0 * np.exp(np.cumsum(drift + sigma * rng.standard_normal(rows)))
    open_price = np.r_[100.0, close[:-1]]
    high = np.maximum(open_price, close) + np.abs(rng.standard_normal(rows)) * close * 0.001
    low = np.minimum(open_price, close) - np.abs(rng.standard_normal(rows)) * close * 0.001
    volume = 1000.0 * (0.8 + 0.4 * rng.random(rows))
    return pd.DataFrame(
        {"open": open_price, "high": high, "low": low, "close": close, "volume": volume},
        index=index,
    )


def _summary(actions: list[str], returns: list[float], cost_bps: float) -> dict:
    net = []
    for action, value in zip(actions, returns):
        direction = 1.0 if action == "buy" else -1.0 if action == "sell" else 0.0
        net.append(direction * value - (cost_bps / 10_000.0 if direction else 0.0))
    directional = [value for action, value in zip(actions, net) if action in {"buy", "sell"}]
    wins = [value for value in directional if value > 0]
    losses = [value for value in directional if value < 0]
    cumulative = np.cumsum(net) if net else np.array([0.0])
    peak = np.maximum.accumulate(cumulative)
    drawdown = float(np.min(cumulative - peak)) if len(cumulative) else 0.0
    return {
        "signals": len(actions),
        "buy": actions.count("buy"),
        "sell": actions.count("sell"),
        "hold": actions.count("hold"),
        "directional_accuracy": float(np.mean([value > 0 for value in directional])) if directional else None,
        "mean_net_return_bps": float(np.mean(directional) * 10_000.0) if directional else None,
        "total_net_return_bps": float(np.sum(net) * 10_000.0),
        "profit_factor": (sum(wins) / abs(sum(losses))) if losses and sum(losses) != 0 else None,
        "max_drawdown_bps": drawdown * 10_000.0,
    }


def evaluate(data: pd.DataFrame, cost_bps: float = 10.0) -> dict:
    close = data["close"].to_numpy(dtype=float)
    next_returns = close[1:] / close[:-1] - 1.0
    market_actions, pullback_actions = [], []
    market_returns, pullback_returns = [], []
    for i in range(35, len(data) - 1):
        window = data.iloc[:i + 1]
        signal = calculate_market_signal(window, min_confidence=0.70)
        market_actions.append(signal.action)
        market_returns.append(float(next_returns[i]))
        pullback = calculate_pullback_signal(window)
        pullback_actions.append(pullback.action)
        pullback_returns.append(float(next_returns[i]))
    return {
        "bars": len(data),
        "market_signal": _summary(market_actions, market_returns, cost_bps),
        "pullback": _summary(pullback_actions, pullback_returns, cost_bps),
        "buy_and_hold_return_bps": float((close[-1] / close[35] - 1.0) * 10_000.0),
        "note": "event study sintético; sinal em t, retorno de t para t+1; custo 10 bps por lado",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=320)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--json", dest="json_out", default="")
    args = parser.parse_args(argv)
    scenarios = {kind: make_scenario(kind, args.rows, args.seed) for kind in ("bull", "bear", "sideways")}
    report = {
        "status": "PASSED",
        "dataset": "synthetic deterministic scenarios",
        "seed": args.seed,
        "cost_bps_per_side": 10.0,
        "scenarios": {kind: evaluate(frame) for kind, frame in scenarios.items()},
        "repeat_identical": all(
            evaluate(scenarios[kind]) == evaluate(scenarios[kind]) for kind in scenarios
        ),
        "limitations": [
            "não é backtest de produção nem evidência de lucratividade",
            "sell é tratado como posição vendida no event study, não como Spot long-only",
            "não inclui slippage, liquidez ou impacto de mercado",
        ],
    }
    if not report["repeat_identical"]:
        report["status"] = "FAILED"
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    print(payload)
    if args.json_out:
        Path(args.json_out).write_text(payload + "\n", encoding="utf-8")
    return 0 if report["status"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
