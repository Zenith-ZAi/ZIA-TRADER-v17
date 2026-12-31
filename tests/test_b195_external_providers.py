"""B19.5 — Free external provider adapters (section E)."""
from __future__ import annotations

import asyncio
import io
import zipfile

import httpx
import pytest

from infra.external_providers import (
    AlphaVantageProvider,
    BinanceHistoricalProvider,
    BrapiProvider,
    CoinGeckoProvider,
    ExternalProviderRegistry,
    FredProvider,
    GdeltProvider,
    NewsApiProvider,
    ProviderStatus,
    parse_kline_zip,
)


def _client(handler: httpx._types.RequestHandler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)


def _run(coro):
    return asyncio.run(coro)


def test_coingecko_normalization_and_optional_key_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["key"] = request.headers.get("x-cg-demo-api-key")
        assert "api_key" not in str(request.url)
        return httpx.Response(200, json={"bitcoin": {"usd": 50000.0, "usd_market_cap": 1e12, "usd_24h_vol": 3e10}})

    async def scenario():
        provider = CoinGeckoProvider({"COINGECKO_API_KEY": "cg-demo-key"}, client=_client(handler))
        result = await provider.price(["bitcoin"])
        assert result.status == ProviderStatus.OK
        assert result.data["coins"][0] == {"id": "bitcoin", "price": 50000.0, "volume_24h": 3e10,
                                           "market_cap": 1e12, "last_updated_at": None}
        assert seen == {"host": "api.coingecko.com", "key": "cg-demo-key"}
        cached = await provider.price(["bitcoin"])
        assert cached.status == ProviderStatus.CACHED and cached.cached
        health = provider.health()
        assert "cg-demo-key" not in str(health) and health["configured"] is True

    _run(scenario())


def test_missing_credentials_never_crash_and_return_no_data():
    async def scenario():
        for cls, call in (
            (FredProvider, lambda p: p.observations("GDPC1")),
            (AlphaVantageProvider, lambda p: p.indicator("RSI", "IBM")),
            (NewsApiProvider, lambda p: p.search("bitcoin")),
        ):
            provider = cls({}, client=_client(lambda r: httpx.Response(200, json={})))
            result = await call(provider)
            assert result.status == ProviderStatus.MISSING_CREDENTIALS
            assert result.data is None and result.ok is False
        disabled = GdeltProvider({"GDELT_ENABLED": "false"}, client=_client(lambda r: httpx.Response(200, json={})))
        assert (await disabled.articles("btc")).status == ProviderStatus.DISABLED

    _run(scenario())


def test_gdelt_fred_brapi_newsapi_normalization():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v2/doc/doc":
            return httpx.Response(200, json={"articles": [
                {"title": " Fed holds rates ", "url": "https://example.com/a", "domain": "example.com", "seendate": "20261230"},
                {"title": "bad", "url": "http://insecure.example/b", "domain": "x"},
            ]})
        if path == "/fred/series/observations":
            assert request.url.params["api_key"] == "fred-key"
            return httpx.Response(200, json={"observations": [{"date": "2026-10-01", "value": "2.9"},
                                                              {"date": "2026-07-01", "value": "."}]})
        if path.startswith("/api/quote/"):
            assert request.url.path.endswith("PETR4,VALE3")
            return httpx.Response(200, json={"results": [{"symbol": "PETR4", "regularMarketPrice": 38.5,
                                                          "regularMarketVolume": 100, "regularMarketChangePercent": 1.2},
                                                         {"symbol": "VALE3", "regularMarketPrice": None}]})
        if path == "/v2/everything":
            assert request.headers["X-Api-Key"] == "news-key"
            return httpx.Response(200, json={"status": "ok", "articles": [
                {"title": "BTC up", "url": "https://news.example/1", "source": {"name": "News"}, "publishedAt": "2026-12-30T10:00:00Z"}]})
        raise AssertionError(path)

    async def scenario():
        client = _client(handler)
        gdelt = await GdeltProvider({}, client=client).articles("fed")
        assert gdelt.data["articles"] == [{"title": "Fed holds rates", "url": "https://example.com/a",
                                           "source": "example.com", "seendate": "20261230", "language": None}]
        fred = await FredProvider({"FRED_API_KEY": "fred-key"}, client=client).observations("GDPC1")
        assert fred.data["observations"] == [{"date": "2026-10-01", "value": 2.9}]
        brapi = await BrapiProvider({}, client=client).quote(["petr4", "vale3"])
        assert brapi.data["quotes"] == [{"symbol": "PETR4", "price": 38.5, "currency": "BRL", "volume": 100,
                                         "change_pct": 1.2, "market_time": None}]
        news = await NewsApiProvider({"NEWSAPI_API_KEY": "news-key"}, client=client).search("bitcoin")
        assert news.data["articles"][0]["source"] == "News"

    _run(scenario())


def test_alpha_vantage_free_tier_note_is_rate_limited_not_success():
    async def scenario():
        provider = AlphaVantageProvider(
            {"ALPHA_VANTAGE_API_KEY": "av-key"},
            client=_client(lambda r: httpx.Response(200, json={"Note": "Thank you... 25 requests per day"})),
        )
        result = await provider.indicator("RSI", "IBM")
        assert result.status == ProviderStatus.RATE_LIMITED
        bad = await provider.indicator("UNKNOWN_FN", "IBM")
        assert bad.status == ProviderStatus.INVALID_RESPONSE

    _run(scenario())


def test_endpoint_allowlist_blocks_foreign_hosts():
    async def scenario():
        provider = GdeltProvider({}, client=_client(lambda r: httpx.Response(200, json={"articles": []})))
        provider.allowed_endpoints = set()  # simulate a tampered allowlist
        result = await provider.articles("x")
        assert result.status == ProviderStatus.UNAVAILABLE
        assert result.error_code == "provider_endpoint_not_allowlisted"

    _run(scenario())


def test_registry_isolates_failures_per_provider():
    async def scenario():
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "api.gdeltproject.org":
                return httpx.Response(500)
            return httpx.Response(200, json={"bitcoin": {"usd": 1.0}})

        registry = ExternalProviderRegistry({"NEWSAPI_API_KEY": "k"}, client=_client(handler))
        results = await registry.gather({
            "gdelt": registry.get("gdelt").articles("x"),
            "coingecko": registry.get("coingecko").price(["bitcoin"]),
            "newsapi": registry.get("newsapi").search("x"),
        })
        assert results["gdelt"].status == ProviderStatus.UNAVAILABLE
        assert results["coingecko"].status == ProviderStatus.OK
        status = {item["provider"]: item for item in registry.status()}
        assert set(status) == {"coingecko", "gdelt", "fred", "brapi", "alpha_vantage", "newsapi", "binance_historical"}

    _run(scenario())


def test_binance_historical_archive_download_parse_and_reject_bad_rows():
    rows = "open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_base,taker_quote,ignore\n" \
           "1700000000000,100,110,90,105,10,1700000059999,1000,5,0,0,0\n" \
           "1700000060000,105,112,104,111,8,1700000119999,900,4,0,0,0\n"

    def make_zip(text: str) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("BTCUSDT-1m-2023-11-14.csv", text)
        return buf.getvalue()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "data.binance.vision"
        if "2023-11-15" in request.url.path:
            return httpx.Response(200, content=make_zip(
                "1700000000000,100,110,90,105,10,1700000059999,1000,5,0,0,0\n"
                "1700000060000,105,90,80,111,8,1700000119999,900,4,0,0,0\n"))  # close above high
        return httpx.Response(200, content=make_zip(rows))

    async def scenario():
        provider = BinanceHistoricalProvider({}, client=_client(handler))
        ok = await provider.klines("BTCUSDT", "1m", "2023-11-14")
        assert ok.status == ProviderStatus.OK
        assert len(ok.data["rows"]) == 2 and len(ok.data["sha256"]) == 64
        bad = await provider.klines("BTCUSDT", "1m", "2023-11-15")
        assert bad.status == ProviderStatus.INVALID_RESPONSE
        assert parse_kline_zip(b"not-a-zip", symbol="BTCUSDT", interval="1m") is None
        invalid = await provider.klines("../etc", "1m", "2023-11-14")
        assert invalid.status == ProviderStatus.INVALID_RESPONSE

    _run(scenario())
