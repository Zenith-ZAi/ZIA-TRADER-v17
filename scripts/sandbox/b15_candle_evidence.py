"""B15 historical candle refinement evidence; no orders, PnL or model training."""
from __future__ import annotations

import hashlib
import json
import subprocess
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path

from core.candle_analysis import analyze_candles
from core.historical_replay import load_ohlcv_csv

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/evidence/b15"
OUT.mkdir(parents=True, exist_ok=True)
SOURCES = {
    "yahoo_api_historical_proxy": "data/replay/b14/btc_usd_60m_api_raw.csv",
    "binance_historical_archive": "data/replay/b14/binance_btcusdt_60m_last120.csv",
}


def main():
    reports = []
    for source, relative in SOURCES.items():
        path = ROOT / relative
        frame, _ = load_ohlcv_csv(path)
        events = []
        for timestamp, _row in frame.tail(120).iterrows():
            # Full prefix is supplied; only candles closed by as_of may be used.
            result = analyze_candles(frame.loc[:timestamp], "1h", as_of=(timestamp.to_pydatetime() + timedelta(hours=1)))
            events.append({"candle_open": timestamp.isoformat(), "as_of": (timestamp.to_pydatetime() + timedelta(hours=1)).isoformat(), **result})
        counts = Counter(event["status"] for event in events)
        patterns = Counter(pattern["name"] for event in events for pattern in event["patterns"])
        actions = Counter(event["action"] for event in events)
        report = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(), "code_version": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "dataset_id": f"{source}:sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}", "model_id": None,
            "execution_mode": "historical_candle_analysis_only", "scenario": "120_closed_causal_candles",
            "expected": "no future leakage; explicit quality failures; no execution authority",
            "actual": {"events": len(events), "statuses": dict(counts), "actions": dict(actions), "patterns": dict(patterns), "execution_authorized_count": sum(event["execution_authorized"] for event in events), "orders_sent": sum(event["orders_sent"] for event in events), "complete_feature_rows": sum(bool(event["indicators"]) for event in events), "observations": events},
            "result": "PASSED" if len(events) == 120 and not counts.get("bad_indicators") and not any(event["execution_authorized"] for event in events) else "FAILED",
            "errors": [], "limitations": ["Candle context is not a trading backtest or edge/PnL evidence", "Yahoo USD proxy is distinct from Binance USDT", "Patterns are non-directional and require backend authorization", "No model promotion, financial order or production execution"],
        }
        (OUT / f"{source}_candle_analysis.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
        reports.append(report)
        print(json.dumps({"source": source, "events": len(events), "statuses": dict(counts), "actions": dict(actions), "patterns": dict(patterns), "result": report["result"]}, ensure_ascii=False))
    assert all(report["result"] == "PASSED" for report in reports)


if __name__ == "__main__":
    main()
