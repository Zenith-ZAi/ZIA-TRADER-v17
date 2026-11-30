"""B1 — testes do fetcher do arquivo público da Binance (sem rede).

Cobrem parsing do ZIP, validação de integridade, fingerprint canônico,
idempotência do download e montagem do manifesto. O download real é exercido no
harness (`scripts/dataset/fetch_binance_archive.py`), não na suíte.
"""
from __future__ import annotations

import gzip
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

FETCHER = Path(__file__).resolve().parents[1] / "scripts" / "dataset" / "fetch_binance_archive.py"


def _load():
    spec = importlib.util.spec_from_file_location("fetch_binance_archive", FETCHER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses exigem o módulo registrado
    spec.loader.exec_module(module)
    return module


def _kline_zip(path: Path, start: str, periods: int, *, with_header: bool = False) -> Path:
    """ZIP no formato Binance: open_time em microssegundos, 12 colunas."""
    index = pd.date_range(start, periods=periods, freq="1h", tz="UTC")
    rows = []
    price = 100.0
    for ts in index:
        open_time = int(ts.timestamp() * 1_000_000)
        close_time = open_time + 3_599_999_999
        open_price = price
        close_price = price + 0.5
        high = max(open_price, close_price) + 1.0
        low = min(open_price, close_price) - 1.0
        rows.append(
            f"{open_time},{open_price},{high},{low},{close_price},10.0,{close_time},1000.0,42,5.0,500.0,0"
        )
        price = close_price
    body = "\n".join(rows) + "\n"
    if with_header:
        body = ",".join(_load().COLUMNS) + "\n" + body
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(path.stem + ".csv", body)
    return path


def test_month_range_is_inclusive_and_validates_format():
    module = _load()
    assert module.month_range("2025-10", "2025-12") == ["2025-10", "2025-11", "2025-12"]
    assert len(module.month_range("2022-01", "2025-11")) == 47
    with pytest.raises(ValueError):
        module.month_range("2025-13", "2025-12")
    with pytest.raises(ValueError, match="posterior"):
        module.month_range("2025-12", "2025-01")


def test_expected_bars_matches_calendar():
    module = _load()
    assert module.expected_bars("2025-10", "1h") == 31 * 24
    assert module.expected_bars("2025-11", "1h") == 30 * 24
    assert module.expected_bars("2024-02", "1h") == 29 * 24


def test_parse_kline_zip_builds_utc_ohlcv_index(tmp_path):
    module = _load()
    path = _kline_zip(tmp_path / "BTCUSDT-1h-2025-10.zip", "2025-10-01", 24)
    frame = module.parse_kline_zip(path, "1h")

    assert list(frame.columns) == module.OHLCV
    assert str(frame.index.tz) == "UTC"
    assert len(frame) == 24
    assert frame.index[0] == pd.Timestamp("2025-10-01T00:00:00Z")
    assert (frame["high"] >= frame[["open", "close"]].max(axis=1)).all()


def test_parse_accepts_files_with_header(tmp_path):
    module = _load()
    path = _kline_zip(tmp_path / "hdr.zip", "2025-10-01", 5, with_header=True)
    frame = module.parse_kline_zip(path, "1h")
    assert len(frame) == 5


def test_validate_frame_reports_coverage_and_gaps(tmp_path):
    module = _load()
    frame = module.parse_kline_zip(_kline_zip(tmp_path / "m.zip", "2025-10-01", 744), "1h")
    evidence = module.validate_frame(frame, month="2025-10", timeframe="1h")

    assert evidence["rows"] == 744
    assert evidence["expected_bars"] == 744
    assert evidence["coverage"] == 1.0
    assert evidence["gaps"] == 0


def test_validate_frame_rejects_inverted_candle(tmp_path):
    module = _load()
    frame = module.parse_kline_zip(_kline_zip(tmp_path / "bad.zip", "2025-10-01", 48), "1h")
    broken = frame.copy()
    broken.iloc[3, broken.columns.get_loc("high")] = broken["low"].iloc[3] - 1.0

    with pytest.raises(ValueError, match="OHLCV inválido"):
        module.validate_frame(broken, month="2025-10", timeframe="1h")


def test_validate_frame_rejects_duplicates(tmp_path):
    module = _load()
    frame = module.parse_kline_zip(_kline_zip(tmp_path / "dup.zip", "2025-10-01", 48), "1h")
    duplicated = pd.concat([frame, frame.iloc[[0]]]).sort_index()

    with pytest.raises(ValueError, match="duplicados"):
        module.validate_frame(duplicated, month="2025-10", timeframe="1h")


def test_canonical_fingerprint_is_stable_and_format_independent(tmp_path):
    module = _load()
    frame = module.parse_kline_zip(_kline_zip(tmp_path / "a.zip", "2025-10-01", 48), "1h")

    first = module.canonical_fingerprint(frame)
    second = module.canonical_fingerprint(frame.copy())

    assert first == second
    assert len(first) == 64

    gz_path = module.write_frame(frame, tmp_path / "out.csv.gz", "csv.gz")
    assert gz_path.exists()
    reloaded = pd.read_csv(gz_path, index_col=0, parse_dates=True)
    reloaded.index = pd.to_datetime(reloaded.index, utc=True)
    assert module.canonical_fingerprint(reloaded) == first


def test_download_is_idempotent_for_existing_file(tmp_path):
    module = _load()
    target = tmp_path / "cached.zip"
    target.write_bytes(b"conteudo-existente")

    digest, size = module.download("https://example.invalid/nunca-baixado.zip", target)

    assert size == len(b"conteudo-existente")
    assert digest == module.sha256_file(target)


def test_manifest_carries_source_rules_and_fingerprints(tmp_path):
    module = _load()
    frame = module.parse_kline_zip(_kline_zip(tmp_path / "m.zip", "2025-10-01", 744), "1h")
    result = module.SymbolResult(symbol="BTCUSDT")
    result.frames.append(frame)
    result.months.append({"month": "2025-10", "rows": 744, "expected_bars": 744, "gaps": 0})

    manifest = module.build_manifest(
        symbols=[result],
        timeframe="1h",
        start="2025-10",
        end="2025-10",
        fmt="csv.gz",
        consolidated={
            "BTCUSDT": {
                "path": "data/raw/binance/spot/BTCUSDT-1h-2025-10_2025-10.csv.gz",
                "rows": 744,
                "dataset_sha256": module.canonical_fingerprint(frame),
            }
        },
    )

    payload = json.dumps(manifest)
    assert manifest["manifest_version"] == module.MANIFEST_VERSION
    assert manifest["source"]["authentication"] == "none"
    assert manifest["parameters"]["timezone"] == "UTC"
    assert manifest["symbols"]["BTCUSDT"]["consolidated_rows"] == 744
    assert len(manifest["symbols"]["BTCUSDT"]["dataset_sha256"]) == 64
    assert "dataset_sha256" in payload


def test_written_dataset_is_readable_by_training_loader(tmp_path):
    """O formato de armazenamento precisa ser aceito pelo pipeline de treino."""
    from ai.train_ensemble import load_ohlcv

    module = _load()
    frame = module.parse_kline_zip(_kline_zip(tmp_path / "m.zip", "2025-10-01", 48), "1h")
    path = module.write_frame(frame, tmp_path / "BTCUSDT-1h-2025-10.csv.gz", "csv.gz")

    loaded = load_ohlcv(path)

    assert len(loaded) == 48
    assert str(loaded.index.tz) == "UTC"
    assert {"open", "high", "low", "close", "volume"}.issubset(loaded.columns)
    assert module.canonical_fingerprint(loaded) == module.canonical_fingerprint(frame)
