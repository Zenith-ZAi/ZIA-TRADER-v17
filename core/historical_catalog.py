"""B16: only explicitly certified historical artifacts may enter the DB.

No exchange calls, synthetic candles, price interpolation, credentials or orders.
The source field is an identity; Yahoo's BTC-USD USD reference is not BTCUSDT
spot. Legacy alpha_vantage is retained for B15 read compatibility only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType

from core.historical_replay import load_ohlcv_csv

ROOT = Path(__file__).resolve().parents[1]
AUTHORIZED_CANDLE_SOURCES = frozenset({"binance_public", "alpha_vantage", "yahoo_finance_api"})


@dataclass(frozen=True)
class CertifiedHistoryDataset:
    source: str
    asset_class: str
    symbol: str
    provider_symbol: str
    timeframe: str
    provider: str
    manifest_path: str
    source_url: str
    price_unit: str
    quote_status: str
    volume_unit: str
    certification: str
    sha256: str


CERTIFIED_HISTORY_DATASETS = (
    CertifiedHistoryDataset(
        "binance_public", "crypto", "BTC/USDT", "BTCUSDT", "1h", "Binance public REST",
        "data/replay/b14/binance_btcusdt_60m_last120.csv",
        "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=120",
        "USDT", "provider_historical_candles_not_execution_authorization", "BTC_native",
        "derived_B15_CSV_sha256_verified_B14_provider_archive_not_live_order_book",
        "2989cbeee6bd9c7f100d0633ec00684bb626ed2c40bd993afa832df0bd11b489",
    ),
    CertifiedHistoryDataset(
        "yahoo_finance_api", "crypto", "BTC/USDT", "BTC-USD", "1h", "Yahoo Finance chart API",
        "data/replay/b14/btc_usd_60m_api_raw.csv", "https://finance.yahoo.com/quote/BTC-USD/",
        "USD", "USD_reference_proxy_not_BTCUSDT_order_book", "native_units_unknown",
        "api_observed_snapshot_not_binance_certified",
        "22b5b69c45fee2ca26f40cdc79c2e8e832e8fd187b4eefcd3281d5874bc381e6",
    ),
)
CERTIFIED_DATASETS_BY_SOURCE = MappingProxyType({item.source: item for item in CERTIFIED_HISTORY_DATASETS})


def validate_candle_source(source: str, *, legacy_alias: bool = True) -> str:
    source = str(source).strip().lower()
    allowed = AUTHORIZED_CANDLE_SOURCES | ({"yahoo_finance_api"} if legacy_alias else set())
    # alpha_vantage is a B15 read-only alias for an externally retrieved reference
    # CSV; it is never a claim that Alpha Vantage generated these prices.
    if source not in allowed:
        raise ValueError("candle_source_not_authorized")
    return source


def load_certified_history(dataset: CertifiedHistoryDataset, *, root: Path = ROOT):
    registered = CERTIFIED_DATASETS_BY_SOURCE.get(dataset.source)
    if (not isinstance(dataset, CertifiedHistoryDataset) or registered is None or
            any(getattr(dataset, field) != getattr(registered, field) for field in registered.__dataclass_fields__ if field != "manifest_path")):
        raise ValueError("dataset_not_in_certified_registry")
    frame, actual_sha = load_ohlcv_csv(root / dataset.manifest_path, expected_sha256=dataset.sha256)
    if frame.empty:
        raise ValueError("certified_history_empty")
    return frame, actual_sha


def normalized_rows(dataset: CertifiedHistoryDataset, frame):
    """Do not infer volume units or fill absent prices; reject invalid rows upstream."""
    return [{
        "source": dataset.source, "asset_class": dataset.asset_class,
        "symbol": dataset.symbol, "timeframe": dataset.timeframe,
        "timestamp": stamp.to_pydatetime(), "open": row["open"], "high": row["high"],
        "low": row["low"], "close": row["close"], "volume": row["volume"],
        "volume_status": "provider_reported_native_units_not_normalized",
    } for stamp, row in frame.iterrows()]


def metadata_record(dataset: CertifiedHistoryDataset, frame, *, ingested_at=None):
    record = {
        "source": dataset.source, "asset_class": dataset.asset_class,
        "symbol": dataset.symbol, "timeframe": dataset.timeframe,
        "provider": dataset.provider, "provider_symbol": dataset.provider_symbol,
        "dataset_sha256": dataset.sha256, "manifest_path": dataset.manifest_path,
        "source_url": dataset.source_url, "price_unit": dataset.price_unit,
        "quote_status": dataset.quote_status, "volume_unit": dataset.volume_unit,
        "row_count": len(frame), "first_timestamp": frame.index[0].to_pydatetime(),
        "last_timestamp": frame.index[-1].to_pydatetime(),
        "certification": dataset.certification,
        "ingested_at": ingested_at or datetime.now(timezone.utc),
    }
    if len(frame) > 2147483647:
        raise ValueError("dataset_row_count_too_large")
    return record


def ingest_certified_history(db_manager, *, root: Path = ROOT, datasets=CERTIFIED_HISTORY_DATASETS):
    """Idempotent verified snapshot ingestion; never records orders or PnL."""
    if db_manager.engine.dialect.name not in {"sqlite", "postgresql"}:
        raise RuntimeError("unsupported_database_dialect")
    report = []
    for dataset in datasets:
        frame, sha = load_certified_history(dataset, root=root)
        rows = normalized_rows(dataset, frame)
        inserted = db_manager.upsert_market_candles(rows)
        db_manager.register_market_candle_dataset(metadata_record(dataset, frame))
        report.append({"source": dataset.source, "symbol": dataset.symbol,
                       "timeframe": dataset.timeframe, "rows_validated": len(frame),
                       "rows_upserted": inserted, "sha256": sha,
                       "provenance": "sha256_verified_at_ingestion", "orders_sent": 0})
    return {"schema_version": "b16_history_ingestion_v1", "datasets": report,
            "data_mode": "historical_provider_claim_not_execution", "execution_authorized": False}
