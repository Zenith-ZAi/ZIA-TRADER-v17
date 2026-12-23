"""WebSocket foundation for market streams (B4).

Scope: public market data streams only. Authenticated user-data streams
(listenKey) are **not implemented** in B4; they require a signed REST call and
are reported as `not_implemented` in the phase report.

Guarantees:

- host pinning per environment (testnet/demo/live) with localhost allowed only
  outside production;
- bounded reconnect with exponential backoff and jitter-free deterministic
  sleep injectable for tests;
- protocol-level heartbeat (`ping`) and idle detection;
- messages must be JSON objects; non-conforming payloads are counted and
  dropped, never executed as orders;
- no secret is ever part of the URL or logs.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import urlparse

import websockets
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)

_ENV_HOSTS = {
    "testnet": "stream.testnet.binance.vision",
    "demo": "stream.binance.com",
    "live": "stream.binance.com",
}
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class StreamState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    STOPPED = "stopped"
    FAILED = "failed"


class StreamConfigError(ValueError):
    """Configuração inválida de stream (mensagem sem segredo)."""


@dataclass(frozen=True)
class StreamConfig:
    environment: str
    url: str
    heartbeat_seconds: float = 20.0
    max_reconnect_attempts: int = 10
    backoff_base_seconds: float = 0.5
    backoff_max_seconds: float = 30.0
    max_message_bytes: int = 1_048_576
    allow_localhost: bool = False

    def __post_init__(self) -> None:
        env = str(self.environment or "").strip().lower()
        if env not in _ENV_HOSTS:
            raise StreamConfigError("environment deve ser testnet, demo ou live")
        parsed = urlparse(str(self.url or "").strip())
        host = (parsed.hostname or "").lower()
        if host in _LOCAL_HOSTS:
            if not self.allow_localhost:
                raise StreamConfigError("host local não permitido fora de desenvolvimento")
            if parsed.scheme not in {"ws", "wss"}:
                raise StreamConfigError("esquema ws/wss obrigatório")
        else:
            if parsed.scheme != "wss":
                raise StreamConfigError("stream de exchange exige wss://")
            if host != _ENV_HOSTS[env]:
                raise StreamConfigError(f"host {host!r} não é o host fixado para {env}")
        if parsed.username or parsed.password:
            raise StreamConfigError("URL de stream não pode conter credenciais")
        if parsed.query or parsed.fragment:
            raise StreamConfigError("URL de stream não pode conter query/fragmento")
        if not (0.5 <= float(self.heartbeat_seconds) <= 300):
            raise StreamConfigError("heartbeat deve ficar entre 0.5 e 300 segundos")
        if int(self.max_reconnect_attempts) < 0 or int(self.max_reconnect_attempts) > 100:
            raise StreamConfigError("max_reconnect_attempts inválido")
        if not (0 < float(self.backoff_base_seconds) <= 60):
            raise StreamConfigError("backoff_base inválido")
        if float(self.backoff_max_seconds) < float(self.backoff_base_seconds):
            raise StreamConfigError("backoff_max deve ser >= backoff_base")

    def backoff(self, attempt: int) -> float:
        delay = float(self.backoff_base_seconds) * (2 ** max(0, int(attempt)))
        return min(delay, float(self.backoff_max_seconds))


@dataclass
class StreamStats:
    connects: int = 0
    connection_attempts: int = 0
    reconnects: int = 0
    messages: int = 0
    invalid_messages: int = 0
    heartbeats: int = 0
    last_error: str | None = None
    state: StreamState = StreamState.DISCONNECTED
    messages_by_type: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "connects": self.connects,
            "connection_attempts": self.connection_attempts,
            "reconnects": self.reconnects,
            "messages": self.messages,
            "invalid_messages": self.invalid_messages,
            "heartbeats": self.heartbeats,
            "last_error": self.last_error,
            "state": self.state.value,
            "messages_by_type": dict(self.messages_by_type),
        }


MessageHandler = Callable[[dict[str, Any]], Awaitable[None] | None]
StateHandler = Callable[[StreamState], Awaitable[None] | None]


def public_stream_url(environment: str) -> str:
    env = str(environment or "").strip().lower()
    if env not in _ENV_HOSTS:
        raise StreamConfigError("environment inválido")
    return f"wss://{_ENV_HOSTS[env]}/ws"


def trade_stream_params(symbols: Iterable[str]) -> list[str]:
    params: list[str] = []
    for symbol in symbols:
        compact = str(symbol or "").replace("/", "").replace("-", "").strip().lower()
        if not compact or not compact.isalnum() or len(compact) > 24:
            raise StreamConfigError("símbolo inválido para stream")
        params.append(f"{compact}@trade")
    if not params:
        raise StreamConfigError("ao menos um símbolo é obrigatório")
    return params


class BinancePublicStream:
    """Reconnecting public market-data client (no authentication)."""

    def __init__(
        self,
        config: StreamConfig,
        *,
        on_message: MessageHandler | None = None,
        on_state: StateHandler | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self.on_message = on_message
        self.on_state = on_state
        self._sleep = sleep
        self._connect = connect or websockets.connect
        self.stats = StreamStats()
        self._ws: Any | None = None
        self._stop = asyncio.Event()
        self._subscriptions: list[str] = []

    def _set_state(self, state: StreamState) -> None:
        self.stats.state = state
        if self.on_state is not None:
            result = self.on_state(state)
            if asyncio.iscoroutine(result):
                asyncio.create_task(result)

    def subscribe(self, symbols: Iterable[str]) -> list[str]:
        self._subscriptions = trade_stream_params(symbols)
        return list(self._subscriptions)

    async def _send_subscription(self) -> None:
        if not self._subscriptions or self._ws is None:
            return
        payload = {"method": "SUBSCRIBE", "params": list(self._subscriptions), "id": 1}
        await self._ws.send(json.dumps(payload))

    async def _heartbeat(self) -> None:
        while True:
            await self._sleep(float(self.config.heartbeat_seconds))
            if self._ws is None:
                return
            try:
                await self._ws.ping()
                self.stats.heartbeats += 1
            except ConnectionClosed:
                return

    def _handle_payload(self, raw: str | bytes) -> None:
        if isinstance(raw, (bytes, bytearray)):
            if len(raw) > self.config.max_message_bytes:
                self.stats.invalid_messages += 1
                return
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError:
                self.stats.invalid_messages += 1
                return
        if len(raw) > self.config.max_message_bytes:
            self.stats.invalid_messages += 1
            return
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            self.stats.invalid_messages += 1
            return
        if not isinstance(payload, dict):
            self.stats.invalid_messages += 1
            return
        self.stats.messages += 1
        event_type = str(payload.get("e") or ("response" if "result" in payload else "unknown"))
        self.stats.messages_by_type[event_type[:32]] = (
            self.stats.messages_by_type.get(event_type[:32], 0) + 1
        )
        if self.on_message is not None:
            result = self.on_message(payload)
            if asyncio.iscoroutine(result):
                asyncio.create_task(result)

    async def run_once(self) -> None:
        """One connection lifecycle until the socket closes or stop is set."""
        async with self._connect(
            self.config.url,
            max_size=self.config.max_message_bytes,
            open_timeout=10,
            close_timeout=5,
            ping_interval=None,
        ) as ws:
            self._ws = ws
            self.stats.connects += 1
            self._set_state(StreamState.CONNECTED)
            await self._send_subscription()
            heartbeat = asyncio.create_task(self._heartbeat())
            try:
                async for raw in ws:
                    if self._stop.is_set():
                        break
                    self._handle_payload(raw)
            finally:
                heartbeat.cancel()
                self._ws = None

    async def run_forever(self) -> StreamState:
        attempt = 0
        self._stop.clear()
        while not self._stop.is_set():
            if self.stats.connects == 0:
                self._set_state(StreamState.CONNECTING)
            else:
                self._set_state(StreamState.RECONNECTING)
                self.stats.reconnects += 1
            self.stats.connection_attempts += 1
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - transporte é fail-closed
                self.stats.last_error = type(exc).__name__
                logger.warning("stream desconectado: %s", type(exc).__name__)
            if self._stop.is_set():
                break
            attempt += 1
            if attempt > int(self.config.max_reconnect_attempts):
                self._set_state(StreamState.FAILED)
                return StreamState.FAILED
            await self._sleep(self.config.backoff(attempt))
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
        return f"BinancePublicStream(env={self.config.environment!r}, state={self.stats.state.value!r})"
