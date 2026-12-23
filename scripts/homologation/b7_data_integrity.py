"""Bounded B7 data-integrity check for B1 certified datasets and public feed."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts" / "dataset") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "dataset"))

from core.dataset_integrity import validate_ohlcv  # noqa: E402
from fetch_binance_archive import canonical_fingerprint  # noqa: E402


def _public_feed_probe(timeout: float = 5.0) -> dict[str, Any]:
    url = "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"
    started = datetime.now(timezone.utc)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return {
            "status": "PASSED",
            "http_status": response.status,
            "symbol": payload.get("symbol"),
            "price": payload.get("price"),
            "observed_at": started.isoformat(),
        }
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {
            "status": "SKIPPED",
            "reason": f"public_feed_unavailable: {type(exc).__name__}",
            "observed_at": started.isoformat(),
        }


def run(manifest_path: Path, output_path: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    parameters = manifest["parameters"]
    min_coverage = float(parameters.get("min_coverage", 0.995))
    results: dict[str, Any] = {}
    checks: list[dict[str, Any]] = []

    for symbol, entry in manifest["symbols"].items():
        path = REPO_ROOT / entry["consolidated_file"]
        frame = pd.read_csv(path, parse_dates=["timestamp"]).set_index("timestamp")
        fingerprint = canonical_fingerprint(frame)
        integrity = validate_ohlcv(
            frame,
            timeframe=parameters["timeframe"],
            require_closed=True,
            reject_gaps=False,
            min_coverage=min_coverage,
        )
        passed = (
            fingerprint == entry["dataset_sha256"]
            and len(frame) == int(entry["consolidated_rows"])
            and integrity["gaps"] == int(entry["gaps"])
            and integrity["coverage_ratio"] >= min_coverage
        )
        results[symbol] = {
            "file": entry["consolidated_file"],
            "rows": len(frame),
            "manifest_rows": int(entry["consolidated_rows"]),
            "canonical_sha256": fingerprint,
            "manifest_sha256": entry["dataset_sha256"],
            "hash_match": fingerprint == entry["dataset_sha256"],
            "integrity": integrity,
            "manifest_gaps": int(entry["gaps"]),
            "status": "PASSED" if passed else "FAILED",
        }
        checks.append({"name": f"dataset_{symbol}", "status": results[symbol]["status"]})

    feed = _public_feed_probe()
    checks.append({"name": "public_market_feed_probe", "status": feed["status"]})

    evidence = {
        "phase": "B7",
        "mode": "bounded_data_integrity",
        "production": False,
        "manifest": str(manifest_path.relative_to(REPO_ROOT)),
        "parameters": parameters,
        "datasets": results,
        "public_feed": feed,
        "checks": checks,
        "summary": {
            "passed": sum(item["status"] == "PASSED" for item in checks),
            "failed": sum(item["status"] == "FAILED" for item in checks),
            "skipped": sum(item["status"] == "SKIPPED" for item in checks),
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    evidence["verdict"] = "PASSED" if evidence["summary"]["failed"] == 0 else "FAILED"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return evidence


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=REPO_ROOT / "data" / "manifests" / "binance_spot_1h_2022-01_2025-11.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "docs" / "evidence" / "b7_data_integrity.json",
    )
    args = parser.parse_args()
    evidence = run(args.manifest, args.output)
    print(json.dumps(evidence["summary"], indent=2))
    print(f"verdict={evidence['verdict']} output={args.output}")
    return 0 if evidence["verdict"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
