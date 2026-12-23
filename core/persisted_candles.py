"""B16 bounded, authenticated, read-only access to persisted candles."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
from sqlalchemy import case, func, select

from core.candle_analysis import TIMEFRAME_SECONDS
from core.historical_catalog import validate_candle_source
from database import MarketCandle, MarketCandleDataset


def utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iso_utc(value: datetime) -> str:
    return utc_datetime(value).isoformat()


def _db_datetime(value: datetime) -> datetime:
    return utc_datetime(value).replace(tzinfo=None)


def normalize_symbol(symbol: str) -> str:
    normalized = str(symbol).strip().upper()
    if not normalized or len(normalized) > 64 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/._-^" for c in normalized):
        raise ValueError("invalid_symbol")
    return normalized


def normalize_timeframe(timeframe: str) -> str:
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError("unsupported_timeframe")
    return timeframe


def coverage_summary(first: datetime, last: datetime, timeframe: str, count: int, as_of: datetime) -> dict:
    """Missing count is lower-bounded by observed bounds; not a certificate of continuity."""
    interval = timedelta(seconds=TIMEFRAME_SECONDS[timeframe])
    first, last, as_of = utc_datetime(first), utc_datetime(last), utc_datetime(as_of)
    last_closed_open = min(last, as_of - interval)
    expected = max(0, int((last_closed_open - first).total_seconds() // interval.total_seconds()) + 1)
    missing = max(0, expected - int(count))
    return {"closed_rows_in_observed_bounds": int(count), "expected_intervals_in_observed_bounds": expected,
            "missing_intervals_estimate": missing,
            "coverage_fraction": round(min(1.0, count / expected), 8) if expected else None,
            "coverage_status": "missing_intervals_detected" if missing else "complete_for_observed_bounds",
            "coverage_scope": "observed_bounds_only_not_end_to_end_certificate"}


def frame_for_rows(rows) -> pd.DataFrame:
    return pd.DataFrame([{
        "timestamp": utc_datetime(row.timestamp), "open": row.open, "high": row.high,
        "low": row.low, "close": row.close, "volume": row.volume,
    } for row in rows], columns=["timestamp", "open", "high", "low", "close", "volume"]).set_index("timestamp")


def strict_gap_count(frame: pd.DataFrame, timeframe: str) -> int:
    """PK uniqueness removes duplicates, but missing provider intervals must HOLD."""
    if frame.empty or timeframe not in TIMEFRAME_SECONDS:
        return 0
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError("invalid_candle_order_or_duplicates")
    expected = pd.date_range(frame.index[0], frame.index[-1], freq=f"{TIMEFRAME_SECONDS[timeframe]}s")
    if len(expected) != len(frame) or not expected.equals(pd.DatetimeIndex(frame.index)):
        return max(1, len(expected) - len(frame))
    return 0


def parse_cursor(cursor: str | None, cutoff: datetime) -> datetime | None:
    if cursor is None:
        return None
    if not cursor or len(cursor) > 64:
        raise ValueError("invalid_candle_cursor")
    try:
        value = datetime.fromisoformat(cursor.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_candle_cursor") from exc
    value = utc_datetime(value)
    if value > cutoff:
        raise ValueError("candle_cursor_in_future")
    return _db_datetime(value)


def candle_page(db_manager, *, symbol: str, timeframe: str, source: str,
                limit: int = 200, cursor: str | None = None,
                as_of: datetime | None = None) -> dict:
    symbol = normalize_symbol(symbol)
    timeframe = normalize_timeframe(timeframe)
    source = validate_candle_source(source)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("candle_limit_must_be_1_to_500")
    now = utc_datetime(as_of or datetime.now(timezone.utc))
    interval = timedelta(seconds=TIMEFRAME_SECONDS[timeframe])
    cutoff = now - interval
    before = parse_cursor(cursor, cutoff)
    filters = [MarketCandle.symbol == symbol, MarketCandle.timeframe == timeframe,
               MarketCandle.source == source, MarketCandle.timestamp <= _db_datetime(cutoff)]
    with db_manager.SessionLocal() as session:
        query = select(MarketCandle).where(*filters)
        if before is not None:
            query = query.where(MarketCandle.timestamp < before)
        rows = session.execute(query.order_by(MarketCandle.timestamp.desc()).limit(limit + 1)).scalars().all()
        metadata = session.execute(select(MarketCandleDataset).where(
            MarketCandleDataset.symbol == symbol, MarketCandleDataset.timeframe == timeframe,
            MarketCandleDataset.source == source).limit(1)).scalars().first()
        total = session.execute(select(func.count()).select_from(MarketCandle).where(*filters)).scalar_one()
    has_more = len(rows) > limit
    rows = list(reversed(rows[:limit]))
    items = [{"timestamp": iso_utc(row.timestamp), "closed_at": iso_utc(row.timestamp + interval),
              "open": row.open, "high": row.high, "low": row.low, "close": row.close,
              "volume": row.volume, "volume_status": row.volume_status,
              "asset_class": row.asset_class} for row in rows]
    missing = strict_gap_count(frame_for_rows(rows), timeframe) if rows else 0
    return {
        "schema_version": "b16_persisted_candles_v1", "symbol": symbol, "timeframe": timeframe,
        "source": source, "as_of": now.isoformat(), "only_closed_candles": True,
        "items": items, "closed_rows_total": total, "has_more_older": has_more,
        "next_cursor": items[0]["timestamp"] if has_more and items else None,
        "page_rows": len(items), "missing_intervals_within_page": missing,
        "data_mode": "historical_provider_claim_requires_dataset_provenance",
        "authoritative_backend": True,
        "execution_authorized": False, "production_eligible": False,
        "orders_sent": 0,
        "dataset_provenance": _metadata_public(metadata, now),
    }


def _metadata_public(metadata, now) -> dict | None:
    if metadata is None:
        return None
    if isinstance(metadata, dict):
        return metadata
    return {"provider": metadata.provider, "provider_symbol": metadata.provider_symbol,
            "dataset_sha256": metadata.dataset_sha256, "price_unit": metadata.price_unit,
            "quote_status": metadata.quote_status, "volume_unit": metadata.volume_unit,
            "certification": metadata.certification,
            "verification": "sha256_verified_at_ingestion_not_revalidated_on_read"}


def candle_catalog(db_manager, *, symbol: str | None = None, timeframe: str | None = None,
                   source: str | None = None, limit: int = 50, as_of: datetime | None = None) -> dict:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ValueError("catalog_limit_must_be_1_to_100")
    now = utc_datetime(as_of or datetime.now(timezone.utc))
    filters = []
    if symbol is not None:
        filters.append(MarketCandle.symbol == normalize_symbol(symbol))
    if timeframe is not None:
        filters.append(MarketCandle.timeframe == normalize_timeframe(timeframe))
    if source is not None:
        filters.append(MarketCandle.source == validate_candle_source(source))
    identity = [MarketCandle.symbol, MarketCandle.timeframe, MarketCandle.source, MarketCandle.asset_class]
    closed_conditions = [((MarketCandle.timeframe == tf) & (MarketCandle.timestamp <= _db_datetime(now - timedelta(seconds=seconds))), 1)
                         for tf, seconds in TIMEFRAME_SECONDS.items()]
    group = select(*identity, func.count().label("row_count"), func.min(MarketCandle.timestamp).label("first"),
                   func.max(MarketCandle.timestamp).label("last"),
                   func.sum(case(*closed_conditions, else_=0)).label("closed_count"))
    if filters:
        group = group.where(*filters)
    grouped = group.group_by(*identity).subquery()
    provenance_columns = [MarketCandleDataset.provider.label("m_provider"),
                          MarketCandleDataset.provider_symbol.label("m_provider_symbol"),
                          MarketCandleDataset.dataset_sha256.label("m_sha256"),
                          MarketCandleDataset.price_unit.label("m_price_unit"),
                          MarketCandleDataset.quote_status.label("m_quote_status"),
                          MarketCandleDataset.volume_unit.label("m_volume_unit"),
                          MarketCandleDataset.certification.label("m_certification")]
    joined = select(grouped, *provenance_columns).outerjoin(MarketCandleDataset, (MarketCandleDataset.symbol == grouped.c.symbol) & (MarketCandleDataset.timeframe == grouped.c.timeframe) & (MarketCandleDataset.source == grouped.c.source) & (MarketCandleDataset.asset_class == grouped.c.asset_class))
    with db_manager.SessionLocal() as session:
        total_groups = session.execute(select(func.count()).select_from(grouped)).scalar_one()
        rows = session.execute(joined.order_by(grouped.c.source, grouped.c.symbol, grouped.c.timeframe, grouped.c.asset_class).limit(limit)).all()
    datasets = []
    for result in rows:
        data = result._mapping
        metadata = None
        if data["m_sha256"]:
            metadata = {"provider": data["m_provider"], "provider_symbol": data["m_provider_symbol"],
                        "dataset_sha256": data["m_sha256"], "price_unit": data["m_price_unit"],
                        "quote_status": data["m_quote_status"], "volume_unit": data["m_volume_unit"],
                        "certification": data["m_certification"],
                        "verification": "sha256_verified_at_ingestion_not_revalidated_on_read"}
        timeframe_name = data["timeframe"]
        if timeframe_name in TIMEFRAME_SECONDS:
            coverage = coverage_summary(data["first"], data["last"], timeframe_name, data["closed_count"], now)
            latest_close = min(utc_datetime(data["last"]) + timedelta(seconds=TIMEFRAME_SECONDS[timeframe_name]), now)
            coverage["latest_closed_close_at"] = iso_utc(latest_close)
        else:
            coverage = {"closed_rows_in_observed_bounds": data["closed_count"], "coverage_status": "unsupported_timeframe", "coverage_scope": "observed_bounds_only"}
        datasets.append({"symbol": data["symbol"], "timeframe": timeframe_name,
                         "source": data["source"], "asset_class": data["asset_class"],
                         "latest_candle_open": iso_utc(data["last"]),
                         "observed_rows": data["row_count"],
                         "closed_rows_total": coverage["closed_rows_in_observed_bounds"], **coverage,
                         "provenance_status": "dataset_manifest_verified_at_ingestion" if metadata else "unregistered_provider_claim",
                         "dataset_provenance": _metadata_public(metadata, now),
                         "data_mode": "historical_provider_claim_requires_dataset_provenance"})
    return {"schema_version": "b16_candle_catalog_v1", "as_of": now.isoformat(),
            "datasets": datasets, "total_datasets": total_groups,
            "has_more": total_groups > len(datasets), "execution_authorized": False,
            "authoritative_backend": True,
            "production_eligible": False, "orders_sent": 0}
