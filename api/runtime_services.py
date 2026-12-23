"""Application-scoped runtime status and engine lifecycle operations."""

from __future__ import annotations

import asyncio
import json
import time
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from execution.live_authorization import execution_gate_status
from monitoring.metrics import (
    EXCHANGE_CONNECTED,
    MARKET_DATA_AGE_SECONDS,
    WORKER_HEALTHY,
    WORKER_HEARTBEAT_TIMESTAMP,
)

logger = logging.getLogger(__name__)


def engine_tasks_for(application: Any) -> dict[str, asyncio.Task[Any]]:
    tasks = getattr(application.state, "engine_tasks", None)
    if tasks is None:
        tasks = {}
        application.state.engine_tasks = tasks
    return tasks


def engine_lifecycle_lock(application: Any) -> asyncio.Lock:
    lock = getattr(application.state, "engine_start_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        application.state.engine_start_lock = lock
    return lock


def runtime_status_payload(application: Any) -> dict[str, Any]:
    runtime = get_runtime_from_application(application)
    manager = runtime.trading_manager
    tasks = engine_tasks_for(application)
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "engines": {
            name: bool(task and not task.done())
            for name, task in tasks.items()
        },
        "runtime": manager.runtime_status(),
        "exchange": {
            "connected": manager.exchange_connector.is_connected,
            "mode": application.state.settings.BINANCE_MODE,
        },
        "redis": manager.redis_cache.health(),
        "news_providers": manager.news_processor.health(),
    }


def authoritative_operations_status(application: Any) -> dict[str, Any]:
    """Safe read-only status shared by HTTP and WebSocket.

    This is not multi-tenant identity isolation and does not verify remote
    exchange balances during polling. Missing evidence remains explicitly null.
    """
    runtime = get_runtime_from_application(application)
    manager = runtime.trading_manager
    db = runtime.db_manager
    settings = application.state.settings
    account_id = getattr(getattr(manager, "execution_engine", None), "account_id", "default_account")
    account = db.get_account_state(account_id)
    position_reader = getattr(db, "get_open_runtime_positions", None) or db.get_open_positions
    positions = position_reader(account_id)
    daily = db.get_daily_pnl(account_id, datetime.now(timezone.utc).replace(tzinfo=None))
    order_manager = getattr(manager, "order_manager", None)
    report = getattr(getattr(order_manager, "gates", None), "last_report", None)
    virtual_available = (
        callable(getattr(order_manager, "submit", None))
        and getattr(manager.exchange_connector, "execution_environment", None) == "simulated"
    )
    preflight_path = Path(__file__).resolve().parents[1] / "docs/evidence/b14/model_preflight/model_preflight.json"
    models = None
    if preflight_path.is_file():
        try:
            data = json.loads(preflight_path.read_text())
            models = [{"model_id": item.get("model_id"), "result": item.get("result"), "model_version": (item.get("actual") or {}).get("model_version"), "model_class": (item.get("actual") or {}).get("model_class")} for item in data.get("models", [])]
        except (ValueError, OSError):
            models = [{"result": "BLOCKED", "reason": "preflight_evidence_unreadable"}]
    payload = runtime_status_payload(application)
    payload.update({
        "authoritative": True,
        "account_scope": {"account_id": account_id, "mode": getattr(settings, "TENANT_MODE", "single"), "multi_tenant_enabled": False},
        "balance": float(account.balance) if account else None,
        "initial_capital": float(account.initial_capital) if account else None,
        "daily_pnl": float(daily.pnl) if daily else None,
        "open_positions": [{"symbol": item.symbol, "quantity": float(item.quantity), "entry_price": float(item.entry_price), "current_price": float(item.current_price), "unrealized_pnl": float(item.unrealized_pnl or 0.0), "execution_environment": "runtime_persisted_not_live_verified"} for item in positions],
        "safety": {"environment": settings.ENVIRONMENT, "live_trading_enabled": bool(settings.LIVE_TRADING_ENABLED), "live_mode": bool(settings.LIVE_MODE), "live_kill_switch": bool(settings.LIVE_KILL_SWITCH), "autonomous_trading_enabled": bool(settings.AUTONOMOUS_TRADING_ENABLED), "neural_models_enabled": bool(settings.NEURAL_MODELS_ENABLED), "manual_trading_enabled": bool(settings.MANUAL_TRADING_ENABLED)},
        "gate_status": {"schema_version": "b14_gate_status_v1", "authoritative_backend": True, "evaluated_at": report.evaluated_at.isoformat() if report else None, "phase": report.phase if report else None, "allowed": report.allowed if report else None, "failed_gate": report.failed_gate if report else None, "reasons": list(report.reasons) if report else ["no_authorization_evaluated"], "gates": [{"gate_id": gate.gate_id, "passed": gate.passed, "status": gate.status, "reason": gate.reason} for gate in report.gates] if report else [{"gate_id": f"G{i}", "passed": None, "status": "unverified", "reason": "not_evaluated"} for i in range(1, 13)]},
        "models": models, "model_status": "preflight_evidence_available" if models else "preflight_not_run",
        "broker": {"status": "connected" if manager.exchange_connector.is_connected else "disconnected", "mode": settings.BINANCE_MODE, "balances_verified_remotely": False, "cancel_requires_verified_ownership": True},
        "ledger": {"status": "available_runtime_persisted", "open_positions": len(positions), "fill_balance_reconciliation": "not_performed_in_polling", "real_exchange_fills": False},
        "virtual_execution": {"available": virtual_available, "execution_environment": "simulated", "monitor_endpoint": "/execution/status", "production_authorized": False},
        "production_eligible": False,
    })
    return payload


def get_runtime_from_application(application: Any) -> Any:
    runtime = getattr(application.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="application_runtime_not_started")
    return runtime


def health_payload(application: Any) -> dict[str, Any]:
    settings = application.state.settings
    runtime = get_runtime_from_application(application)
    db_manager = runtime.db_manager
    manager = runtime.trading_manager
    try:
        with db_manager.engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        database_persistent = not settings.DATABASE_URL.startswith("sqlite:")
        redis_health = manager.redis_cache.health()
        if settings.REQUIRE_PERSISTENT_DATABASE and not database_persistent:
            raise RuntimeError("PostgreSQL persistente obrigatório")
        if settings.REQUIRE_PERSISTENT_REDIS and not bool(redis_health.get("persistent")):
            raise RuntimeError("Redis persistente obrigatório")
        if bool(redis_health.get("persistent")) and not bool(redis_health.get("reachable", False)):
            raise RuntimeError("Redis configurado está indisponível")
        providers = manager.news_processor.health()
        latest = db_manager.get_ai_observations(limit=1)
        last_data_timestamp = (
            latest[0].observed_at.isoformat()
            if latest and latest[0].observed_at
            else None
        )
        provider_degraded = (
            any(
                not bool(value.get("ok", False))
                for value in providers.values()
                if value.get("enabled", True) is not False
            )
            if providers
            else False
        )
        connected = bool(manager.exchange_connector.is_connected)
        EXCHANGE_CONNECTED.set(int(connected))
        age_seconds = -1.0
        if latest and latest[0].observed_at:
            observed = latest[0].observed_at
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=timezone.utc)
            age_seconds = max(0.0, (datetime.now(timezone.utc) - observed).total_seconds())
        MARKET_DATA_AGE_SECONDS.set(age_seconds)
        worker_heartbeat = None
        heartbeat_path = Path(str(getattr(settings, "WORKER_HEARTBEAT_PATH", ""))) if getattr(settings, "WORKER_HEARTBEAT_PATH", None) else None
        if heartbeat_path is not None and heartbeat_path.is_file():
            try:
                beat = json.loads(heartbeat_path.read_text(encoding="utf-8"))
                heartbeat_ts = float(beat["timestamp"])
                age = max(0.0, time.time() - heartbeat_ts)
                healthy = bool(beat.get("healthy")) and age <= float(getattr(settings, "WORKER_HEARTBEAT_MAX_AGE_SECONDS", 180))
                WORKER_HEARTBEAT_TIMESTAMP.set(heartbeat_ts)
                WORKER_HEALTHY.set(int(healthy))
                worker_heartbeat = {"healthy": healthy, "age_seconds": round(age, 3)}
            except (ValueError, TypeError, KeyError, OSError):
                WORKER_HEALTHY.set(0)
                worker_heartbeat = {"healthy": False, "reason": "heartbeat_invalid"}
        return {
            "status": "degraded" if provider_degraded else "ok",
            "service": settings.PROJECT_NAME,
            "version": settings.VERSION,
            "exchange_connected": connected,
            "database": {"persistent": database_persistent, "reachable": True},
            "redis": redis_health,
            "worker": worker_heartbeat,
            "news_providers": providers,
            "last_data_timestamp": last_data_timestamp,
            "engines": {
                name: bool(task and not task.done())
                for name, task in engine_tasks_for(application).items()
            },
            "live_trading_enabled": settings.LIVE_TRADING_ENABLED,
            "live_mode": settings.LIVE_MODE,
            "execution_gates": execution_gate_status(settings),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Falha no healthcheck: %s", exc)
        raise HTTPException(status_code=503, detail="service_unhealthy") from exc


async def ensure_reconciliation_ok(application: Any, name: str) -> None:
    """Block engine start whenever order recovery is not explicitly healthy."""
    runtime = get_runtime_from_application(application)
    try:
        reconciliation = await runtime.trading_manager.reconcile()
    except Exception as exc:
        logger.exception("Reconciliação pré-start falhou; motor %s permanecerá parado.", name)
        raise HTTPException(
            status_code=503,
            detail="Reconciliação de ordens indisponível; início do motor bloqueado.",
        ) from exc
    if reconciliation.get("status") != "ok":
        logger.error("Reconciliação pré-start requer atenção; motor %s permanecerá parado.", name)
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Reconciliação de ordens requer intervenção; início do motor bloqueado.",
                "reconciliation": reconciliation,
            },
        )


async def start_engine(
    application: Any,
    name: str,
    factory: Callable[[], Any],
    *,
    preflight: bool = True,
) -> bool:
    """Start one engine per app after connection and fail-closed reconciliation."""
    settings = application.state.settings
    runtime = get_runtime_from_application(application)
    if name == "sniper" and not bool(getattr(settings, "SNIPER_ENABLED", False)):
        raise HTTPException(status_code=409, detail="sniper_disabled: SNIPER_ENABLED=false")
    async with engine_lifecycle_lock(application):
        tasks = engine_tasks_for(application)
        current_task = tasks.get(name)
        if current_task and not current_task.done():
            return False
        connector = runtime.trading_manager.exchange_connector
        if not connector.is_connected:
            await connector.connect()
        if preflight:
            await ensure_reconciliation_ok(application, name)
        task = asyncio.create_task(factory(), name=f"zia-{name}")
        tasks[name] = task
        return True


async def stop_engines(application: Any, manager: Any) -> None:
    """Linearize stop against in-flight starts, then cancel their tasks."""
    async with engine_lifecycle_lock(application):
        try:
            await manager.stop_engines()
        finally:
            await stop_engine_tasks(application)


async def stop_engine_tasks(application: Any) -> None:
    tasks_by_name = engine_tasks_for(application)
    tasks = [task for task in tasks_by_name.values() if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    tasks_by_name.clear()
