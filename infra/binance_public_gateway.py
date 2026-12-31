"""B19.5 — Public real-market Binance gateway (REST + WebSocket helpers).

Strictly public, unauthenticated access to the official Binance public
market-data endpoint ``https://data-api.binance.vision`` and public streams at
``wss://data-stream.binance.vision``. The gateway:

- never holds credentials and never sends orders;
- rejects trading hosts (``api.binance.com``) and Testnet hosts, which belong to
  separate environments (``BinanceSpotTestnetReadOnlyAdapter`` /
  ``BinanceSpotTestnetExecutionAdapter``);
- tags every payload with ``environment="real_market"`` and a SHA-256 digest so
  real market data can never be mistaken for Testnet execution prices/balances;
- synchronises the local clock with ``GET /api/v3/time``;
- enforces a configurable per-minute request-weight budget (``X-MBX-USED-WEIGHT-1M``),
  honours ``Retry-After`` on 429 and applies a bounded cooldown on 418 bans;
- retries 5xx/timeouts with bounded exponential backoff and jitter;
- drops the open (unfinished) candle, de-duplicates candles by open time and
  trade prints by aggregate trade id, and enforces a maximum data age.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import re
import statistics
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

from execution.symbol_rules import SymbolFilters, select_symbol_filters

REAL_MARKET_ENVIRONMENT = "real_market"
SOURCE_BINANCE_PUBLIC_SPOT = "binance_public_spot"

DEFAULT_PUBLIC_BASE_URL = "https://data-api.binance.vision"
DEFAULT_PUBLIC_STREAM_BASE = "wss://data-stream.binance.vision"
_ALLOWED_PUBLIC_HOSTS = frozenset({"data-api.binance.vision"})
_ALLOWED_STREAM_HOSTS = frozenset({"data-stream.binance.vision"})
_FORBIDDEN_HOSTS = frozenset(
    {"api.binance.com", "testnet.binance.vision", "stream.binance.com", "stream.testnet.binance.vision"}
)
_RETRYABLE_STATUS = frozenset({500, 502, 503, 504})
_VALID_INTERVALS = frozenset({"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M"})
_STREAM_RE = re.compile(r"^[a-z0-9]{5,24}@(kline_[1-9][0-9]?[mhdwM]|aggTrade|trade|depth(5|10|20)?@(100|500|1000)ms|bookTicker|miniTicker|ticker)$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{5,24}$")

_INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000,
    "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000, "3d": 259_200_000,
    "1w": 604_800_000,
}


class PublicGatewayError(RuntimeError):
    """Public-safe gateway failure; never contains URLs, headers or upstream text."""

    def __init__(self, code: str, *, banned_until_ms: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.banned_until_ms = banned_until_ms


class GatewayHostRejected(PublicGatewayError):
    def __init__(self) -> None:
        super().__init__("public_gateway_host_rejected")


class MarketDataStale(PublicGatewayError):
    def __init__(self) -> None:
        super().__init__("market_data_stale")


class RateLimited(PublicGatewayError):
    pass


def _validate_public_base_url(base_url: str) -> str:
    parsed = urlparse(str(base_url or "").strip())
    host = (parsed.hostname or "").lower()
    if host in _FORBIDDEN_HOSTS or parsed.scheme != "https" or host not in _ALLOWED_PUBLIC_HOSTS \
            or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise GatewayHostRejected()
    return f"https://{host}"


def validate_symbol(symbol: str) -> str:
    value = str(symbol or "").strip().upper().replace("/", "").replace("-", "")
    if not _SYMBOL_RE.match(value):
        raise PublicGatewayError("invalid_symbol")
    return value


def validate_interval(interval: str) -> str:
    if interval not in _VALID_INTERVALS:
        raise PublicGatewayError("invalid_interval")
    return interval


def public_combined_stream_url(streams: list[str], base: str = DEFAULT_PUBLIC_STREAM_BASE) -> str:
    """Build ``wss://data-stream.binance.vision/stream?streams=a@kline_1m/...``."""
    parsed = urlparse(base)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "wss" or host in _FORBIDDEN_HOSTS or host not in _ALLOWED_STREAM_HOSTS:
        raise GatewayHostRejected()
    cleaned: list[str] = []
    for stream in streams:
        name = str(stream or "").strip()
        if not _STREAM_RE.match(name):
            raise PublicGatewayError("invalid_stream_name")
        if name not in cleaned:
            cleaned.append(name)
    if not cleaned or len(cleaned) > 1024:
        raise PublicGatewayError("invalid_stream_list")
    return f"wss://{host}/stream?streams={'/'.join(cleaned)}"


def reconnect_delay(attempt: int, *, base_seconds: float = 0.5, cap_seconds: float = 30.0,
                    jitter_ratio: float = 0.25, rng: random.Random | None = None) -> float:
    """Bounded exponential backoff with jitter for WebSocket reconnection."""
    n = max(0, int(attempt))
    delay = min(cap_seconds, base_seconds * (2 ** min(n, 16)))
    rng = rng or random.Random()
    return round(delay * (1 + rng.random() * max(0.0, jitter_ratio)), 6)


@dataclass(frozen=True)
class Provenance:
    source: str
    environment: str
    endpoint: str
    fetched_at_ms: int
    server_time_ms: int
    clock_offset_ms: int
    payload_sha256: str
    http_status: int = 200
    weight_used_1m: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "environment": self.environment,
            "endpoint": self.endpoint,
            "fetched_at_ms": self.fetched_at_ms,
            "server_time_ms": self.server_time_ms,
            "clock_offset_ms": self.clock_offset_ms,
            "payload_sha256": self.payload_sha256,
            "http_status": self.http_status,
            "weight_used_1m": self.weight_used_1m,
        }


@dataclass
class Candle:
    symbol: str
    interval: str
    open_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    quote_volume: float
    trades: int
    close_time_ms: int


@dataclass
class OrderBookSnapshot:
    symbol: str
    last_update_id: int
    bids: list[tuple[float, float]]
    asks: list[tuple[float, float]]

    @property
    def best_bid(self) -> float | None:
        return self.bids[0][0] if self.bids else None

    @property
    def best_ask(self) -> float | None:
        return self.asks[0][0] if self.asks else None

    @property
    def mid(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid


@dataclass
class _GatewayState:
    offset_ms: int = 0
    last_sync_monotonic: float = 0.0
    weight_used_1m: int = 0
    weight_window_started: float = 0.0
    banned_until_monotonic: float = 0.0
    last_success_monotonic: float = 0.0
    last_error: str = ""
    requests: int = 0
    failures: int = 0


@dataclass
class _Cache:
    exchange_info: dict[str, Any] | None = None
    exchange_info_at: float = 0.0
    filters: dict[str, SymbolFilters] = field(default_factory=dict)
    seen_trade_ids: dict[str, list[int]] = field(default_factory=dict)


class BinancePublicMarketGateway:
    """Public real-market data gateway (no credentials, no order endpoints)."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_PUBLIC_BASE_URL,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        backoff_max_seconds: float = 4.0,
        max_weight_per_minute: int = 1200,
        ban_cooldown_seconds: float = 120.0,
        exchange_info_ttl_seconds: float = 300.0,
        clock_sync_interval_seconds: float = 300.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = _validate_public_base_url(base_url)
        self._timeout = float(timeout_seconds)
        self._max_retries = max(0, min(int(max_retries), 5))
        self._backoff_base = max(0.01, float(backoff_base_seconds))
        self._backoff_max = max(self._backoff_base, float(backoff_max_seconds))
        self._max_weight = max(1, int(max_weight_per_minute))
        self._ban_cooldown = max(1.0, float(ban_cooldown_seconds))
        self._exchange_info_ttl = max(1.0, float(exchange_info_ttl_seconds))
        self._clock_sync_interval = max(1.0, float(clock_sync_interval_seconds))
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(connect=min(5.0, self._timeout), read=self._timeout, write=5.0, pool=5.0),
        )
        self._state = _GatewayState()
        self._cache = _Cache()
        self._closed = False

    # ------------------------------------------------------------------ time
    def server_time_ms(self) -> int:
        return int(time.time() * 1000) + self._state.offset_ms

    async def sync_time(self, *, force: bool = False) -> int:
        if not force and self._state.last_sync_monotonic and \
                time.monotonic() - self._state.last_sync_monotonic < self._clock_sync_interval:
            return self._state.offset_ms
        local_before = int(time.time() * 1000)
        payload, _ = await self._get("/api/v3/time")
        local_after = int(time.time() * 1000)
        server = payload.get("serverTime")
        if not isinstance(server, int):
            raise PublicGatewayError("invalid_payload")
        mid = (local_before + local_after) // 2
        self._state.offset_ms = int(server) - mid
        self._state.last_sync_monotonic = time.monotonic()
        return self._state.offset_ms

    # -------------------------------------------------------------- transport
    async def _throttle(self) -> None:
        now = time.monotonic()
        if self._state.banned_until_monotonic > now:
            remaining_ms = int((self._state.banned_until_monotonic - now) * 1000)
            raise RateLimited("public_gateway_banned", banned_until_ms=self.server_time_ms() + remaining_ms)
        if now - self._state.weight_window_started >= 60.0:
            self._state.weight_window_started = now
            self._state.weight_used_1m = 0
        if self._state.weight_used_1m >= self._max_weight:
            raise RateLimited("public_gateway_weight_budget_exhausted")

    def _register_weight(self, header_value: str | None) -> None:
        try:
            used = int(str(header_value)) if header_value is not None else 0
        except ValueError:
            used = 0
        self._state.weight_used_1m = max(self._state.weight_used_1m, used)

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> tuple[Any, Provenance]:
        if self._closed:
            raise PublicGatewayError("public_gateway_closed")
        attempt = 0
        while True:
            await self._throttle()
            self._state.requests += 1
            try:
                response = await self._client.get(f"{self._base_url}{path}", params=params)
            except (httpx.TimeoutException, httpx.NetworkError):
                exc_code = "public_gateway_timeout"
                response = None
            except Exception:
                exc_code = "public_gateway_transport_error"
                response = None

            if response is not None:
                self._register_weight(response.headers.get("X-MBX-USED-WEIGHT-1M"))
                status = response.status_code
                if status == 200:
                    try:
                        body = response.content
                        payload = json.loads(body)
                    except ValueError:
                        raise PublicGatewayError("invalid_payload") from None
                    self._state.last_success_monotonic = time.monotonic()
                    provenance = Provenance(
                        source=SOURCE_BINANCE_PUBLIC_SPOT,
                        environment=REAL_MARKET_ENVIRONMENT,
                        endpoint=path,
                        fetched_at_ms=int(time.time() * 1000),
                        server_time_ms=self.server_time_ms(),
                        clock_offset_ms=self._state.offset_ms,
                        payload_sha256=hashlib.sha256(body).hexdigest(),
                        http_status=200,
                        weight_used_1m=self._state.weight_used_1m,
                    )
                    return payload, provenance
                if status == 418:
                    self._state.banned_until_monotonic = time.monotonic() + self._ban_cooldown
                    self._fail("public_gateway_banned")
                    raise RateLimited("public_gateway_banned", banned_until_ms=self.server_time_ms() + int(self._ban_cooldown * 1000))
                if status == 429:
                    delay = self._retry_after(response) if attempt < self._max_retries else None
                    if delay is None:
                        self._fail("public_gateway_rate_limited")
                        raise RateLimited("public_gateway_rate_limited")
                    attempt += 1
                    await asyncio.sleep(delay)
                    continue
                if status == 400:
                    self._fail("public_gateway_bad_request")
                    raise PublicGatewayError("public_gateway_bad_request")
                if status in _RETRYABLE_STATUS and attempt < self._max_retries:
                    attempt += 1
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                self._fail(f"public_gateway_http_{status}")
                raise PublicGatewayError(f"public_gateway_http_{status}")
            else:
                if attempt < self._max_retries:
                    attempt += 1
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                self._fail(exc_code)
                raise PublicGatewayError(exc_code)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        raw = response.headers.get("Retry-After")
        if not raw:
            return None
        try:
            return min(30.0, max(0.05, float(raw)))
        except ValueError:
            return None

    def _backoff(self, attempt: int) -> float:
        delay = min(self._backoff_max, self._backoff_base * (2 ** max(0, attempt - 1)))
        return delay * (1 + random.random() * 0.25)

    def _fail(self, code: str) -> None:
        self._state.failures += 1
        self._state.last_error = code

    # ---------------------------------------------------------------- market
    async def exchange_info(self, *, refresh: bool = False) -> tuple[dict[str, Any], Provenance]:
        now = time.monotonic()
        if not refresh and self._cache.exchange_info is not None and now - self._cache.exchange_info_at < self._exchange_info_ttl:
            payload = self._cache.exchange_info
            return payload, self._synthetic_provenance(payload, "/api/v3/exchangeInfo")
        payload, prov = await self._get("/api/v3/exchangeInfo")
        if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
            raise PublicGatewayError("invalid_payload")
        self._cache.exchange_info = payload
        self._cache.exchange_info_at = now
        self._cache.filters = {}
        return payload, prov

    async def symbol_filters(self, symbol: str) -> tuple[SymbolFilters, Provenance]:
        normalized = validate_symbol(symbol)
        if normalized in self._cache.filters:
            info = self._cache.filters[normalized]
            return info, self._synthetic_provenance(self._cache.exchange_info or {}, "/api/v3/exchangeInfo")
        payload, prov = await self.exchange_info()
        try:
            info = select_symbol_filters(payload, normalized)
        except ValueError:
            raise PublicGatewayError("symbol_not_found") from None
        self._cache.filters[normalized] = info
        return info, prov

    async def candles(self, symbol: str, *, interval: str = "1m", limit: int = 100,
                      max_age_seconds: float | None = 300.0) -> tuple[list[Candle], Provenance]:
        normalized = validate_symbol(symbol)
        iv = validate_interval(interval)
        count = max(1, min(int(limit), 1000))
        payload, prov = await self._get("/api/v3/klines", {"symbol": normalized, "interval": iv, "limit": count})
        if not isinstance(payload, list):
            raise PublicGatewayError("invalid_payload")
        await self.sync_time()
        now_ms = self.server_time_ms()
        candles: dict[int, Candle] = {}
        for row in payload:
            try:
                candle = Candle(
                    symbol=normalized, interval=iv, open_time_ms=int(row[0]),
                    open=float(row[1]), high=float(row[2]), low=float(row[3]), close=float(row[4]),
                    volume=float(row[5]), close_time_ms=int(row[6]), quote_volume=float(row[7]),
                    trades=int(row[8]),
                )
            except (IndexError, TypeError, ValueError):
                raise PublicGatewayError("invalid_payload") from None
            if candle.close_time_ms >= now_ms or candle.open_time_ms >= now_ms:
                continue  # open/unfinished candle never leaves the gateway
            if not all(math.isfinite(v) for v in (candle.open, candle.high, candle.low, candle.close, candle.volume)):
                raise PublicGatewayError("invalid_payload")
            if candle.high < max(candle.open, candle.close) or candle.low > min(candle.open, candle.close):
                raise PublicGatewayError("invalid_candle")
            candles[candle.open_time_ms] = candle  # de-duplicate by open time (last wins)
        ordered = [candles[key] for key in sorted(candles)]
        if max_age_seconds is not None and ordered:
            age_ms = now_ms - ordered[-1].close_time_ms
            if age_ms > float(max_age_seconds) * 1000:
                raise MarketDataStale()
        return ordered, prov

    async def ticker_price(self, symbol: str) -> tuple[dict[str, Any], Provenance]:
        normalized = validate_symbol(symbol)
        payload, prov = await self._get("/api/v3/ticker/price", {"symbol": normalized})
        self._require_symbol(payload, normalized)
        price = self._finite(payload.get("price"))
        return {"symbol": normalized, "price": price, "ts_ms": self.server_time_ms()}, prov

    async def ticker_24h(self, symbol: str) -> tuple[dict[str, Any], Provenance]:
        """Price, volume and volatility context from ``ticker/24hr``."""
        normalized = validate_symbol(symbol)
        payload, prov = await self._get("/api/v3/ticker/24hr", {"symbol": normalized})
        self._require_symbol(payload, normalized)
        last = self._finite(payload.get("lastPrice"))
        high, low = self._finite(payload.get("highPrice")), self._finite(payload.get("lowPrice"))
        return {
            "symbol": normalized,
            "last_price": last,
            "volume": self._finite(payload.get("volume")),
            "quote_volume": self._finite(payload.get("quoteVolume")),
            "high_24h": high,
            "low_24h": low,
            "range_pct_24h": (high - low) / last * 100.0 if last > 0 else None,
            "trade_count_24h": int(payload.get("count", 0) or 0),
            "close_time_ms": int(payload.get("closeTime", 0) or 0),
        }, prov

    async def order_book(self, symbol: str, *, limit: int = 20) -> tuple[OrderBookSnapshot, Provenance]:
        normalized = validate_symbol(symbol)
        size = limit if limit in (5, 10, 20, 50, 100, 500, 1000) else 20
        payload, prov = await self._get("/api/v3/depth", {"symbol": normalized, "limit": size})
        if not isinstance(payload, dict):
            raise PublicGatewayError("invalid_payload")
        bids = [(self._finite(p), self._finite(q)) for p, q in (payload.get("bids") or [])]
        asks = [(self._finite(p), self._finite(q)) for p, q in (payload.get("asks") or [])]
        snapshot = OrderBookSnapshot(symbol=normalized, last_update_id=int(payload.get("lastUpdateId", 0) or 0),
                                     bids=bids, asks=asks)
        if snapshot.best_bid is not None and snapshot.best_ask is not None and snapshot.best_ask < snapshot.best_bid:
            raise PublicGatewayError("invalid_order_book")
        return snapshot, prov

    async def recent_trades(self, symbol: str, *, limit: int = 100) -> tuple[list[dict[str, Any]], Provenance]:
        """Aggregate trades de-duplicated by ``a`` (aggTradeId)."""
        normalized = validate_symbol(symbol)
        payload, prov = await self._get("/api/v3/aggTrades", {"symbol": normalized, "limit": max(1, min(int(limit), 1000))})
        if not isinstance(payload, list):
            raise PublicGatewayError("invalid_payload")
        seen = self._cache.seen_trade_ids.setdefault(normalized, [])
        seen_set = set(seen)
        fresh: list[dict[str, Any]] = []
        for item in payload:
            try:
                trade_id = int(item["a"])
                trade = {
                    "symbol": normalized,
                    "agg_trade_id": trade_id,
                    "price": self._finite(item["p"]),
                    "qty": self._finite(item["q"]),
                    "ts_ms": int(item["T"]),
                    "is_buyer_maker": bool(item.get("m", False)),
                }
            except (KeyError, TypeError, ValueError):
                raise PublicGatewayError("invalid_payload") from None
            if trade_id in seen_set:
                continue
            seen_set.add(trade_id)
            fresh.append(trade)
        seen.extend(t["agg_trade_id"] for t in fresh)
        del seen[:-5000]
        return fresh, prov

    async def realized_volatility(self, symbol: str, *, interval: str = "1h", window: int = 24,
                                  bars_per_year: float | None = None) -> tuple[float, Provenance]:
        """Annualised realized volatility (stdev of log returns) from closed candles."""
        candles, prov = await self.candles(symbol, interval=interval, limit=max(3, window + 1), max_age_seconds=None)
        closes = [c.close for c in candles if c.close > 0]
        if len(closes) < 3:
            raise PublicGatewayError("insufficient_candles")
        returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
        per_year = bars_per_year or (365.0 * 86_400_000.0 / _INTERVAL_MS.get(interval, 3_600_000))
        return statistics.stdev(returns) * math.sqrt(per_year), prov

    # ----------------------------------------------------------------- misc
    def health(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "source": SOURCE_BINANCE_PUBLIC_SPOT,
            "environment": REAL_MARKET_ENVIRONMENT,
            "requests": self._state.requests,
            "failures": self._state.failures,
            "last_error": self._state.last_error or None,
            "clock_offset_ms": self._state.offset_ms,
            "weight_used_1m": self._state.weight_used_1m,
            "weight_budget_1m": self._max_weight,
            "banned": self._state.banned_until_monotonic > now,
            "last_success_age_seconds": (now - self._state.last_success_monotonic)
            if self._state.last_success_monotonic else None,
        }

    @staticmethod
    def _finite(raw: Any) -> float:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise PublicGatewayError("invalid_payload") from None
        if not math.isfinite(value):
            raise PublicGatewayError("invalid_payload")
        return value

    def _require_symbol(self, payload: Any, symbol: str) -> None:
        if not isinstance(payload, dict) or str(payload.get("symbol", "")).upper() != symbol:
            raise PublicGatewayError("invalid_payload")

    def _synthetic_provenance(self, payload: Any, endpoint: str) -> Provenance:
        body = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return Provenance(
            source=SOURCE_BINANCE_PUBLIC_SPOT, environment=REAL_MARKET_ENVIRONMENT, endpoint=endpoint,
            fetched_at_ms=int(time.time() * 1000), server_time_ms=self.server_time_ms(),
            clock_offset_ms=self._state.offset_ms, payload_sha256=hashlib.sha256(body).hexdigest(),
            weight_used_1m=self._state.weight_used_1m,
        )

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._owns_client:
            await self._client.aclose()


class PublicStreamNormalizer:
    """Normalise and de-duplicate public combined-stream messages.

    Duplicate detection uses the Binance update ids (``u`` for klines/partial
    books, ``a`` for aggTrade, ``T``+``p``+``q`` for raw trades). Messages older
    than ``max_age_seconds`` relative to ``now_ms`` are reported as stale and
    dropped. Reconnection uses :func:`reconnect_delay` (bounded exponential
    backoff with jitter).
    """

    def __init__(self, *, max_age_seconds: float = 5.0, capacity: int = 20_000) -> None:
        self._max_age_ms = float(max_age_seconds) * 1000
        self._capacity = int(capacity)
        self._seen: dict[str, int] = {}
        self.reconnects = 0
        self.duplicates = 0
        self.stale = 0
        self.last_event_ms: int | None = None

    def reset(self) -> None:
        """Called on (re)connection: Binance streams are not gap-free across sessions."""
        self.reconnects += 1
        self._seen.clear()

    def normalize(self, message: dict[str, Any], *, now_ms: int | None = None) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return None
        data = message.get("data") if "stream" in message and isinstance(message.get("data"), dict) else message
        stream = str(message.get("stream") or data.get("e") or "")
        if not stream:
            return None
        now = int(now_ms if now_ms is not None else time.time() * 1000)
        event_type = str(data.get("e") or "")
        if event_type == "kline":
            k = data.get("k") or {}
            key = f"{stream}:{k.get('t')}:{k.get('u')}:{k.get('x')}"
            ts = int(k.get("t", 0) or 0)
            normalized = {
                "stream": stream, "type": "kline", "symbol": data.get("s"),
                "interval": k.get("i"), "open_time_ms": ts, "closed": bool(k.get("x")),
                "open": float(k.get("o", 0)), "high": float(k.get("h", 0)),
                "low": float(k.get("l", 0)), "close": float(k.get("c", 0)),
                "volume": float(k.get("v", 0)),
            }
        elif event_type == "aggTrade":
            key = f"{stream}:{data.get('a')}"
            ts = int(data.get("T", 0) or 0)
            normalized = {"stream": stream, "type": "agg_trade", "symbol": data.get("s"),
                          "agg_trade_id": int(data.get("a", 0)), "price": float(data.get("p", 0)),
                          "qty": float(data.get("q", 0)), "ts_ms": ts, "is_buyer_maker": bool(data.get("m"))}
        elif event_type == "depthUpdate":
            key = f"{stream}:{data.get('u')}"
            ts = int(data.get("E", 0) or 0)
            normalized = {"stream": stream, "type": "depth_update", "symbol": data.get("s"),
                          "first_update_id": int(data.get("U", 0)), "last_update_id": int(data.get("u", 0)),
                          "ts_ms": ts}
        elif event_type in ("24hrTicker", "bookTicker"):
            ts = int(data.get("E", 0) or 0)
            key = f"{stream}:{ts}:{data.get('u') or data.get('c') or data.get('b')}"
            normalized = {"stream": stream, "type": event_type, "symbol": data.get("s"),
                          "last_price": float(data.get("c") or data.get("b") or 0),
                          "ts_ms": ts}
        else:
            return None
        if self._max_age_ms > 0 and ts and now - ts > self._max_age_ms:
            self.stale += 1
            return None
        if key in self._seen:
            self.duplicates += 1
            return None
        self._seen[key] = ts or now
        if len(self._seen) > self._capacity:
            oldest = sorted(self._seen.items(), key=lambda item: item[1])[: self._capacity // 5]
            for k, _ in oldest:
                self._seen.pop(k, None)
        self.last_event_ms = ts or now
        normalized["environment"] = REAL_MARKET_ENVIRONMENT
        normalized["source"] = SOURCE_BINANCE_PUBLIC_SPOT
        return normalized

    def health(self) -> dict[str, Any]:
        return {"environment": REAL_MARKET_ENVIRONMENT, "reconnects": self.reconnects,
                "duplicates_dropped": self.duplicates, "stale_dropped": self.stale,
                "last_event_ms": self.last_event_ms}


__all__ = [
    "BinancePublicMarketGateway",
    "Candle",
    "GatewayHostRejected",
    "MarketDataStale",
    "OrderBookSnapshot",
    "Provenance",
    "PublicGatewayError",
    "PublicStreamNormalizer",
    "REAL_MARKET_ENVIRONMENT",
    "RateLimited",
    "public_combined_stream_url",
    "reconnect_delay",
    "validate_interval",
    "validate_symbol",
]
