"""B17.3: certified historical splits; local archives only, no model fitting."""
from __future__ import annotations

import hashlib
import gzip
import json
from pathlib import Path

import pandas as pd
import pytest

from core.historical_replay import ReplayDataError
from core.strategy_validation import canonical_market_fingerprint, chronological_splits, load_certified_market_file, real_market_replay_audit

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "data/manifests/binance_spot_1h_2022-01_2025-11.json"


@pytest.fixture(scope="module")
def btc():
    return load_certified_market_file(MANIFEST, "BTCUSDT", root=ROOT)


def test_certified_local_archive_preserves_sha_rows_and_missing_gap(btc):
    frame, provenance = btc
    assert len(frame) == provenance["rows"] == 34319
    assert provenance["gaps"] == 1
    assert provenance["remote_calls"] == 0 and provenance["utc"] is True
    assert provenance["dataset_sha256"] == "ea0a3382086f8fba9d734a24073ebef0f7199cce1a4393691fbfdfeea6a10766"
    assert str(frame.index.tz) == "UTC"
    assert frame.index.is_monotonic_increasing and not frame.index.has_duplicates


@pytest.mark.parametrize("fault,reason", [("sha", "dataset_hash_mismatch"), ("rows", "manifest_row_count_divergente"), ("gaps", "manifest_gap_count_divergente"), ("missing", "dataset_missing")])
def test_manifest_and_hash_disagreement_fails_closed(tmp_path, btc, fault, reason):
    frame, provenance = btc
    source = ROOT / provenance["dataset"]
    target = tmp_path / "archive.csv.gz"
    if fault != "missing":
        target.write_bytes(source.read_bytes())
    metadata = {"consolidated_file": "archive.csv.gz", "dataset_sha256": "0" * 64 if fault == "sha" else provenance["dataset_sha256"],
                "rows": len(frame) - (1 if fault == "rows" else 0), "gaps": 2 if fault == "gaps" else 1, "missing_months": []}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"symbols": {"BTCUSDT": metadata}}))
    with pytest.raises(ReplayDataError, match=reason):
        load_certified_market_file(manifest, "BTCUSDT", root=tmp_path)


def test_tampered_archive_is_never_loaded(tmp_path, btc):
    frame, provenance = btc
    path = tmp_path / "archive.csv.gz"
    with gzip.open(ROOT / provenance["dataset"], "rb") as stream:
        csv = stream.read()
    assert b",46656.1300000000," in csv
    path.write_bytes(gzip.compress(csv.replace(b",46656.1300000000,", b",46656.1400000000,", 1)))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"symbols": {"BTCUSDT": {"consolidated_file": path.name, "dataset_sha256": provenance["dataset_sha256"], "archive_sha256": provenance["archive_sha256"]}}}))
    with pytest.raises(ReplayDataError, match="dataset_hash_mismatch"):
        load_certified_market_file(manifest, "BTCUSDT", root=tmp_path)


def test_absolute_manifest_outside_authorized_root_is_rejected(tmp_path):
    with pytest.raises(ReplayDataError, match="manifest_local_certificado_ausente"):
        load_certified_market_file(ROOT / MANIFEST, "BTCUSDT", root=tmp_path)


@pytest.mark.parametrize("symbol", ["BTCUSDT", "ETHUSDT"])
def test_real_chronological_splits_have_purge_embargo_and_no_overlap(symbol):
    frame, provenance = load_certified_market_file(MANIFEST, symbol)
    splits = chronological_splits(frame, symbol=symbol, provenance=provenance)
    train, validation, test = (splits.frames()[name] for name in ("train", "validation", "test"))
    assert len(train) + len(validation) + len(test) == len(frame) - 6
    assert train.index.max() < validation.index.min() and validation.index.max() < test.index.min()
    # 3 purged bars + boundary + any genuine archive gap (never gap-filled).
    assert validation.index.min() - train.index.max() >= pd.Timedelta(hours=4)
    assert test.index.min() - validation.index.max() >= pd.Timedelta(hours=4)
    assert splits.boundaries["gap_bars"] == 3
    for earlier, later in ((train, validation), (validation, test)):
        assert earlier.index.intersection(later.index).empty
    assert splits.to_dict()["quality"]["future_data_used_for_features"] is False
    assert splits.to_dict()["weights_updated"] is False
    # No input frame mutation and no candidate fitting/promotion.
    original = float(frame["close"].iloc[0])
    train.iat[0, train.columns.get_loc("close")] = -1  # split owns a deep copy
    assert frame["close"].iloc[0] == original


def test_split_rejects_missing_provenance_horizon_or_non_utc():
    frame, provenance = load_certified_market_file(MANIFEST, "BTCUSDT")
    with pytest.raises(KeyError, match="dataset_sha256"):
        chronological_splits(frame, symbol="BTCUSDT", provenance={})
    with pytest.raises(ValueError, match="horizonte"):
        chronological_splits(frame, symbol="BTCUSDT", provenance=provenance, label_horizon=8, gap_bars=3)
    with pytest.raises(ValueError, match="ratios"):
        chronological_splits(frame, symbol="BTCUSDT", provenance=provenance, ratios=(.9, .2, .2))
    with pytest.raises(ValueError, match="UTC causal"):
        chronological_splits(frame.tz_localize(None), symbol="BTCUSDT", provenance=provenance)
    with pytest.raises(ValueError, match="índice UTC"):
        chronological_splits(frame.iloc[::-1], symbol="BTCUSDT", provenance=provenance)


def test_real_market_replay_audit_is_causal_and_never_authorizes_orders(btc):
    frame, provenance = btc
    splits = chronological_splits(frame.iloc[:1200], symbol="BTCUSDT", provenance=provenance)
    audit = real_market_replay_audit(splits, rows_per_split=60)
    assert audit["orders_sent"] == 0 and audit["execution_authorized"] is False
    for result in audit["splits"].values():
        assert result["first_closed_at"] <= result["last_closed_at"]
        assert result["future_candles_used"] is False
        assert result["spread_status"] == "unavailable_not_invented"
        assert result["result"] in {"PASSED", "PARTIAL"}
        assert result["quality"]["feature_valid_rows"] > 0
