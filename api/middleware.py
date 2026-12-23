from __future__ import annotations

import hashlib
import logging
import re
import time
import uuid
from typing import Callable

from fastapi import Request
from fastapi.routing import APIRoute
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from security.distributed_rate_limiter import build_rate_limiter
from monitoring.structured_logging import correlation_id_var
from monitoring.metrics import API_HTTP_LATENCY, API_HTTP_REQUESTS

logger = logging.getLogger("zia.http")
_CORRELATION_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    return str(getattr(route, "path", "unmatched"))[:128]


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    """Propaga um ID não sensível para correlacionar request, logs e métricas."""

    async def dispatch(self, request: Request, call_next: Callable):
        candidate = request.headers.get("x-correlation-id", "").strip()
        correlation_id = candidate if _CORRELATION_RE.fullmatch(candidate) else uuid.uuid4().hex
        token = correlation_id_var.set(correlation_id)
        request.state.correlation_id = correlation_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            elapsed = time.perf_counter() - started
            method = request.method if request.method in _METHODS else "OTHER"
            route = _route_template(request)
            API_HTTP_REQUESTS.labels(method, route, "500").inc()
            API_HTTP_LATENCY.labels(method, route).observe(elapsed)
            logger.exception("request_failed", extra={"structured_data": {"method": method, "route": route, "status": 500, "duration_ms": round(elapsed * 1000, 2)}})
            raise
        else:
            elapsed = time.perf_counter() - started
            method = request.method if request.method in _METHODS else "OTHER"
            route = _route_template(request)
            API_HTTP_REQUESTS.labels(method, route, str(response.status_code)).inc()
            API_HTTP_LATENCY.labels(method, route).observe(elapsed)
            logger.info("http_request", extra={"structured_data": {"method": method, "route": route, "status": response.status_code, "duration_ms": round(elapsed * 1000, 2)}})
            response.headers["X-Correlation-ID"] = correlation_id
            return response
        finally:
            correlation_id_var.reset(token)


class RequestRateLimitMiddleware(BaseHTTPMiddleware):
    """Rate limit por IP e por token/usuário antes das rotas.

    B4-RL: com ``RATE_LIMIT_BACKEND=redis`` o contador é compartilhado entre
    workers; sem Redis o processo cai para o contador local (health degradado).
    ``X-Forwarded-For`` só é confiado com ``RATE_LIMIT_TRUST_PROXY=true``;
    caso contrário o cliente forja o header e escapa do limite por IP.
    """

    def __init__(self, app, settings) -> None:
        super().__init__(app)
        self.settings = settings
        self.ip_limiter = build_rate_limiter(
            settings,
            scope="ip",
            limit=max(1, min(int(settings.API_RATE_LIMIT_BY_IP), 10000)),
            interval=settings.API_RATE_LIMIT_INTERVAL,
        )
        self.user_limiter = build_rate_limiter(
            settings,
            scope="user",
            limit=max(1, min(int(settings.API_RATE_LIMIT_BY_USER), 10000)),
            interval=settings.API_RATE_LIMIT_INTERVAL,
        )
        self.trust_proxy = bool(getattr(settings, "RATE_LIMIT_TRUST_PROXY", False))

    def _client_ip(self, request: Request) -> str:
        if self.trust_proxy:
            forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            if forwarded:
                return forwarded
        return request.client.host if request.client else "unknown"

    @staticmethod
    def _user_key(request: Request) -> str:
        authorization = request.headers.get("authorization", "")
        if not authorization:
            return "anonymous"
        return "token:" + hashlib.sha256(authorization.encode("utf-8")).hexdigest()[:24]

    async def _reject(self, scope: str, limiter, key: str) -> JSONResponse:
        retry_after = await limiter.retry_after(key)
        return JSONResponse(
            status_code=429,
            content={"detail": "rate_limit_exceeded", "scope": scope},
            headers={"Retry-After": str(max(1, min(int(retry_after), 3600)))},
        )

    async def dispatch(self, request: Request, call_next: Callable):
        ip_key = self._client_ip(request)
        decision = await self.ip_limiter.check(ip_key)
        if not decision.allowed:
            return await self._reject("ip", self.ip_limiter, ip_key)
        user_key = self._user_key(request)
        decision = await self.user_limiter.check(user_key)
        if not decision.allowed:
            return await self._reject("user", self.user_limiter, user_key)
        return await call_next(request)
