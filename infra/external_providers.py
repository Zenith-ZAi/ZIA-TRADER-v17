"""B19.5 — Free external data-provider adapters with failure isolation.

Uniform, read-only interface for the free-tier providers evaluated in B19.5:

====================  ==========================================  ==================
Provider              Upstream (HTTPS only, allowlisted)          Credential
====================  ==========================================  ==================
coingecko             api.coingecko.com /api/v3/*                 optional (Demo)
gdelt                 api.gdeltproject.org /api/v2/doc/doc       none
fred                  api.stlouisfed.org /fred/*                  FRED_API_KEY
brapi                 brapi.dev /api/quote/{ticker}               BRAPI_TOKEN (opt.)
alpha_vantage         www.alphavantage.co /query                  ALPHA_VANTAGE_API_KEY
newsapi               newsapi.org /v2/everything                  NEWSAPI_API_KEY
binance_historical    data.binance.vision /data/spot/.../*.zip    none
====================  ==========================================  ==================

Contract:

- Every call returns a :class:`ProviderResult`; adapters never raise to callers.
- Missing optional credentials yield ``status="missing_credentials"`` — never a
  crash and never fabricated data (``data`` is empty).
- Each provider has its own token-bucket rate limiter, TTL cache, timeout and
  circuit breaker (via :class:`infra.async_http.AsyncProviderHTTP`).
- Endpoints are validated against an allowlist before credentials are attached;
  API keys are sent only in headers where the upstream supports it and are
  never logged (transport logging is suppressed in ``infra.async_http``).
- Responses are normalised to plain JSON-safe dicts with ``provenance``
  (provider, endpoint, fetched_at_ms, environment="external_data").
"""
from __future__ import annotations

import csv
import hashlib
import io
import time
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping
from urllib.parse import urlparse

import httpx

from infra.async_http import AsyncProviderHTTP
from infra.provider_security import ProviderEndpointRejected

EXTERNAL_ENVIRONMENT = "external_data"


class ProviderStatus(str, Enum):
    OK = "ok"
    CACHED = "cached"
    DISABLED = "disabled"
    MISSING_CREDENTIALS = "missing_credentials"
    UNAVAILABLE = "unavailable"
    INVALID_RESPONSE = "invalid_response"
    RATE_LIMITED = "rate_limited"


@dataclass
class ProviderResult:
    provider: str
    status: ProviderStatus
    data: Any = None
    fetched_at_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    error_code: str | None = None
    cached: bool = False

    @property
    def ok(self) -> bool:
        return self.status in (ProviderStatus.OK, ProviderStatus.CACHED)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "status": self.status.value,
            "ok": self.ok,
            "error_code": self.error_code,
            "cached": self.cached,
            "fetched_at_ms": self.fetched_at_ms,
            "environment": EXTERNAL_ENVIRONMENT,
            "data": self.data if self.ok else None,
        }


class _TokenBucket:
    def __init__(self, rate_per_minute: float, burst: int | None = None) -> None:
        self.rate_per_second = max(0.001, float(rate_per_minute) / 60.0)
        self.capacity = max(1.0, float(burst if burst is not None else max(1, int(rate_per_minute))))
        self.tokens = self.capacity
        self.updated = time.monotonic()

    def try_take(self) -> bool:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate_per_second)
        self.updated = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        return False


def _validate(url: str, allowed: set[tuple[str, str]]) -> None:
    parsed = urlparse(url)
    path_ok = any(parsed.hostname == host and parsed.path.startswith(prefix) for host, prefix in allowed)
    if parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.username or parsed.password \
            or parsed.fragment or not path_ok:
        raise ProviderEndpointRejected()


class ExternalDataProvider:
    """Base class: allowlist + rate limit + TTL cache + failure isolation."""

    name: str = ""
    required_settings: tuple[str, ...] = ()
    optional_settings: tuple[str, ...] = ()
    default_rate_per_minute: float = 10.0
    default_ttl_seconds: float = 60.0
    allowed_endpoints: set[tuple[str, str]] = set()

    def __init__(self, settings: Mapping[str, Any] | None = None, *,
                 http: AsyncProviderHTTP | None = None,
                 client: httpx.AsyncClient | None = None,
                 rate_per_minute: float | None = None,
                 ttl_seconds: float | None = None) -> None:
        self.settings = settings or {}
        self.http = http or AsyncProviderHTTP(client=client)
        self._owns_http = http is None
        self.bucket = _TokenBucket(rate_per_minute or self.default_rate_per_minute)
        self.ttl = float(ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds)
        self._cache: dict[str, tuple[float, Any]] = {}

    # ------------------------------------------------------------ settings
    def _setting(self, name: str) -> str | None:
        value = self.settings.get(name)
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @property
    def configured(self) -> bool:
        return all(self._setting(name) for name in self.required_settings)

    @property
    def enabled(self) -> bool:
        flag = self._setting(f"{self.name.upper()}_ENABLED")
        return flag is None or flag.lower() in ("1", "true", "yes", "on")

    # ------------------------------------------------------------- request
    async def _fetch_json(self, url: str, params: dict[str, Any] | None = None,
                          headers: dict[str, str] | None = None, *, key: str | None = None) -> ProviderResult:
        if not self.enabled:
            return ProviderResult(self.name, ProviderStatus.DISABLED, error_code="provider_disabled")
        if not self.configured:
            return ProviderResult(self.name, ProviderStatus.MISSING_CREDENTIALS, error_code="missing_credentials")
        if key and key in self._cache and self._cache[key][0] > time.monotonic():
            return ProviderResult(self.name, ProviderStatus.CACHED, data=self._cache[key][1], cached=True)
        if not self.bucket.try_take():
            return ProviderResult(self.name, ProviderStatus.RATE_LIMITED, error_code="provider_rate_limited")
        try:
            _validate(url, self.allowed_endpoints)
        except ProviderEndpointRejected:
            return ProviderResult(self.name, ProviderStatus.UNAVAILABLE, error_code="provider_endpoint_not_allowlisted")
        try:
            payload = await self.http.get_json(self.name, url, params=params, headers=headers or {},
                                               ttl_seconds=self.ttl)
        except Exception as exc:  # failure isolation: never propagate provider errors
            code = getattr(exc, "args", ["provider_unavailable"])[0]
            return ProviderResult(self.name, ProviderStatus.UNAVAILABLE,
                                  error_code=str(code) if code else "provider_unavailable")
        try:
            normalized = self.normalize(payload)
        except _AlphaVantageThrottled:
            return ProviderResult(self.name, ProviderStatus.RATE_LIMITED, error_code="provider_rate_limited")
        if normalized is None:
            return ProviderResult(self.name, ProviderStatus.INVALID_RESPONSE, error_code="provider_invalid_response")
        if key:
            self._cache[key] = (time.monotonic() + self.ttl, normalized)
        return ProviderResult(self.name, ProviderStatus.OK, data=normalized)

    def normalize(self, payload: Any) -> Any:
        return payload

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "enabled": self.enabled,
            "configured": self.configured,
            "requires": list(self.required_settings),
            "optional": list(self.optional_settings),
            "endpoints": sorted(f"https://{h}{p}" for h, p in self.allowed_endpoints),
            "tokens_available": round(self.bucket.tokens, 3),
            "upstream": self.http.health(self.name),
        }

    async def aclose(self) -> None:
        if self._owns_http:
            await self.http.aclose()


class CoinGeckoProvider(ExternalDataProvider):
    """Market capitalisation, price and 24h volume for coins (free demo tier)."""

    name = "coingecko"
    optional_settings = ("COINGECKO_API_KEY",)
    default_rate_per_minute = 10.0
    default_ttl_seconds = 60.0
    allowed_endpoints = {("api.coingecko.com", "/api/v3/simple/price"),
                         ("api.coingecko.com", "/api/v3/coins/markets"),
                         ("pro-api.coingecko.com", "/api/v3/simple/price"),
                         ("pro-api.coingecko.com", "/api/v3/coins/markets")}

    def _base(self) -> tuple[str, dict[str, str]]:
        key = self._setting("COINGECKO_API_KEY")
        if key:
            if key.startswith("CG-"):
                return "https://pro-api.coingecko.com", {"x-cg-pro-api-key": key}
            return "https://api.coingecko.com", {"x-cg-demo-api-key": key}
        return "https://api.coingecko.com", {}

    async def price(self, ids: list[str], vs: str = "usd") -> ProviderResult:
        base, headers = self._base()
        url = f"{base}/api/v3/simple/price"
        params = {"ids": ",".join(ids), "vs_currencies": vs, "include_24hr_vol": "true",
                  "include_market_cap": "true", "include_last_updated_at": "true"}
        return await self._fetch_json(url, params, headers, key=f"price:{params['ids']}:{vs}")

    def normalize(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, dict):
            return None
        rows = []
        for coin_id, values in sorted(payload.items()):
            if not isinstance(values, dict) or vs_price(values) is None:
                continue
            rows.append({"id": coin_id, "price": vs_price(values),
                         "volume_24h": values.get("usd_24h_vol"),
                         "market_cap": values.get("usd_market_cap"), "last_updated_at": values.get("last_updated_at")})
        return {"coins": rows}


def vs_price(values: dict[str, Any]) -> float | None:
    for k in ("usd", "brl", "eur"):
        if k in values:
            try:
                return float(values[k])
            except (TypeError, ValueError):
                return None
    return None


class GdeltProvider(ExternalDataProvider):
    """Global news/event monitoring (free, unauthenticated)."""

    name = "gdelt"
    default_rate_per_minute = 6.0
    default_ttl_seconds = 120.0
    allowed_endpoints = {("api.gdeltproject.org", "/api/v2/doc/doc")}

    async def articles(self, query: str, *, max_records: int = 50) -> ProviderResult:
        url = "https://api.gdeltproject.org/api/v2/doc/doc"
        params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": max(1, min(max_records, 250)),
                  "timespan": "1d", "sort": "datedesc"}
        return await self._fetch_json(url, params, key=f"art:{query}:{params['maxrecords']}")

    def normalize(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, dict):
            return None
        items = []
        for art in payload.get("articles", []) or []:
            url = art.get("url")
            if not isinstance(url, str) or not url.startswith("https://"):
                continue  # never propagate non-https links to clients
            items.append({"title": (art.get("title") or "").strip()[:300], "url": url[:500],
                          "source": (art.get("domain") or "")[:100], "seendate": art.get("seendate"),
                          "language": art.get("language")})
        return {"articles": items}


class FredProvider(ExternalDataProvider):
    """Macroeconomic series from the St. Louis Fed (requires FRED_API_KEY)."""

    name = "fred"
    required_settings = ("FRED_API_KEY",)
    default_rate_per_minute = 30.0
    default_ttl_seconds = 3600.0
    allowed_endpoints = {("api.stlouisfed.org", "/fred/series/observations")}

    async def observations(self, series_id: str, *, limit: int = 30) -> ProviderResult:
        if not series_id or not all(ch.isalnum() or ch in "._-" for ch in series_id):
            return ProviderResult(self.name, ProviderStatus.INVALID_RESPONSE, error_code="invalid_series_id")
        url = "https://api.stlouisfed.org/fred/series/observations"
        params = {"series_id": series_id, "api_key": self._setting("FRED_API_KEY") or "",
                  "file_type": "json", "sort_order": "desc", "limit": max(1, min(int(limit), 1000))}
        return await self._fetch_json(url, params, key=f"obs:{series_id}:{limit}")

    def normalize(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, dict) or "observations" not in payload:
            return None
        rows = []
        for obs in payload.get("observations", []):
            try:
                value = float(obs["value"])
            except (KeyError, TypeError, ValueError):
                continue  # FRED uses "." for missing values
            rows.append({"date": obs.get("date"), "value": value})
        return {"observations": rows}


class BrapiProvider(ExternalDataProvider):
    """Brazilian market quotes (B3). Token optional for a reduced free tier."""

    name = "brapi"
    optional_settings = ("BRAPI_TOKEN",)
    default_rate_per_minute = 10.0
    default_ttl_seconds = 60.0
    allowed_endpoints = {("brapi.dev", "/api/quote/")}

    async def quote(self, tickers: list[str]) -> ProviderResult:
        clean = [t.strip().upper() for t in tickers if t and t.replace("-", "").isalnum()]
        if not clean or len(clean) > 20:
            return ProviderResult(self.name, ProviderStatus.INVALID_RESPONSE, error_code="invalid_tickers")
        params: dict[str, Any] = {}
        token = self._setting("BRAPI_TOKEN")
        if token:
            params["token"] = token
        url = f"https://brapi.dev/api/quote/{','.join(clean)}"
        return await self._fetch_json(url, params, key=f"quote:{','.join(clean)}")

    def normalize(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            return None
        rows = []
        for item in payload["results"]:
            price = item.get("regularMarketPrice")
            try:
                price = float(price)
            except (TypeError, ValueError):
                continue
            rows.append({"symbol": item.get("symbol"), "price": price, "currency": "BRL",
                         "volume": item.get("regularMarketVolume"), "change_pct": item.get("regularMarketChangePercent"),
                         "market_time": item.get("regularMarketTime")})
        return {"quotes": rows}


class AlphaVantageProvider(ExternalDataProvider):
    """Technical indicators (RSI, SMA...) and daily series (free tier, key required)."""

    name = "alpha_vantage"
    required_settings = ("ALPHA_VANTAGE_API_KEY",)
    default_rate_per_minute = 5.0  # free tier: 25 requests/day; burst kept small
    default_ttl_seconds = 3600.0
    allowed_endpoints = {("www.alphavantage.co", "/query")}
    _ALLOWED_FUNCTIONS = {"RSI", "SMA", "EMA", "MACD", "TIME_SERIES_DAILY"}

    async def indicator(self, function: str, symbol: str, *, interval: str = "daily",
                        time_period: int = 14, series_type: str = "close") -> ProviderResult:
        if function not in self._ALLOWED_FUNCTIONS or not symbol.replace(".", "").isalnum():
            return ProviderResult(self.name, ProviderStatus.INVALID_RESPONSE, error_code="invalid_alpha_vantage_request")
        url = "https://www.alphavantage.co/query"
        params: dict[str, Any] = {"function": function, "symbol": symbol, "apikey": self._setting("ALPHA_VANTAGE_API_KEY") or ""}
        if function != "TIME_SERIES_DAILY":
            params.update({"interval": interval, "time_period": time_period, "series_type": series_type})
        return await self._fetch_json(url, params, key=f"{function}:{symbol}:{interval}:{time_period}")

    def normalize(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, dict):
            return None
        if "Note" in payload or "Information" in payload:
            raise _AlphaVantageThrottled()
        rows = []
        for key, values in sorted(payload.items()):
            if not key.startswith("Technical Analysis") and key != "Time Series (Daily)":
                continue
            if not isinstance(values, dict):
                continue
            for date, obs in sorted(values.items()):
                if isinstance(obs, dict):
                    row = {"date": date}
                    for field_name, raw in obs.items():
                        try:
                            row[field_name.split(": ", 1)[-1]] = float(raw)
                        except (TypeError, ValueError):
                            continue
                    rows.append(row)
        return {"series": rows} if rows else None


class _AlphaVantageThrottled(Exception):
    pass


class NewsApiProvider(ExternalDataProvider):
    """Development news integration (free developer tier, key required)."""

    name = "newsapi"
    required_settings = ("NEWSAPI_API_KEY",)
    default_rate_per_minute = 10.0
    default_ttl_seconds = 300.0
    allowed_endpoints = {("newsapi.org", "/v2/everything")}

    async def search(self, query: str, *, page_size: int = 20) -> ProviderResult:
        url = "https://newsapi.org/v2/everything"
        params = {"q": query[:200], "pageSize": max(1, min(int(page_size), 100)), "sortBy": "publishedAt",
                  "language": "en"}
        headers = {"X-Api-Key": self._setting("NEWSAPI_API_KEY") or ""}
        return await self._fetch_json(url, params, headers, key=f"q:{query}:{page_size}")

    def normalize(self, payload: Any) -> dict[str, Any] | None:
        if not isinstance(payload, dict) or payload.get("status") not in ("ok", None):
            return None
        items = []
        for art in payload.get("articles", []) or []:
            url = art.get("url")
            if not isinstance(url, str) or not url.startswith("https://"):
                continue
            items.append({"title": (art.get("title") or "")[:300], "url": url[:500],
                          "source": ((art.get("source") or {}).get("name") or "")[:100],
                          "published_at": art.get("publishedAt")})
        return {"articles": items}


class BinanceHistoricalProvider(ExternalDataProvider):
    """Official Binance historical kline ZIPs from ``data.binance.vision``.

    Only daily/monthly spot kline archives are accepted. Parsed rows are
    returned with their SHA-256 checksum; duplicates and out-of-order rows are
    rejected. It reuses the shared transport for timeout, retry and isolation.
    """

    name = "binance_historical"
    default_rate_per_minute = 20.0
    default_ttl_seconds = 0.0
    allowed_endpoints = {("data.binance.vision", "/data/spot/daily/klines/"),
                         ("data.binance.vision", "/data/spot/monthly/klines/")}

    def archive_url(self, symbol: str, interval: str, date: str, *, monthly: bool = False) -> str:
        sym = str(symbol).strip().upper()
        if not sym.isalnum() or interval not in ("1m", "5m", "15m", "1h", "4h", "1d"):
            raise ValueError("invalid_archive_request")
        period = "monthly" if monthly else "daily"
        return f"https://data.binance.vision/data/spot/{period}/klines/{sym}/{interval}/{sym}-{interval}-{date}.zip"

    async def klines(self, symbol: str, interval: str, date: str, *, monthly: bool = False,
                     max_rows: int = 2000) -> ProviderResult:
        try:
            url = self.archive_url(symbol, interval, date, monthly=monthly)
        except ValueError as exc:
            return ProviderResult(self.name, ProviderStatus.INVALID_RESPONSE, error_code=str(exc))
        if not self.enabled:
            return ProviderResult(self.name, ProviderStatus.DISABLED, error_code="provider_disabled")
        if not self.bucket.try_take():
            return ProviderResult(self.name, ProviderStatus.RATE_LIMITED, error_code="provider_rate_limited")
        try:
            _validate(url, self.allowed_endpoints)
        except ProviderEndpointRejected:
            return ProviderResult(self.name, ProviderStatus.UNAVAILABLE, error_code="provider_endpoint_not_allowlisted")
        try:
            content = await self._download(url)
            rows = parse_kline_zip(content, symbol=symbol, interval=interval, max_rows=max_rows)
        except Exception:
            return ProviderResult(self.name, ProviderStatus.UNAVAILABLE, error_code="provider_unavailable")
        if rows is None:
            return ProviderResult(self.name, ProviderStatus.INVALID_RESPONSE, error_code="provider_invalid_response")
        return ProviderResult(self.name, ProviderStatus.OK, data={
            "symbol": symbol.upper(), "interval": interval, "date": date, "monthly": monthly,
            "sha256": hashlib.sha256(content).hexdigest(), "rows": rows,
        })

    async def _download(self, url: str) -> bytes:
        client = getattr(self.http, "client", None)
        if client is None:
            raise RuntimeError("provider_unavailable")
        response = await client.get(url)
        response.raise_for_status()
        if len(response.content) > 50 * 1024 * 1024:
            raise ValueError("archive_too_large")
        return response.content

    def normalize(self, payload: Any) -> Any:
        return payload


def parse_kline_zip(content: bytes, *, symbol: str, interval: str, max_rows: int = 2000) -> list[dict[str, Any]] | None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        return None
    names = [n for n in archive.namelist() if n.lower().endswith(".csv")]
    if len(names) != 1:
        return None
    text = archive.read(names[0]).decode("utf-8", errors="strict")
    reader = csv.reader(io.StringIO(text))
    rows: list[dict[str, Any]] = []
    last_open = -1
    for raw in reader:
        if not raw or raw[0] in ("open_time", "Open time", ""):
            continue
        try:
            open_time = int(float(raw[0]))
            candle = {"open_time_ms": open_time, "open": float(raw[1]), "high": float(raw[2]),
                      "low": float(raw[3]), "close": float(raw[4]), "volume": float(raw[5]),
                      "close_time_ms": int(float(raw[6])), "quote_volume": float(raw[7]), "trades": int(float(raw[8]))}
        except (IndexError, ValueError):
            return None
        if candle["open_time_ms"] <= last_open or candle["high"] < max(candle["open"], candle["close"]) \
                or candle["low"] > min(candle["open"], candle["close"]):
            return None
        last_open = candle["open_time_ms"]
        rows.append(candle)
        if len(rows) >= max_rows:
            break
    return rows or None


PROVIDER_CLASSES = {
    "coingecko": CoinGeckoProvider,
    "gdelt": GdeltProvider,
    "fred": FredProvider,
    "brapi": BrapiProvider,
    "alpha_vantage": AlphaVantageProvider,
    "newsapi": NewsApiProvider,
    "binance_historical": BinanceHistoricalProvider,
}


class ExternalProviderRegistry:
    """Builds all adapters from settings and isolates failures per provider."""

    def __init__(self, settings: Mapping[str, Any] | None = None, *,
                 client: httpx.AsyncClient | None = None,
                 http: AsyncProviderHTTP | None = None,
                 providers: Mapping[str, ExternalDataProvider] | None = None) -> None:
        if providers is not None:
            self.providers = dict(providers)
        else:
            shared = http or AsyncProviderHTTP(client=client)
            self.providers = {name: cls(settings, http=shared) for name, cls in PROVIDER_CLASSES.items()}

    def get(self, name: str) -> ExternalDataProvider:
        try:
            return self.providers[name]
        except KeyError:
            raise KeyError("unknown_provider") from None

    async def gather(self, calls: Mapping[str, Any]) -> dict[str, ProviderResult]:
        """Run ``{provider: awaitable}``; a failure never affects the others."""
        import asyncio

        names = list(calls)
        outcomes = await asyncio.gather(*calls.values(), return_exceptions=True)
        results: dict[str, ProviderResult] = {}
        for name, outcome in zip(names, outcomes):
            if isinstance(outcome, ProviderResult):
                results[name] = outcome
            else:
                results[name] = ProviderResult(name, ProviderStatus.UNAVAILABLE, error_code="provider_unavailable")
        return results

    def status(self) -> list[dict[str, Any]]:
        return [provider.health() for provider in self.providers.values()]


__all__ = [
    "AlphaVantageProvider",
    "BinanceHistoricalProvider",
    "BrapiProvider",
    "CoinGeckoProvider",
    "ExternalDataProvider",
    "ExternalProviderRegistry",
    "FredProvider",
    "GdeltProvider",
    "NewsApiProvider",
    "ProviderResult",
    "ProviderStatus",
    "parse_kline_zip",
]
