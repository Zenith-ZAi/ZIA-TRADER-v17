"""Exchange connection manager for per-user credentials (B4).

The manager only *validates* credentials against the exchange selected by the
credential environment. It never selects an environment from user input beyond
the enum (`testnet`/`demo`/`live`), never follows redirects, pins the host per
environment and never logs or returns secrets.

Live host access additionally requires the global live gate
(`EXCHANGE_LIVE_CONNECTION_ENABLED` and `LIVE_RISK_CONFIG_APPROVED`); with the
gate closed a live validation is refused before any network call.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlencode, urlparse

import httpx

from security.exchange_credentials import ExchangeCredentials

_ENV_HOSTS = {
    "testnet": "testnet.binance.vision",
    "demo": "demo-api.binance.com",
    "live": "api.binance.com",
}
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ERROR_CODES = {
    -2015: "invalid_key_or_permissions",
    -2014: "invalid_key_format",
    -1022: "signature_invalid",
    -1021: "timestamp_invalid",
    -1003: "rate_limited",
    418: "ip_banned",
    451: "restricted_location",
}


class ExchangeConnectionError(RuntimeError):
    """Falha de configuração/transporte; mensagem sem segredo."""


class LiveConnectionRefused(ExchangeConnectionError):
    """Live fechado por flag global."""


@dataclass(frozen=True)
class ValidationResult:
    passed: bool
    status: str
    account_identity: str | None = None
    permissions: tuple[str, ...] = ()
    error_code: str | None = None
    http_status: int | None = None
    latency_ms: int | None = None
    detail: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"ValidationResult(passed={self.passed}, status={self.status!r}, "
            f"error_code={self.error_code!r}, http_status={self.http_status})"
        )


class ExchangeConnectionManager:
    """Validates exchange credentials with host pinning and timeouts."""

    def __init__(
        self,
        settings: Any,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float | None = None,
        allow_localhost: bool | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._timeout = float(
            timeout_seconds
            if timeout_seconds is not None
            else getattr(settings, "EXCHANGE_CREDENTIAL_VALIDATION_TIMEOUT_SECONDS", 10.0)
        )
        env_name = str(getattr(settings, "ENVIRONMENT", "development") or "development").lower()
        self._allow_localhost = (
            bool(allow_localhost)
            if allow_localhost is not None
            else env_name in {"test", "testing", "development", "dev", "local"}
        )

    # -------------------------------------------------------------- config
    def _settings_url(self, environment: str) -> str:
        if environment == "testnet":
            value = getattr(self._settings, "BINANCE_BASE_URL_TESTNET", "")
        elif environment == "demo":
            value = getattr(self._settings, "BINANCE_BASE_URL_DEMO", "")
        elif environment == "live":
            value = getattr(self._settings, "BINANCE_LIVE_BASE_URL", "")
        else:  # pragma: no cover - defensive
            raise ExchangeConnectionError("ambiente inválido")
        text = str(value or "").strip()
        if not text:
            raise ExchangeConnectionError(f"URL de {environment} não configurada")
        return text.rstrip("/")

    def _pinned_base_url(self, environment: str) -> str:
        raw = self._settings_url(environment)
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        expected = _ENV_HOSTS.get(environment, "")
        if host in _LOCAL_HOSTS:
            if not self._allow_localhost:
                raise ExchangeConnectionError("host local não é permitido fora de desenvolvimento")
            if parsed.scheme not in {"http", "https"}:
                raise ExchangeConnectionError("esquema de URL inválido")
        else:
            if parsed.scheme != "https":
                raise ExchangeConnectionError("conexão com exchange exige HTTPS")
            if host != expected:
                raise ExchangeConnectionError(
                    f"host {host!r} não é o host fixado para {environment}"
                )
        if parsed.username or parsed.password:
            raise ExchangeConnectionError("URL de exchange não pode conter credenciais")
        if parsed.query or parsed.fragment:
            raise ExchangeConnectionError("URL de exchange não pode conter query/fragmento")
        path = parsed.path.rstrip("/")
        if not path.endswith("/api"):
            path = f"{path}/api" if path else "/api"
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    def _live_open(self) -> bool:
        return bool(
            getattr(self._settings, "EXCHANGE_LIVE_CONNECTION_ENABLED", False)
            and getattr(self._settings, "LIVE_RISK_CONFIG_APPROVED", False)
        )

    # ------------------------------------------------------------- signing
    @staticmethod
    def _signed_query(secret: str, params: dict[str, Any]) -> str:
        query = urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
        signature = hmac.new(
            secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return f"{query}&signature={signature}"

    def _client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(self._timeout),
            "follow_redirects": False,
            "trust_env": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    # ---------------------------------------------------------- validation
    def validate(
        self,
        *,
        exchange: str,
        environment: str,
        credentials: ExchangeCredentials,
    ) -> ValidationResult:
        env = str(environment or "").strip().lower()
        if env not in _ENV_HOSTS:
            raise ExchangeConnectionError("ambiente inválido")
        if env == "live" and not self._live_open():
            raise LiveConnectionRefused(
                "live fechado: EXCHANGE_LIVE_CONNECTION_ENABLED e LIVE_RISK_CONFIG_APPROVED devem ser true"
            )
        if not credentials.api_key or not credentials.secret_key:
            raise ExchangeConnectionError("credenciais ausentes")
        base = self._pinned_base_url(env)
        params = {
            "timestamp": int(time.time() * 1000),
            "recvWindow": int(getattr(self._settings, "BINANCE_RECV_WINDOW", 5000)),
        }
        query = self._signed_query(credentials.secret_key, params)
        url = f"{base}/v3/account?{query}"
        started = time.monotonic()
        try:
            with self._client() as client:
                response = client.get(url, headers={"X-MBX-APIKEY": credentials.api_key})
        except httpx.TimeoutException:
            return ValidationResult(
                passed=False,
                status="failed",
                error_code="timeout",
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        except httpx.HTTPError:
            return ValidationResult(
                passed=False,
                status="failed",
                error_code="transport_error",
                latency_ms=int((time.monotonic() - started) * 1000),
            )
        latency_ms = int((time.monotonic() - started) * 1000)
        if 300 <= response.status_code < 400:
            return ValidationResult(
                passed=False,
                status="failed",
                error_code="unexpected_redirect",
                http_status=response.status_code,
                latency_ms=latency_ms,
            )
        try:
            payload = response.json()
        except ValueError:
            return ValidationResult(
                passed=False,
                status="failed",
                error_code="invalid_json",
                http_status=response.status_code,
                latency_ms=latency_ms,
            )
        code = payload.get("code") if isinstance(payload, dict) else None
        if response.status_code >= 400 or (isinstance(code, int) and code < 0):
            error = _ERROR_CODES.get(code) if isinstance(code, int) else None
            if error is None:
                error = _ERROR_CODES.get(response.status_code)
            if error is None and response.status_code in {401, 403}:
                error = "authentication_failed"
            if response.status_code == 429:
                error = "rate_limited"
            if error is None:
                error = "exchange_error"
            return ValidationResult(
                passed=False,
                status="failed",
                error_code=error,
                http_status=response.status_code,
                latency_ms=latency_ms,
                detail={"exchange_code": code} if isinstance(code, int) else {},
            )
        if not isinstance(payload, dict):
            return ValidationResult(
                passed=False,
                status="failed",
                error_code="invalid_payload",
                http_status=response.status_code,
                latency_ms=latency_ms,
            )
        permissions = payload.get("permissions") or []
        if isinstance(permissions, str):
            permissions = [permissions]
        permissions_tuple = tuple(sorted({str(item)[:32] for item in permissions}))
        account_type = payload.get("accountType")
        identity = str(account_type)[:32] if account_type else None
        if not permissions_tuple:
            # Some sandbox responses omit permissions; authenticated but
            # permission scope could not be verified.
            return ValidationResult(
                passed=True,
                status="permissions_unverified",
                account_identity=identity,
                permissions=(),
                http_status=response.status_code,
                latency_ms=latency_ms,
            )
        return ValidationResult(
            passed=True,
            status="passed",
            account_identity=identity,
            permissions=permissions_tuple,
            http_status=response.status_code,
            latency_ms=latency_ms,
        )

    def __repr__(self) -> str:  # pragma: no cover
        return "ExchangeConnectionManager(hosts=testnet|demo|live)"
