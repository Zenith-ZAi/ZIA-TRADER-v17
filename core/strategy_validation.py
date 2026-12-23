"""B17.3: real-market chronological validation, not model-weight optimization."""
from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.decision_snapshot import stable_hash
from core.historical_replay import ReplayDataError, load_ohlcv_csv, replay_events


def canonical_market_fingerprint(frame: pd.DataFrame) -> str:
    """Same canonical algorithm as the certified archive builder (gzip independent)."""
    output = frame.reset_index()
    output["timestamp"] = pd.to_datetime(output["timestamp"], utc=True).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return hashlib.sha256(output.to_csv(index=False, float_format="%.10f").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MarketSplits:
    symbol: str
    dataset_sha256: str
    source: str
    train: pd.DataFrame
    validation: pd.DataFrame
    test: pd.DataFrame
    boundaries: dict[str, Any]
    quality: dict[str, Any]

    def frames(self) -> dict[str, pd.DataFrame]:
        return {"train": self.train, "validation": self.validation, "test": self.test}

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": "b17_3_chronological_splits_v1", "symbol": self.symbol,
                "dataset_sha256": self.dataset_sha256, "source": self.source,
                "boundaries": self.boundaries, "quality": self.quality,
                "split_hashes": {name: stable_hash(frame) for name, frame in self.frames().items()},
                "weights_updated": False, "production_eligible": False,
                "limitations": ["Historical split/replay only; no future labels or model weight updates.",
                                "Spread/slippage are explicit simulation parameters, not measured historical books.",
                                "Missing candles remain missing; no synthetic gap fill."]}


def load_certified_market_file(manifest_path: str | Path, symbol: str, *, root: str | Path | None = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Read an already-authorized local dataset and verify its manifest hash.

    This is a reader, not a network fetcher or credential resolver. Consolidated
    CSV/GZIP files use the existing replay OHLCV schema and strict UTC checks.
    """
    root = Path(root or Path(__file__).resolve().parents[1]).resolve()
    manifest_path = Path(manifest_path)
    manifest_path = manifest_path.resolve() if manifest_path.is_absolute() else (root / manifest_path).resolve()
    if root not in manifest_path.parents or not manifest_path.is_file():
        raise ReplayDataError("manifest_local_certificado_ausente")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    metadata = manifest.get("symbols", {}).get(symbol)
    if not isinstance(metadata, dict) or not metadata.get("consolidated_file"):
        raise ReplayDataError("symbol_ausente_no_manifest")
    if metadata.get("missing_months"):
        raise ReplayDataError("dataset_com_meses_ausentes")
    path = (root / metadata["consolidated_file"]).resolve()
    if root not in path.parents:
        raise ReplayDataError("dataset_fora_do_root_autorizado")
    expected = str(metadata.get("dataset_sha256") or "")
    if len(expected) != 64:
        raise ReplayDataError("manifest_sem_sha256")
    frame, archive_sha = load_ohlcv_csv(path)
    actual_sha = canonical_market_fingerprint(frame)
    if actual_sha != expected:
        raise ReplayDataError("dataset_hash_mismatch")
    if frame.isna().any().any() or not np.isfinite(frame.to_numpy(dtype=float)).all():
        raise ReplayDataError("dataset_nao_finito")
    interval = pd.Timedelta(hours=1)
    gaps = int(((frame.index[1:] - frame.index[:-1]) != interval).sum())
    if metadata.get("rows") is not None and int(metadata["rows"]) != len(frame):
        raise ReplayDataError("manifest_row_count_divergente")
    if gaps != int(metadata.get("gaps", gaps)):
        raise ReplayDataError("manifest_gap_count_divergente")
    return frame.copy(deep=True), {"provider": manifest.get("source", {}).get("provider", "unknown"),
                                 "manifest": str(manifest_path.relative_to(root)), "dataset": str(path.relative_to(root)),
                                 "dataset_sha256": actual_sha, "rows": len(frame), "gaps": gaps,
                                 "archive_sha256": archive_sha, "hash_algorithm": "canonical_csv_utc_sha256_v1",
                                 "coverage": metadata.get("coverage"), "first_bar": frame.index[0].isoformat(),
                                 "last_bar": frame.index[-1].isoformat(), "utc": True, "source": "local_certified_archive",
                                 "remote_calls": 0}


def chronological_splits(frame: pd.DataFrame, *, symbol: str, provenance: dict[str, Any],
                         ratios: tuple[float, float, float] = (0.60, 0.20, 0.20), gap_bars: int = 3,
                         label_horizon: int = 3) -> MarketSplits:
    """Split before any fitting; the purge/embargo covers the label horizon."""
    if not isinstance(frame, pd.DataFrame) or len(frame) < 300:
        raise ValueError("split exige histórico suficiente")
    if len(ratios) != 3 or any(not np.isfinite(v) or v <= 0 for v in ratios) or abs(sum(ratios) - 1.0) > 1e-9:
        raise ValueError("ratios devem ser positivos e somar 1")
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None or not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError("split exige índice UTC causal sem duplicatas")
    if not isinstance(gap_bars, int) or gap_bars < max(1, label_horizon):
        raise ValueError("purge/embargo deve cobrir o horizonte do label")
    first_cut, second_cut = int(len(frame) * ratios[0]), int(len(frame) * (ratios[0] + ratios[1]))
    train_end, validation_end = first_cut - gap_bars, second_cut - gap_bars
    frames = {"train": frame.iloc[:train_end].copy(deep=True),
              "validation": frame.iloc[first_cut:validation_end].copy(deep=True),
              "test": frame.iloc[second_cut:].copy(deep=True)}
    boundaries = {"ratio": list(ratios), "gap_bars": gap_bars, "label_horizon": label_horizon,
                  "total_rows": len(frame), "splits": {}}
    for name, split in frames.items():
        if split.empty:
            raise ValueError(f"split {name} vazio")
        boundaries["splits"][name] = {"rows": len(split), "first_bar": split.index[0].isoformat(),
                                      "last_bar": split.index[-1].isoformat(),
                                      "first_closed_at": (split.index[0] + pd.Timedelta(hours=1)).isoformat(),
                                      "last_closed_at": (split.index[-1] + pd.Timedelta(hours=1)).isoformat()}
    order = list(frames.values())
    for earlier, later in zip(order, order[1:]):
        if earlier.index[-1] >= later.index[0] or (later.index[0] - earlier.index[-1]) <= pd.Timedelta(hours=gap_bars):
            raise ValueError("splits sobrepostos ou purge/embargo insuficiente")
    quality = {**provenance, "split_phase": "before_training_or_parameter_selection",
               "future_data_used_for_features": False, "splits_are_chronological": True,
               "test_isolated_from_training_and_validation": True}
    return MarketSplits(symbol, str(provenance["dataset_sha256"]), provenance.get("dataset", ""),
                        frames["train"], frames["validation"], frames["test"], boundaries, quality)


def real_market_replay_audit(splits: MarketSplits, *, rows_per_split: int = 120) -> dict[str, Any]:
    """Reuse B14 causal prefix replay on each isolated split; no trading here."""
    output = {"schema_version": "b17_3_real_market_replay_audit_v1", "symbol": splits.symbol,
              "dataset_sha256": splits.dataset_sha256, "splits": {},
              "execution_authorized": False, "orders_sent": 0}
    for name, frame in splits.frames().items():
        as_of = frame.index[-1] + pd.Timedelta(hours=1)
        replay = replay_events(frame, symbol=splits.symbol, dataset_id=splits.dataset_sha256,
                               limit=max(60, min(2000, rows_per_split)), as_of=as_of)
        events = replay["events"]
        assert all(event["candle_closed_at"] <= as_of.isoformat() for event in events)
        assert all(event["future_data_used"] is False and event["spread"] is None for event in events)
        output["splits"][name] = {"result": replay["result"], "quality": replay["actual"],
                                  "first_closed_at": events[0]["candle_closed_at"] if events else None,
                                  "last_closed_at": events[-1]["candle_closed_at"] if events else None,
                                  "future_candles_used": False, "spread_status": "unavailable_not_invented"}
    return output
