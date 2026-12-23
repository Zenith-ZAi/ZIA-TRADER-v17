"""FastAPI application factory and process-scoped lifespan ownership."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from api.routers.auth import router as auth_router
from api.routers.identity import router as identity_router
from api.routers.exchange_credentials import router as credentials_router
from api.routers.live_admin import router as live_admin_router
from api.routers.engines import router as engines_router
from api.frontend import router as frontend_router
from api.routers.health import router as health_router
from api.routers.market import router as market_router
from api.routers.operations import router as operations_router
from api.runtime_services import start_engine, stop_engine_tasks
from api.middleware import CorrelationIdMiddleware, RequestRateLimitMiddleware
from config.settings import Settings, settings as default_settings
from config.startup_validation import validate_startup_configuration

logger = logging.getLogger(__name__)
RuntimeBuilder = Callable[[Settings], Awaitable[Any]]


def _build_b4_services(application: FastAPI, config: Settings, runtime: Any) -> None:
    """Build B4 identity/credential services when a real DB session factory exists."""
    session_factory = getattr(getattr(runtime, "db_manager", None), "SessionLocal", None)
    if session_factory is None:
        logger.warning("B4: runtime sem SessionLocal; serviços de identidade desativados.")
        return
    from core.execution_identity import ExecutionConnectorFactory
    from execution.live_gate import LiveGate
    from security.live_arm_store import LiveArmStore
    from security.exchange_connection_manager import ExchangeConnectionManager
    from security.exchange_credential_service import ExchangeCredentialService
    from security.identity import AuthService
    from security.user_credential_vault import build_exchange_credential_vault

    application.state.auth_service = AuthService(session_factory, config)
    vault = build_exchange_credential_vault(config, session_factory)
    application.state.credential_service = ExchangeCredentialService(
        config, session_factory, vault
    )
    application.state.live_gate = LiveGate(config, session_factory)
    application.state.live_arm_store = LiveArmStore(session_factory, config)
    application.state.execution_factory = ExecutionConnectorFactory(
        config,
        application.state.credential_service,
        application.state.live_gate,
        arms=application.state.live_arm_store,
    )
    application.state.connection_manager = ExchangeConnectionManager(config)


def create_app(
    app_settings: Settings | None = None,
    *,
    runtime_builder: RuntimeBuilder | None = None,
) -> FastAPI:
    """Create an isolated ASGI app; no DB, manager, or network IO occurs here.

    `runtime_builder` is injectable for tests and alternate process composition.
    Its default is imported lazily inside the lifespan to keep heavyweight trading
    and ML dependencies off API module-import paths.
    """
    config = app_settings or default_settings

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.runtime = None
        application.state.engine_tasks = {}
        application.state.engine_start_lock = None
        try:
            validate_startup_configuration(config)
            from monitoring.structured_logging import configure_json_logging
            from monitoring.telemetry.telemetry_setup import setup_telemetry

            configure_json_logging()
            setup_telemetry(application, app_settings=config)
            builder = runtime_builder
            if builder is None:
                from api.application_runtime import build_application_runtime

                builder = build_application_runtime
            runtime = await builder(config)
            application.state.runtime = runtime
            _build_b4_services(application, config, runtime)
            if config.AUTO_START_ENGINES:
                try:
                    from api.runtime_services import ensure_reconciliation_ok

                    await ensure_reconciliation_ok(application, "auto-start")
                except HTTPException as exc:
                    logger.error("Motores não iniciados após restart: %s", exc.detail)
                else:
                    await start_engine(
                        application,
                        "trading",
                        runtime.trading_manager.start_trading,
                        preflight=False,
                    )
                    if config.SNIPER_ENABLED:
                        await start_engine(
                            application,
                            "sniper",
                            runtime.trading_manager.start_sniper,
                            preflight=False,
                        )
                    else:
                        logger.info(
                            "SNIPER_ENABLED=false; somente o motor principal foi considerado no auto-start."
                        )
            else:
                logger.info("Motores não iniciados automaticamente; use os endpoints de controle.")
            yield
        finally:
            logger.info("Desligando motores e encerrando runtime ASGI...")
            await stop_engine_tasks(application)
            runtime = getattr(application.state, "runtime", None)
            application.state.runtime = None
            if runtime is not None:
                await runtime.close()
            logger.info("Runtime ASGI encerrado.")

    application = FastAPI(
        title=config.PROJECT_NAME,
        version=config.VERSION,
        lifespan=lifespan,
    )
    application.state.settings = config
    application.state.runtime = None
    application.state.engine_tasks = {}
    application.state.engine_start_lock = None
    application.state.auth_service = None
    application.state.credential_service = None
    application.state.live_gate = None
    application.state.connection_manager = None
    application.state.live_arm_store = None
    application.state.execution_factory = None

    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(identity_router)
    application.include_router(credentials_router)
    application.include_router(live_admin_router)
    application.include_router(operations_router)
    application.include_router(market_router)
    application.include_router(engines_router)
    application.include_router(frontend_router)

    allowed_origins = [
        origin.strip()
        for origin in config.CORS_ALLOWED_ORIGINS.split(",")
        if origin.strip()
    ]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=config.CORS_ALLOW_CREDENTIALS,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    application.add_middleware(RequestRateLimitMiddleware, settings=config)
    application.add_middleware(CorrelationIdMiddleware)
    return application
