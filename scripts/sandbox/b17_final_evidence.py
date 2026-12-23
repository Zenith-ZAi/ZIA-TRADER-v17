#!/usr/bin/env python3
"""B17 final evidence: certified local history only; no fitting/promotion/network."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402
from core.backtest_engine import BacktestEngine  # noqa: E402
from core.performance_evidence import CATEGORIES, combine_evidence, performance_evidence  # noqa: E402
from core.strategy_validation import chronological_splits, load_certified_market_file, real_market_replay_audit  # noqa: E402

MANIFEST = "data/manifests/binance_spot_1h_2022-01_2025-11.json"


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    return value


def save(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(json_safe(payload), indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def log(message: str) -> None:
    print(f"{datetime.now(timezone.utc).isoformat()} {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="docs/evidence/b17_final")
    parser.add_argument("--symbols", nargs="+", default=["BTCUSDT", "ETHUSDT"])
    parser.add_argument("--max-bars", type=int, default=None, help="Explicit non-final smoke limit; never default")
    args = parser.parse_args()
    output = (ROOT / args.output_dir).resolve()
    if ROOT not in output.parents:
        raise ValueError("output-dir precisa permanecer no repositório")
    output.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    all_splits, audits, reports = [], [], []
    split_reports, runs = {}, []
    for symbol in args.symbols:
        log(f"Carregando e certificando {symbol}; sem rede")
        frame, provenance = load_certified_market_file(MANIFEST, symbol)
        if args.max_bars:
            frame = frame.iloc[-args.max_bars:].copy(deep=True)
            provenance = {**provenance, "rows": len(frame), "gaps": int(((frame.index[1:] - frame.index[:-1]) != __import__("pandas").Timedelta(hours=1)).sum()),
                          "smoke_subset": True, "not_final_evidence": True, "subset_sha256": None}
            from core.strategy_validation import canonical_market_fingerprint
            provenance["subset_sha256"] = canonical_market_fingerprint(frame)
        splits = chronological_splits(frame, symbol=symbol, provenance=provenance, ratios=(.60, .20, .20), gap_bars=3, label_horizon=3)
        log(f"{symbol}: train={len(splits.train)} validation={len(splits.validation)} test={len(splits.test)}")
        audit = real_market_replay_audit(splits, rows_per_split=120)
        audits.append(audit)
        split_evidence = splits.to_dict()
        all_splits.append(split_evidence)
        split_reports[symbol] = {}
        for split_name, split_frame in splits.frames().items():
            log(f"Executando {symbol}/{split_name}; pesos fixos, sem DB, sem ordens reais")
            settings = Settings(ENVIRONMENT="development", BINANCE_MODE="simulated", LIVE_TRADING_ENABLED=False,
                                LIVE_MODE=False, AUTONOMOUS_TRADING_ENABLED=False,
                                NEURAL_MODELS_ENABLED=False, BACKTEST_USE_ENSEMBLE=False,
                                PULLBACK_STRATEGY_ENABLED=False, PATTERN_MEMORY_ENABLED=False,
                                REFINED_DECISION_PERSISTENCE_ENABLED=True,
                                FRICTION_ENABLED=True, FRICTION_SLEEP_ENABLED=False, FRICTION_SEED=42,
                                FRICTION_COMMISSION_RATE=.0005, FRICTION_SPREAD_PRICE=.01, FRICTION_TICK_SIZE=.01,
                                BACKTEST_FEE_RATE=.001, MIN_CONFIDENCE_THRESHOLD=.55,
                                BACKTEST_MAX_VOLATILITY=1.0)
            engine = BacktestEngine(settings, None)
            before = dict(settings.ENSEMBLE_WEIGHTS)
            run_start = time.perf_counter()
            try:
                result = asyncio.run(engine.run(f"{symbol[:-4]}/USDT", split_frame, strategy_name="technical_structural_replay"))
            except Exception as exc:
                log(f"FALHA {symbol}/{split_name}: {type(exc).__name__}: {exc}")
                raise
            compute_ms = (time.perf_counter() - run_start) * 1000
            assert dict(settings.ENSEMBLE_WEIGHTS) == before, "pesos alterados sem autorização"
            assert result["status"] == "ok", result
            evidence = performance_evidence(result, [], category="historical_market_replay", compute_latency_ms=compute_ms)
            evidence.update(symbol=symbol, split=split_name, dataset_sha256=provenance["dataset_sha256"],
                            strategy="technical_structural_replay", model_weights_updated=False,
                            production_eligible=False, smoke_subset=bool(args.max_bars),
                            backtest_summary={k: result.get(k) for k in ("status", "trades_executed", "total_pnl", "return_pct", "maximum_drawdown", "total_fees", "friction_enabled", "ensemble_enabled", "model_vote_status_counts", "signal_quality", "pattern_rejections")},
                            provenance=provenance, latency_scope="replay_compute_not_exchange_latency")
            evidence["backtest_summary"]["evaluation_audit"] = result["evaluation_audit"]
            split_reports[symbol][split_name] = evidence
            reports.append(evidence)
            run = {"symbol": symbol, "split": split_name, "status": "PASSED", "seconds": compute_ms / 1000,
                   "trades": result["trades_executed"], "pnl": result["total_pnl"], "fees": result["total_fees"],
                   "dataset_sha256": provenance["dataset_sha256"], "weights_updated": False}
            runs.append(run)
            save(output / "real_market_backtests.json", {"schema_version": "b17_5_backtest_runs_v1", "category": "historical_market_replay",
                 "runs": runs, "complete": False, "limitations": ["Progress evidence; final_status not written until all symbols complete.",
                 "Technical structural replay, not B15/B16 full-model historical evidence."]})
            log(f"Concluído {symbol}/{split_name}: {result['trades_executed']} trades, {compute_ms / 1000:.1f}s")
    strategy = {"schema_version": "b17_3_strategy_validation_final_v1", "generated_at": datetime.now(timezone.utc).isoformat(),
                "splits": all_splits, "replay_audits": audits, "weights_updated": False,
                "model_fitting_or_promotion": False, "remote_calls": 0, "production_eligible": False,
                "limitations": ["Sandbox splits are certified but test data are not used to fit/promote weights.",
                                "A gap count is reported, not gap-filled.", "Spread/slippage are simulated parameters."]}
    save(output / "strategy_validation.json", strategy)
    save(output / "performance_evidence.json", {"schema_version": "b17_5_performance_final_v1", "generated_at": datetime.now(timezone.utc).isoformat(),
         "categories": {category: {"reports": [r for r in reports if r["category"] == category]} for category in CATEGORIES},
         "historical_market_replay": combine_evidence(reports) if reports else None,
         "no_cross_category_aggregation": True, "full_b15_b16_historical_evaluation": "NOT_RUN",
         "integration_lifecycle_evidence": "tests/test_b17_4_integrated_pipeline.py; controlled model vote, real Gates/OrderManager/virtual broker/ledger",
         "limitations": ["Backtest technical structural only; real RiskAI/Gates are not evaluated in these structural runs, so rejection rates are null.",
                         "Aggregate P&L is a sum of isolated replays, not a single compounded account return.",
                         "Backtest technical structural only; no claim that this is live/live-simulated/testnet performance.",
                         "No advanced geometric chart pattern recognition yet; B15 candle context is not applied in these structural backtests.",
                         "Controlled B17.4 E2E evidence is not merged with historical replay P&L.",
                         "Operational VPS/Testnet latency/soak requirements remain unverified."]})
    final = {"schema_version": "b17_final_status_v1", "generated_at": datetime.now(timezone.utc).isoformat(),
             "sandbox_b17_engineering": "VALIDATED_SCOPE", "production": "BLOCKED", "commit_or_deploy": "NOT_PERFORMED",
             "symbols": args.symbols, "evaluations": len(runs), "failed": 0, "all_runs": runs,
             "weights_updated": False, "orders_sent_real": 0, "orders_sent_testnet": 0,
             "real_market_backtest_pnl": sum(r["pnl"] for r in runs),
             "smoke_subset": bool(args.max_bars), "elapsed_seconds": time.perf_counter() - started,
             "blockers": ["Real model approval/training and VPS qualification", "Testnet operational soak/latency validation",
                          "Continuous live-market shadow evidence", "Backup/restore/operational approvals and explicit production authorization"],
             "limitations": ["Only Sandbox engineering logic was tested. No production approval or profitability claim."]}
    if args.max_bars:
        final["sandbox_b17_engineering"] = "SMOKE_ONLY_NOT_FINAL"
    save(output / "final_status.json", final)
    log(f"Evidência final concluída: {len(runs)} runs; {final['elapsed_seconds']:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
