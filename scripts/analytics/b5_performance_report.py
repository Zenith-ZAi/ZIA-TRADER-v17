"""Relatório de performance B5 a partir do ledger de posições (dados reais).

Fonte: ``position_ledger_v1`` e ``position_fill_v1``. Nenhum número é
fabricado: se não houver fills, o relatório sai com ``samples=0`` e
``status=INSUFFICIENT_DATA``. Adaptive Kelly permanece desabilitado até haver
amostra mínima de 30 trades fechados e 100 fills.

Uso:
    python scripts/analytics/b5_performance_report.py \
        --database-url sqlite:////tmp/zia_b5_testnet_evidence.db \
        --account b5-testnet-evidence --json-out /tmp/b5_performance.json
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

os.environ.setdefault("LIVE_TRADING_ENABLED", "false")
os.environ.setdefault("LIVE_KILL_SWITCH", "true")
os.environ.setdefault("SHADOW_MODE_ENABLED", "true")

from sqlalchemy import select  # noqa: E402

from database import PositionFillV1  # noqa: E402
from database_manager import DatabaseManager  # noqa: E402

MIN_CLOSED_TRADES_FOR_KELLY = 30
MIN_FILLS_FOR_KELLY = 100


def _round(value: Optional[float], digits: int = 8) -> Optional[float]:
    return None if value is None else round(float(value), digits)


def _max_drawdown(series: List[float]) -> float:
    peak = 0.0
    worst = 0.0
    for value in series:
        peak = max(peak, value)
        worst = min(worst, value - peak)
    return worst


def _kelly(win_rate: float, payoff_ratio: Optional[float], closed_trades: int, fills: int) -> Dict[str, Any]:
    if closed_trades < MIN_CLOSED_TRADES_FOR_KELLY or fills < MIN_FILLS_FOR_KELLY:
        return {
            "enabled": False,
            "status": "DISABLED_INSUFFICIENT_SAMPLES",
            "required_closed_trades": MIN_CLOSED_TRADES_FOR_KELLY,
            "required_fills": MIN_FILLS_FOR_KELLY,
            "observed_closed_trades": closed_trades,
            "observed_fills": fills,
        }
    if not payoff_ratio or payoff_ratio <= 0:
        return {"enabled": False, "status": "DISABLED_NO_PAYOFF_RATIO"}
    raw = win_rate - (1.0 - win_rate) / payoff_ratio
    return {
        "enabled": raw > 0,
        "status": "ENABLED" if raw > 0 else "DISABLED_NEGATIVE_EDGE",
        "raw_kelly": _round(raw, 6),
        "half_kelly_capped": _round(min(max(raw / 2.0, 0.0), 0.25), 6),
        "cap": 0.25,
    }


def build_report(database_url: str, account_id: str) -> Dict[str, Any]:
    db = DatabaseManager(database_url)
    session = db.SessionLocal()
    try:
        rows = session.execute(
            select(PositionFillV1)
            .where(PositionFillV1.account_id == account_id)
            .order_by(PositionFillV1.filled_at, PositionFillV1.id)
        ).scalars().all()
        fills = [
            {
                "action": row.action,
                "symbol": row.symbol,
                "quantity": float(row.quantity),
                "price": float(row.price),
                "fee": float(row.fee),
                "realized_pnl": float(row.realized_pnl),
                "filled_at": row.filled_at.isoformat() if row.filled_at else None,
                "order_id": row.order_id,
            }
            for row in rows
        ]
    finally:
        session.close()

    exits = [f for f in fills if f["realized_pnl"] != 0.0 or f["action"] == "sell"]
    entries = [f for f in fills if f["action"] == "buy"]
    wins = [f["realized_pnl"] for f in exits if f["realized_pnl"] > 0]
    losses = [f["realized_pnl"] for f in exits if f["realized_pnl"] < 0]
    net_pnl = sum(f["realized_pnl"] for f in exits)
    fees = sum(f["fee"] for f in fills)
    closed_trades = len(exits)
    win_rate = (len(wins) / closed_trades) if closed_trades else None
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else None
    profit_factor_note = (
        "undefined_no_losses" if gross_loss == 0 and gross_profit > 0
        else ("undefined_no_trades" if closed_trades == 0 else None)
    )
    avg_win = (gross_profit / len(wins)) if wins else None
    avg_loss = (sum(losses) / len(losses)) if losses else None
    expectancy = (net_pnl / closed_trades) if closed_trades else None
    payoff_ratio = (avg_win / abs(avg_loss)) if avg_win and avg_loss else None

    cumulative: List[float] = []
    running = 0.0
    for fill in exits:
        running += fill["realized_pnl"]
        cumulative.append(running)

    first_entry = entries[0] if entries else None
    last_exit = exits[-1] if exits else None
    buy_hold_pnl = None
    if first_entry and last_exit and first_entry["symbol"] == last_exit["symbol"]:
        notional = first_entry["quantity"] * first_entry["price"]
        buy_hold_pnl = (last_exit["price"] / first_entry["price"] - 1.0) * notional

    report: Dict[str, Any] = {
        "schema": "b5-performance-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "account_id": account_id,
        "source": "position_ledger_v1 + position_fill_v1",
        "status": "OK" if fills else "INSUFFICIENT_DATA",
        "samples": {
            "fills": len(fills),
            "entries": len(entries),
            "exits": closed_trades,
            "symbols": sorted({f["symbol"] for f in fills}),
        },
        "pnl": {
            "net_realized_pnl_quote": _round(net_pnl),
            "gross_profit": _round(gross_profit),
            "gross_loss": _round(-gross_loss),
            "fees_paid_quote": _round(fees),
            "fee_share_of_gross_abs": _round(fees / (gross_profit + gross_loss), 6)
            if (gross_profit + gross_loss) > 0 else None,
            "max_drawdown_quote": _round(_max_drawdown(cumulative)),
        },
        "quality": {
            "win_rate": _round(win_rate, 6),
            "profit_factor": _round(profit_factor, 6),
            "profit_factor_note": profit_factor_note,
            "expectancy_per_trade_quote": _round(expectancy),
            "average_win_quote": _round(avg_win),
            "average_loss_quote": _round(avg_loss),
            "payoff_ratio": _round(payoff_ratio, 6),
        },
        "benchmarks": {
            "hold_zero_exposure_pnl_quote": 0.0,
            "buy_and_hold_same_window_pnl_quote": _round(buy_hold_pnl),
            "strategy_minus_buy_and_hold_quote": _round(net_pnl - buy_hold_pnl)
            if buy_hold_pnl is not None else None,
            "note": "buy-and-hold usa o primeiro preço de entrada e o último preço de saída dos fills registrados.",
        },
        "adaptive_kelly": _kelly(win_rate or 0.0, payoff_ratio, closed_trades, len(fills)),
        "fills": fills,
        "limitations": [
            "Amostra restrita ao ambiente/execução registrados; não representa backtest histórico.",
            "P&L realizado já é líquido de taxa de entrada rateada e taxa de saída.",
            "Métricas de risco usam apenas P&L realizado; não incluem P&L não realizado.",
        ],
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", "sqlite:////tmp/zia_b5_testnet_evidence.db"))
    parser.add_argument("--account", default=os.getenv("B5_ACCOUNT_ID", "b5-testnet-evidence"))
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()
    report = build_report(args.database_url, args.account)
    payload = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
