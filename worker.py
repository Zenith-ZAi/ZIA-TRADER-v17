"""Processo separado para executar os motores em ambiente persistente."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path

from config.settings import settings
from core.manager import TradingManager
from database_manager import DatabaseManager
from monitoring.structured_logging import configure_json_logging
from config.startup_validation import validate_startup_configuration
from monitoring.metrics import WORKER_HEALTHY, WORKER_HEARTBEAT_TIMESTAMP, WORKER_RESTARTS

configure_json_logging()
logger = logging.getLogger(__name__)


def _heartbeat(path: Path, healthy: bool) -> None:
    """Atomic, non-sensitive heartbeat; no exchange or account data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"timestamp": time.time(), "pid": os.getpid(), "healthy": healthy, "trading_started": False}), encoding="utf-8")
    os.replace(temporary, path)
    WORKER_HEARTBEAT_TIMESTAMP.set(time.time())
    WORKER_HEALTHY.set(int(healthy))


async def _infrastructure_probe(manager: TradingManager) -> bool:
    def probe() -> bool:
        with manager.db_manager.engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        health = manager.redis_cache.health()
        if bool(getattr(settings, "REQUIRE_PERSISTENT_REDIS", False)) and not health.get("persistent"):
            return False
        return bool(health.get("reachable", False)) if health.get("persistent") else True

    return await asyncio.wait_for(asyncio.to_thread(probe), timeout=5.0)


async def run_worker() -> None:
    validate_startup_configuration(settings)
    db_manager = DatabaseManager(settings.DATABASE_URL)
    manager = None
    tasks: list[asyncio.Task] = []
    try:
        if settings.REQUIRE_PERSISTENT_DATABASE and settings.DATABASE_URL.startswith("sqlite:"):
            raise RuntimeError("PostgreSQL persistente obrigatório no ambiente do worker")
        db_manager.create_tables()
        manager = TradingManager(settings, db_manager)
        if settings.REQUIRE_PERSISTENT_REDIS and not manager.redis_cache.is_persistent:
            raise RuntimeError("Redis persistente obrigatório no ambiente do worker")
        await manager.exchange_connector.connect()
        reconciliation = await manager.reconcile()
        reconciliation_status = reconciliation.get("status") if isinstance(reconciliation, dict) else None
        logger.info("Reconciliação inicial concluída: %s", reconciliation_status or "unknown")

        if not settings.AUTO_START_ENGINES:
            logger.info("AUTO_START_ENGINES=false; serviços de infraestrutura verificados, nenhum motor de negociação será iniciado.")
            if reconciliation_status != "ok":
                logger.warning("Reconciliação exige intervenção; engines permanecem bloqueadas: %s", reconciliation)
            idle_seconds = int(getattr(settings, "WORKER_IDLE_SECONDS", 0))
            if idle_seconds <= 0:
                return
            WORKER_RESTARTS.inc()
            heartbeat_path = Path(str(getattr(settings, "WORKER_HEARTBEAT_PATH", "/tmp/zia_worker_heartbeat.json")))
            while True:
                _heartbeat(heartbeat_path, reconciliation_status == "ok")
                await asyncio.sleep(idle_seconds)
                if not await _infrastructure_probe(manager):
                    _heartbeat(heartbeat_path, False)
                    raise RuntimeError("worker idle: dependência persistente indisponível; aguardar supervisão")

        if reconciliation_status != "ok":
            logger.error("Reconciliação não saudável/completa; motores permanecem bloqueados: %s", reconciliation)
            raise RuntimeError("reconciliação inicial não está explicitamente saudável; engines não iniciadas")

        tasks.append(asyncio.create_task(manager.start_trading(), name="zia-worker-trading"))
        if settings.SNIPER_ENABLED:
            tasks.append(asyncio.create_task(manager.start_sniper(), name="zia-worker-sniper"))
        else:
            logger.info("SNIPER_ENABLED=false; somente o motor principal foi habilitado pelo auto-start.")

        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        logger.info("Cancelamento recebido pelo worker.")
        raise
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if manager is not None:
            await manager.stop_all()
        db_manager.engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("Worker encerrado pelo operador.")
