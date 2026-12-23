"""Read-only market, core-analysis, synchronization, and optimization routes."""

from __future__ import annotations

import logging
from typing import Any, Literal
from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from api.dependencies import get_admin_user, get_app_settings, get_trader_user, get_trading_manager, get_database_manager
from core.candle_analysis import analyze_candles
from core.historical_catalog import validate_candle_source
from core.persisted_candles import (
    candle_page, candle_catalog, coverage_summary, frame_for_rows, normalize_symbol, strict_gap_count,
)
from core.market_data_collector import MarketDataCollectionError, ProviderCollectionError
from core.provider_catalog import build_provider_catalog
from database import MarketCandle, MarketCandleDataset

logger = logging.getLogger(__name__)
router = APIRouter()


class MarketDataCollectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_class: Literal["crypto", "equity", "forex"]
    symbols: list[str] = Field(min_length=1, max_length=10)
    providers: list[Literal["binance_public", "alpha_vantage", "coingecko", "yahoo_chart"]] = Field(
        min_length=1, max_length=3
    )
    timeframe: str = Field(default="1d", pattern="^(1m|5m|15m|30m|1h|4h|1d)$")
    limit: int = Field(default=100, ge=1, le=1000)
    dry_run: bool = True

    @field_validator("symbols")
    @classmethod
    def symbols_must_be_nonblank(cls, value: list[str]) -> list[str]:
        normalized = [symbol.strip() for symbol in value]
        if any(not symbol for symbol in normalized):
            raise ValueError("symbols cannot contain blank values")
        return normalized


class CoreSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    symbols: list[str] | None = None
    limit: int = Field(default=250, ge=1, le=1000)
    offline: bool = False

    @field_validator("symbols", mode="before")
    @classmethod
    def validate_symbols(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or not 1 <= len(value) <= 20:
            raise ValueError("symbols must contain between 1 and 20 items")
        normalized = []
        seen = set()
        for item in value:
            if not isinstance(item, str):
                raise ValueError("each symbol must be a string")
            symbol = item.strip()
            if not symbol or len(symbol) > 64:
                raise ValueError("symbols cannot be blank or exceed 64 characters")
            key = symbol.casefold()
            if key in seen:
                raise ValueError("symbols cannot contain duplicates")
            seen.add(key)
            normalized.append(symbol)
        return normalized


@router.get("/market")
async def market_alias(
    symbol: str,
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    try:
        normalized = manager.market_connector.normalize_symbol(symbol)
        market_data = await manager.market_connector.get_market_data(normalized)
        order_book = await manager.market_connector.get_order_book(normalized, limit=20)
        return {"symbol": normalized, "market": market_data, "order_book": order_book}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="dados de mercado indisponíveis") from exc


@router.get("/market/candles")
async def list_persisted_candles(
    symbol: str,
    timeframe: str = "1h",
    source: str = "binance_public",
    limit: int = 200,
    cursor: str | None = None,
    current_user: dict[str, Any] = Depends(get_trader_user),
    db_manager: Any = Depends(get_database_manager),
) -> dict[str, Any]:
    """Newest page, oldest first; never interpolate prices or include open bars."""
    try:
        result = candle_page(db_manager, symbol=symbol, timeframe=timeframe,
                             source=source, limit=limit, cursor=cursor)
        return {**result, "orders_sent": 0}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="parâmetros de candles inválidos") from exc
    except Exception as exc:
        logger.warning("Histórico de candles indisponível: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="histórico indisponível; sem dados inventados") from exc


@router.get("/market/candles/catalog")
async def persisted_candle_catalog(
    symbol: str | None = None,
    timeframe: str | None = None,
    source: str | None = None,
    limit: int = 50,
    current_user: dict[str, Any] = Depends(get_trader_user),
    db_manager: Any = Depends(get_database_manager),
) -> dict[str, Any]:
    """Aggregate catalogue only: bounded rows, no fake provider or quote labels."""
    try:
        return candle_catalog(db_manager, symbol=symbol, timeframe=timeframe,
                              source=source, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="filtros do catálogo inválidos") from exc
    except Exception as exc:
        logger.warning("Catálogo de candles indisponível: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="catálogo indisponível; sem dados inventados") from exc


@router.get("/market/candles/analysis")
async def analyze_persisted_candles(
    symbol: str,
    timeframe: str = "1h",
    source: str = "binance_public",
    limit: int = 100,
    current_user: dict[str, Any] = Depends(get_trader_user),
    db_manager: Any = Depends(get_database_manager),
) -> dict[str, Any]:
    """Read-only analysis of ingested candles; never syncs or sends orders."""
    if timeframe not in {"1m", "5m", "15m", "30m", "1h", "4h", "1d"} or not 35 <= limit <= 500:
        raise HTTPException(status_code=400, detail="timeframe inválido ou limit fora de 35–500")
    try:
        source = validate_candle_source(source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="fonte não autorizada para análise") from exc
    try:
        normalized = normalize_symbol(symbol)
    except ValueError:
        raise HTTPException(status_code=400, detail="símbolo inválido")
    try:
        now = datetime.now(timezone.utc)
        with db_manager.SessionLocal() as session:
            rows = session.execute(select(MarketCandle).where(
                MarketCandle.symbol == normalized,
                MarketCandle.timeframe == timeframe,
                MarketCandle.source == source,
            ).order_by(MarketCandle.timestamp.desc()).limit(limit)).scalars().all()
            metadata = session.execute(select(MarketCandleDataset).where(
                MarketCandleDataset.symbol == normalized, MarketCandleDataset.timeframe == timeframe,
                MarketCandleDataset.source == source).limit(1)).scalars().first()
        frame = frame_for_rows(list(reversed(rows)))
        analysis = analyze_candles(frame, timeframe, as_of=now)
        missing = strict_gap_count(frame, timeframe) if not frame.empty else 0
        coverage = coverage_summary(frame.index[0], frame.index[-1], timeframe, len(frame), now) if not frame.empty else None
        if missing:
            analysis.update(action="hold", status="insufficient_coverage", score=0.0, confidence=0.0,
                            indicators={}, candle={}, patterns=[],
                            reasons=["janela histórica com lacunas; sem contexto direcional", *analysis["reasons"]])
        analysis["historical_coverage"] = coverage
        analysis["dataset_provenance"] = ({"dataset_sha256": metadata.dataset_sha256,
                                            "provider": metadata.provider, "provider_symbol": metadata.provider_symbol,
                                            "price_unit": metadata.price_unit, "quote_status": metadata.quote_status,
                                            "verification": "sha256_verified_at_ingestion_not_revalidated_on_read"}
                                           if metadata else None)
        analysis.update({"symbol": normalized, "timeframe": timeframe, "source": source,
                         "data_mode": "persisted_provider_candles_not_execution", "data_classification": "historical_provider_claim_requires_dataset_provenance",
                         "rows_requested": limit, "rows_closed": analysis.get("rows_used", 0), "execution_mode": "read_only_candle_analysis"})
        return analysis
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Leitura de candles indisponível para %s: %s", normalized, type(exc).__name__)
        raise HTTPException(status_code=503, detail="análise de velas indisponível; sem dados inventados") from exc


@router.get("/core/analyze")
async def analyze_core_symbol(
    symbol: str,
    offline: bool = False,
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    """Run explainable market analysis; this endpoint does not submit orders."""
    try:
        return await manager.command_manager.analyze_symbol(symbol, offline=offline)
    except Exception as exc:
        logger.warning("Falha na análise do core para %s: %s", symbol, exc)
        raise HTTPException(status_code=503, detail="análise indisponível no momento") from exc


@router.post("/core/sync")
async def sync_core_data(
    request: CoreSyncRequest = Body(default_factory=CoreSyncRequest),
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
    settings: Any = Depends(get_app_settings),
) -> dict[str, Any]:
    """Synchronize feeds and return snapshots without executing orders."""
    try:
        return await manager.command_manager.sync_market(
            symbols=request.symbols or settings.SYMBOLS,
            limit=request.limit,
            offline=request.offline,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Falha na sincronização do core: %s", exc)
        raise HTTPException(status_code=503, detail="sincronização indisponível no momento") from exc


@router.post("/market-data/collect")
async def collect_market_data(
    request: MarketDataCollectionRequest,
    current_user: dict[str, Any] = Depends(get_admin_user),
    manager: Any = Depends(get_trading_manager),
    settings: Any = Depends(get_app_settings),
) -> dict[str, Any]:
    """Collect licensed/read-only OHLCV sources; never updates the live trading feed."""
    if not settings.MARKET_DATA_INGESTION_ENABLED:
        raise HTTPException(status_code=503, detail={"code": "market_data_ingestion_disabled"})
    try:
        return await manager.command_manager.collect_market_data(**request.model_dump())
    except MarketDataCollectionError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
    except ProviderCollectionError as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code}) from exc
    except Exception as exc:
        # Do not log arbitrary provider exceptions: query URLs can contain API keys.
        logger.error("Market-data collection failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="coleta indisponível no momento") from exc


@router.get("/integrations/catalog")
async def integrations_catalog(
    current_user: dict[str, Any] = Depends(get_admin_user),
    settings: Any = Depends(get_app_settings),
) -> dict[str, Any]:
    """Return metadata only; credentials and provider health never cross this API."""
    return {"providers": build_provider_catalog(settings)}


@router.get("/api/optimize_sharpe")
async def optimize_sharpe(
    asset_list: str,
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
    settings: Any = Depends(get_app_settings),
) -> dict[str, Any]:
    requested_assets = [value.strip() for value in asset_list.split(",") if value.strip()]
    if not requested_assets:
        raise HTTPException(status_code=400, detail="asset_list não pode ser vazio")
    symbol = requested_assets[0]
    try:
        historical_data = await manager.exchange_connector.get_historical_data(
            symbol,
            settings.TIMEFRAME,
            limit=min(8760, 10000),
        )
        # Keep ML/optimization imports off API import/startup paths.
        from risk.strategy_optimizer import OptimizationBudget, StrategyOptimizer

        optimizer = StrategyOptimizer(
            settings,
            manager.backtest_engine.db_manager,
            budget=OptimizationBudget(min_trades=settings.OPTIMIZER_MIN_TRADES,
                                       max_evaluations=settings.OPTIMIZER_MAX_EVALUATIONS,
                                       max_seconds=settings.OPTIMIZER_MAX_SECONDS,
                                       validation_fraction=settings.OPTIMIZER_VALIDATION_FRACTION),
        )
        recommendation = await optimizer.optimize_async(
            symbol, historical_data, strategy_name="API Sharpe Optimization",
        )
        return {"requested_assets": requested_assets, "optimized_asset": symbol,
                "orders_sent": 0, "recommendation": recommendation}
    except Exception as exc:
        logger.exception("Falha na otimização Sharpe para %s", symbol)
        raise HTTPException(status_code=503, detail="otimização indisponível no momento") from exc
