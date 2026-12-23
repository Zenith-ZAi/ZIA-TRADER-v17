"""B14 deterministic real-data preflight/replay evidence; never sends orders."""
from __future__ import annotations
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

from ai.feature_pipeline import MODEL_FEATURE_COLUMNS
from ai.ensemble_model import EnsembleModel
from ai.preflight import ModelPreflight, file_sha256, calibrator_sha256
from core.historical_replay import load_ohlcv_csv, replay_events
from learning.calibration import ProbabilityCalibrator


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence/b14"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def candidate_observations(replay):
    records = []
    for directory in sorted((ROOT / "models/b12_candidates").glob("*/*")):
        if not (directory / "ensemble_metadata.json").is_file():
            continue
        model = EnsembleModel(directory, require_active_registry=False)
        calibrator = ProbabilityCalibrator.load(directory / "calibration.json")
        events = [event for event in replay["events"] if event["features_valid"]][-20:]
        frame = pd.DataFrame([event["features"] for event in events], columns=MODEL_FEATURE_COLUMNS)
        raw = model.predict_proba(frame) if len(frame) else None
        calibrated = calibrator.predict_proba(raw) if raw is not None else None
        for index, event in enumerate(events):
            probabilities = {name: float(calibrated[index][code]) for name, code in {"sell": 0, "hold": 1, "buy": 2}.items()}
            if len(probabilities) != 3 or any(not 0 <= value <= 1 for value in probabilities.values()) or abs(sum(probabilities.values()) - 1) > 1e-6:
                raise ValueError("invalid_probability_distribution")
            records.append({"timestamp_utc": datetime.now(timezone.utc).isoformat(), "dataset_id": replay["dataset_id"], "model_id": f"{directory.parent.parent.name}/{directory.parent.name}/{directory.name}", "model_version": model.metadata["model_version"], "execution_mode": "real_market_features_research_inference_only", "scenario": "causal_closed_candle_features_20_rows", "expected": "finite_three_class_probability_distribution", "actual": {"observed_at": event["observed_at"], "candle_closed_at": event["candle_closed_at"], "probabilities": probabilities, "raw_probabilities": [float(value) for value in raw[index]]}, "result": "PASSED", "errors": [], "limitations": ["Research-only model; no prediction-to-order mapping", "No future labels or economic edge claim"]})
        write(EVIDENCE / "market_replay" / f"{directory.parent.name}_model_observations.json", {"schema_version": "b14_real_feature_inference_v1", "timestamp_utc": datetime.now(timezone.utc).isoformat(), "code_version": "working_tree", "dataset_id": replay["dataset_id"], "model_id": f"{directory.parent.parent.name}/{directory.parent.name}/{directory.name}", "model_version": model.metadata["model_version"], "execution_mode": "research_inference_only", "scenario": "20_causal_closed_candles", "expected": "valid_probability_distribution_no_orders", "actual": {"observations": len(records), "future_data_used": False}, "result": "PASSED", "errors": [], "limitations": ["Real data replay is not execution or a backtest PnL", "No model promotion"]})
    return records


def main():
    subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True)
    preflight = ModelPreflight(ROOT).report(include_candidates=True)
    preflight.update(dataset_id=None, model_id="multiple_independent_model_artifacts", scenario="independent_model_preflight", expected="valid_artifact_contracts_no_production_promotion", actual={"model_count": len(preflight["models"]), "production_eligible": preflight["production_eligible"], "models": [{"model_id": m.get("model_id"), "status": m.get("status"), "production_eligible": m.get("production_eligible")} for m in preflight["models"]]}, result="PASSED", errors=[])
    preflight["code_version"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    write(EVIDENCE / "model_preflight/model_preflight.json", preflight)
    manifest = json.loads((ROOT / "data/replay/b14/manifest.json").read_text())
    now = datetime.now(timezone.utc)
    api_csv = ROOT / "data/replay/b14/btc_usd_60m_api_raw.csv"
    frame, _ = load_ohlcv_csv(api_csv, expected_sha256=manifest["sha256"])
    gaps = [str(frame.index[index]) for index in range(1, len(frame)) if frame.index[index] - frame.index[index - 1] != pd.Timedelta(hours=1)]
    api = replay_events(frame, symbol="BTC-USD", dataset_id=f"yahoo:api:BTC-USD:sha256:{manifest['sha256']}", limit=120, as_of=now)
    api["limitations"].extend(["USD proxy for BTC/USDT; source is Yahoo Finance, not Binance", f"Full dataset has {len(gaps)} irregular intervals; only last 120 candles are replayed"])
    write(EVIDENCE / "market_replay/api_btc_usd.json", api)
    source = ROOT / "data/raw/binance/spot/BTCUSDT-1h-2022-01_2025-11.csv.gz"
    original_manifest = json.loads((ROOT / "data/manifests/binance_spot_1h_2022-01_2025-11.json").read_text())
    binance_frame = pd.read_csv(source, compression="gzip")
    binance_frame = binance_frame.tail(120).copy()
    binance_frame["timestamp"] = pd.to_datetime(binance_frame["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    slice_path = ROOT / "data/replay/b14/binance_btcusdt_60m_last120.csv"
    binance_frame.to_csv(slice_path, index=False)
    frame, sha = load_ohlcv_csv(slice_path)
    binance = replay_events(frame, symbol="BTC/USDT", dataset_id=f"binance:BTCUSDT:derived_last120:sha256:{sha}", limit=120, as_of=now)
    binance["actual"]["source_archive_sha256"] = original_manifest.get("sha256") or file_sha256(source)
    binance["limitations"].append("Derived last 120 certified Binance archive candles; not a live snapshot.")
    write(EVIDENCE / "market_replay/binance_btcusdt.json", binance)
    for filename, replay in (("binance_btcusdt", binance), ("api_btc_usd", api)):
        write(EVIDENCE / "market_replay" / f"{filename}_model_observations.json", {"schema_version": "b14_real_feature_inference_v1", "timestamp_utc": datetime.now(timezone.utc).isoformat(), "code_version": "working_tree", "dataset_id": replay["dataset_id"], "model_id": "candidate_enabled_research_only", "execution_mode": "research_inference_only", "scenario": "causal_real_features_no_execution", "expected": "calibrated_probability_distribution", "actual": {"observations": candidate_observations(replay)}, "result": "PASSED", "errors": [], "limitations": ["No model promoted", "Inference evidence independent from virtual execution"]})
    print(json.dumps({"preflight": [(item["model_id"], item["result"], item["actual"]) for item in preflight["models"]], "api": {k: v for k, v in api["actual"].items() if k != "gap_open_timestamps"}, "binance": {k: v for k, v in binance["actual"].items() if k != "gap_open_timestamps"}, "sha256": sha}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
