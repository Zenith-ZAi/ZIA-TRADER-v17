"""Health, liveness, metrics, and minimal service metadata routes."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from prometheus_client import generate_latest

from api.dependencies import get_current_active_user
from api.runtime_services import health_payload

router = APIRouter()


@router.get("/livez")
async def livez() -> dict[str, str]:
    """Process liveness only; dependency failures must not restart-loop the API."""
    return {"status": "alive"}


@router.get("/readyz")
async def readyz(request: Request) -> dict[str, Any]:
    """Dependency readiness, fail closed if DB or required Redis is unavailable."""
    return health_payload(request.app)


@router.get("/healthz")
async def healthz(request: Request) -> dict[str, Any]:
    """Backward-compatible readiness response; no secrets are returned."""
    return health_payload(request.app)


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    """Detailed operational health for the proxy and supervised operation."""
    return health_payload(request.app)


@router.get("/metrics")
async def metrics(request: Request) -> Response:
    # B18: scrape autenticado quando METRICS_TOKEN está configurado (obrigatório em VPS).
    token = str(getattr(request.app.state.settings, "METRICS_TOKEN", "") or "")
    if token:
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(value, token):
            return Response("Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return Response(generate_latest(), media_type="text/plain")


@router.get("/")
async def root_rate_limited(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_active_user),
) -> dict[str, str]:
    settings = request.app.state.settings
    return {
        "project": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "running",
    }
