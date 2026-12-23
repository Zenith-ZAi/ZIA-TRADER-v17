"""Binance user-data stream por usuário via WebSocket API (B4-WS).

A Binance removeu o REST de ``listenKey``: ``POST /api/v3/userDataStream``
responde **HTTP 410 (Gone)** na Testnet (evidência em
``docs/ENGINEERING_B4_REAL_INTEGRATIONS.md``). O mecanismo atual é a WebSocket
API: ``userDataStream.subscribe.signature``, que autentica a sessão com HMAC e
devolve um ``subscriptionId``; os eventos chegam na mesma conexão.

Este módulo:

1. resolve a credencial do usuário no cofre, no ambiente da própria credencial
   (testnet/demo/live nunca se misturam);
2. assina os parâmetros (``apiKey``, ``recvWindow``, ``timestamp``) com
   HMAC-SHA256 em tempo de conexão — nada de chave persistida;
3. conecta em ``wss://<host fixado>/ws-api/v3``, envia a assinatura e exige
   resposta ``status=200`` antes de processar eventos;
4. entrega eventos (``executionReport``, ``outboundAccountPosition``,
   ``balanceUpdate``) a um handler que nunca executa ordens por conta própria;
5. reconecta com backoff limitado e reenvia a assinatura a cada sessão;
6. redige apiKey/assinatura de logs, ``repr`` e mensagens de erro.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import websockets

from execution.ws_foundation import StreamState
from security.exchange_credential_service import ExchangeCredentialService
from security.identity import AuthenticatedUser

logger = logging.getLogger(__name__)

_WS_API_HOSTS = {
    "testnet": "ws-api.testnet.binance.vision",
    "demo": "ws-api.binance.com",
    "live": "ws-api.binance.com",
}
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SUBSCRIBE_METHOD = "userDataStream.subscribe.signature"
_TERMINATED_EVENTS = frozenset({"eventStreamTerminated", "listenKeyExpired"})


class UserDataStreamError(RuntimeError):
    code = "user_data_stream_error"
    status_code = 502


class UserDataStreamConfigError(UserDataStreamError):
    code = "user_data_stream_config"
    status_code = 400


@dataclass
class UserDataStats:
    subscriptions: int = 0
    messages: int = 0
    invalid_messages: int = 0
    duplicates: int = 0
    stream_terminated: int = 0
    reconnects: int = 0
    state: StreamState = StreamState.DISCONNECTED
    last_error: str | None = None
    messages_by_type: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "subscriptions": self.subscriptions,
            "messages": self.messages,
            "invalid_messages": self.invalid_messages,
            "duplicates": self.duplicates,
            "stream_terminated": self.stream_terminated,
            "reconnects": self.reconnects,
            "state": self.state.value,
            "last_error": self.last_error,
            "messages_by_type": dict(self.messages_by_type),
        }


def _redact(text: str, *secrets: str) -> str:
    clean = str(text)
    for secret in secrets:
        if secret:
            clean = clean.replace(secret, "***")
    return clean[:200]


def ws_api_url(environment: str, *, settings: Any = None) -> str:
    """Pinned WebSocket API URL; local override only outside production."""
    env = str(environment or "").strip().lower()
    if env not in _WS_API_HOSTS:
        raise UserDataStreamConfigError("environment deve ser testnet, demo ou live")
    if settings is not None and str(getattr(settings, "ENVIRONMENT", "")).lower() in {
        "development", "dev", "test", "testing", "local"
    }:
        override = str(getattr(settings, "USER_DATA_STREAM_URL_OVERRIDE", "") or "").strip()
        if override:
            parsed = urlparse(override)
            if parsed.hostname not in _LOCAL_HOSTS or parsed.scheme not in {"ws", "wss"}:
                raise UserDataStreamConfigError("override local inválido")
            return override.rstrip("/")
    return f"wss://{_WS_API_HOSTS[env]}/ws-api/v3"


def signed_subscription_params(
    api_key: str,
    secret_key: str,
    *,
    recv_window: int = 5000,
    timestamp_ms: int | None = None,
) -> dict[str, Any]:
    """HMAC-SHA256 over the exact query string sent as params (no secret logged)."""
    if not api_key or not secret_key:
        raise UserDataStreamConfigError("credenciais ausentes")
    ts = int(timestamp_ms if timestamp_ms is not None else __import__("time").time() * 1000)
    query = f"apiKey={api_key}&recvWindow={int(recv_window)}&timestamp={ts}"
    signature = hmac.new(secret_key.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "apiKey": api_key,
        "recvWindow": int(recv_window),
        "timestamp": ts,
        "signature": signature,
    }


EventHandler = Callable[[dict[str, Any]], Awaitable[None] | None]
StateHandler = Callable[[StreamState], Awaitable[None] | None]


class UserDataStream:
    """One authenticated WS API session for one user's credential."""

    def __init__(
        self,
        settings: Any,
        environment: str,
        credentials: Any,
        *,
        on_event: EventHandler | None = None,
        on_state: StateHandler | None = None,
        max_reconnect_attempts: int = 5,
        backoff_base_seconds: float = 1.0,
        recv_timeout_seconds: float = 15.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self.environment = str(environment or "").strip().lower()
        self._api_key = str(getattr(credentials, "api_key", "") or "")
        self._secret_key = str(getattr(credentials, "secret_key", "") or "")
        if self.environment not in _WS_API_HOSTS:
            raise UserDataStreamConfigError("environment deve ser testnet, demo ou live")
        self.on_event = on_event
        self.on_state = on_state
        self.max_reconnect_attempts = max(0, int(max_reconnect_attempts))
        self._backoff_base = max(0.05, float(backoff_base_seconds))
        self._recv_timeout = max(1.0, float(recv_timeout_seconds))
        self._sleep = sleep
        self._connect = connect or websockets.connect
        self.stats = UserDataStats()
        self._ws: Any | None = None
        self._stop = asyncio.Event()
        self._seen: set[tuple[Any, ...]] = set()
        self._seen_order: list[tuple[Any, ...]] = []
        self._request_seq = 0

    def _set_state(self, state: StreamState) -> None:
        self.stats.state = state
        if self.on_state is not None:
            result = self.on_state(state)
            if asyncio.iscoroutine(result):
                asyncio.create_task(result)

    def _next_id(self) -> str:
        self._request_seq += 1
        return f"zia-user-data-{self._request_seq}-{uuid.uuid4().hex[:8]}"

    def _dedupe_key(self, payload: dict[str, Any]) -> tuple[Any, ...] | None:
        event = str(payload.get("e") or "")
        if event not in {"executionReport", "outboundAccountPosition", "balanceUpdate"}:
            return None
        return (
            event,
            payload.get("E"),
            payload.get("s"),
            payload.get("c") or payload.get("a") or payload.get("T"),
            payload.get("i"),
        )

    def _handle_payload(self, payload: dict[str, Any]) -> None:
        event_type = str(payload.get("e") or "unknown")[:32]
        self.stats.messages += 1
        self.stats.messages_by_type[event_type] = self.stats.messages_by_type.get(event_type, 0) + 1
        if event_type in _TERMINATED_EVENTS:
            self.stats.stream_terminated += 1
            logger.warning("sessão de user-data encerrada pela exchange (%s); reassinando", event_type)
            return
        key = self._dedupe_key(payload)
        if key is not None:
            if key in self._seen:
                self.stats.duplicates += 1
                return
            self._seen.add(key)
            self._seen_order.append(key)
            if len(self._seen_order) > 1024:
                self._seen.discard(self._seen_order.pop(0))
        if self.on_event is not None:
            result = self.on_event(payload)
            if asyncio.iscoroutine(result):
                asyncio.create_task(result)

    def _parse(self, raw: str | bytes) -> dict[str, Any] | None:
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError:
                self.stats.invalid_messages += 1
                return None
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            self.stats.invalid_messages += 1
            return None
        if not isinstance(payload, dict):
            self.stats.invalid_messages += 1
            return None
        return payload

    async def _subscribe(self, ws: Any) -> None:
        params = signed_subscription_params(self._api_key, self._secret_key)
        request_id = self._next_id()
        await ws.send(json.dumps({"id": request_id, "method": _SUBSCRIBE_METHOD, "params": params}))
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=self._recv_timeout)
            payload = self._parse(raw)
            if payload is None:
                continue
            if payload.get("id") != request_id:
                # Evento chegou antes da confirmação; processa e continua esperando.
                self._handle_payload(payload)
                continue
            status = payload.get("status")
            if status != 200:
                error = payload.get("error") or {}
                code = str(error.get("code") or "unknown")[:32]
                msg = _redact(str(error.get("msg") or ""), self._api_key, self._secret_key)[:120]
                self.stats.last_error = code
                raise UserDataStreamError(f"assinatura de user-data recusada ({code}: {msg})")
            result = payload.get("result") or {}
            raw_subscription_id = result.get("subscriptionId")
            if raw_subscription_id is None or raw_subscription_id == "":
                raise UserDataStreamError("resposta de assinatura sem subscriptionId")
            subscription_id = str(raw_subscription_id)
            self.stats.subscriptions += 1
            return

    async def run_once(self) -> None:
        url = ws_api_url(self.environment, settings=self.settings)
        async with self._connect(
            url, max_size=1_048_576, open_timeout=10, close_timeout=5, ping_interval=None
        ) as ws:
            self._ws = ws
            try:
                await self._subscribe(ws)
                self._set_state(StreamState.CONNECTED)
                async for raw in ws:
                    if self._stop.is_set():
                        break
                    payload = self._parse(raw)
                    if payload is None:
                        continue
                    self._handle_payload(payload)
                    if str(payload.get("e") or "") in _TERMINATED_EVENTS:
                        break
            finally:
                self._ws = None

    async def run_forever(self) -> StreamState:
        self._stop.clear()
        attempt = 0
        while not self._stop.is_set():
            self._set_state(StreamState.CONNECTING if self.stats.subscriptions == 0 else StreamState.RECONNECTING)
            if self.stats.subscriptions:
                self.stats.reconnects += 1
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - transporte é fail-closed
                self.stats.last_error = type(exc).__name__
                logger.warning(
                    "user-data stream desconectado: %s",
                    _redact(str(exc), self._api_key, self._secret_key),
                )
            if self._stop.is_set():
                break
            attempt += 1
            if attempt > self.max_reconnect_attempts:
                self._set_state(StreamState.FAILED)
                return StreamState.FAILED
            await self._sleep(min(30.0, self._backoff_base * (2 ** attempt)))
        self._set_state(StreamState.STOPPED)
        return StreamState.STOPPED

    async def stop(self) -> None:
        self._stop.set()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"UserDataStream(env={self.environment!r}, key=<redacted>, "
            f"state={self.stats.state.value!r})"
        )


class UserDataStreamService:
    """Opens one user-data session per (user, credential), never cross-owner."""

    def __init__(
        self,
        settings: Any,
        credentials: ExchangeCredentialService,
        *,
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self._credentials = credentials
        self._connect = connect
        self._streams: dict[tuple[str, str], UserDataStream] = {}

    def build(self, actor: AuthenticatedUser, credential_id: str, **kwargs: Any) -> UserDataStream:
        view = self._credentials.get(actor, credential_id)
        environment = str(view.environment)
        resolved = self._credentials.resolve_for_execution(
            actor.user_id, credential_id, environment=environment
        )
        return UserDataStream(
            self.settings,
            environment,
            resolved.credentials,
            max_reconnect_attempts=int(
                getattr(self.settings, "USER_DATA_MAX_RECONNECT_ATTEMPTS", 5)
            ),
            connect=self._connect,
            **kwargs,
        )

    async def open(self, actor: AuthenticatedUser, credential_id: str, **kwargs: Any) -> UserDataStream:
        key = (str(actor.user_id), str(credential_id))
        existing = self._streams.get(key)
        if existing is not None and existing.stats.state not in {StreamState.STOPPED, StreamState.FAILED}:
            raise UserDataStreamError("já existe stream ativo para esta credencial")
        stream = self.build(actor, credential_id, **kwargs)
        self._streams[key] = stream
        return stream

    async def close(self, actor: AuthenticatedUser, credential_id: str) -> bool:
        stream = self._streams.pop((str(actor.user_id), str(credential_id)), None)
        if stream is None:
            return False
        await stream.stop()
        return True

    def status(self, actor: AuthenticatedUser) -> list[dict[str, Any]]:
        return [
            {"credential_id": credential, **stream.stats.as_dict()}
            for (user_id, credential), stream in self._streams.items()
            if user_id == str(actor.user_id)
        ]

    def __repr__(self) -> str:  # pragma: no cover
        return f"UserDataStreamService(streams={len(self._streams)})"
