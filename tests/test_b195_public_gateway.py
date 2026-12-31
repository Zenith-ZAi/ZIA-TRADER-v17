"""B19.5 — Public real-market Binance gateway (section D)."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from infra.binance_public_gateway import (
    BinancePublicMarketGateway,
    GatewayHostRejected,
    MarketDataStale,
    PublicGatewayError,
    PublicStreamNormalizer,
    RateLimited,
    public_combined_stream_url,
    reconnect_delay,
)


def _gateway(handler, **kwargs) -> BinancePublicMarketGateway:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://data-api.binance.vision")
    return BinancePublicMarketGateway(client=client, backoff_base_seconds=0.001, **kwargs)


def _now() -> int:
    return int(time.time() * 1000)


def _run(coro):
    return asyncio.run(coro)


def test_gateway_rejects_trading_and_testnet_hosts():
    for url in ("https://api.binance.com", "https://testnet.binance.vision", "http://data-api.binance.vision",
                "https://data-api.binance.vision.evil.example"):
        with pytest.raises(GatewayHostRejected):
            BinancePublicMarketGateway(base_url=url)
    with pytest.raises(GatewayHostRejected):
        public_combined_stream_url(["btcusdt@trade"], base="wss://stream.binance.com")


def test_stream_url_and_name_validation():
    url = public_combined_stream_url(["btcusdt@kline_1m", "btcusdt@trade", "btcusdt@depth20@100ms", "btcusdt@trade"])
    assert url == ("wss://data-stream.binance.vision/stream?streams="
                   "btcusdt@kline_1m/btcusdt@trade/btcusdt@depth20@100ms")
    with pytest.raises(PublicGatewayError):
        public_combined_stream_url(["BTCUSDT@trade"])
    with pytest.raises(PublicGatewayError):
        public_combined_stream_url(["btcusdt@marginAccount"])


def test_clock_sync_klines_drop_open_candle_dedupe_and_staleness():
    async def scenario():
        server_now = _now()
        interval = 60_000

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v3/time":
                return httpx.Response(200, json={"serverTime": server_now + 1500})
            assert request.url.path == "/api/v3/klines"
            assert request.url.params["symbol"] == "BTCUSDT"
            base = (server_now // interval) * interval - 3 * interval
            rows = []
            for i in range(4):
                ot = base + i * interval
                rows.append([ot, "100.0", "110.0", "90.0", "105.0", "12.5", ot + interval - 1, "1300", 42, "0", "0", "0"])
            rows.append(rows[-2])  # duplicate open time
            rows.append([server_now // interval * interval, "105", "108", "104", "106", "1", server_now // interval * interval + interval - 1, "106", 3, "0", "0", "0"])  # open candle
            return httpx.Response(200, json=rows, headers={"X-MBX-USED-WEIGHT-1M": "12"})

        gw = _gateway(handler)
        offset = await gw.sync_time()
        assert offset >= 1000
        candles, prov = await gw.candles("btcusdt", interval="1m", limit=10, max_age_seconds=600)
        assert [c.open_time_ms for c in candles] == sorted({c.open_time_ms for c in candles})
        assert all(c.close_time_ms < gw.server_time_ms() for c in candles)
        assert prov.environment == "real_market" and prov.source == "binance_public_spot"
        assert len(prov.payload_sha256) == 64 and prov.weight_used_1m == 12
        assert gw.health()["environment"] == "real_market"

        def old_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v3/time":
                return httpx.Response(200, json={"serverTime": server_now})
            old_base = (server_now // interval) * interval - 600 * interval
            rows = [[old_base + i * interval, "1", "2", "0.5", "1.5", "1", old_base + i * interval + interval - 1,
                     "1", 1, "0", "0", "0"] for i in range(3)]
            return httpx.Response(200, json=rows)

        stale = _gateway(old_handler)
        await stale.sync_time()
        with pytest.raises(MarketDataStale):
            await stale.candles("BTCUSDT", interval="1m", limit=3, max_age_seconds=60)
        fresh_unbounded, _ = await stale.candles("BTCUSDT", interval="1m", limit=3, max_age_seconds=None)
        assert len(fresh_unbounded) == 3
        with pytest.raises(PublicGatewayError):
            await gw.candles("BTCUSDT", interval="2m")
        await gw.close()
        await stale.close()

    _run(scenario())


def test_symbol_filters_quantize_floor_and_validate_notional():
    async def scenario():
        info = {
            "symbols": [{
                "symbol": "BTCUSDT", "status": "TRADING", "baseAsset": "BTC", "quoteAsset": "USDT",
                "filters": [
                    {"filterType": "PRICE_FILTER", "minPrice": "0.01", "maxPrice": "1000000", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "minQty": "0.001", "maxQty": "9000", "stepSize": "0.001"},
                    {"filterType": "NOTIONAL", "minNotional": "5", "applyToMarket": True},
                ],
            }]
        }
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(200, json=info)

        gw = _gateway(handler, exchange_info_ttl_seconds=300)
        filters, prov = await gw.symbol_filters("btcusdt")
        _, _ = await gw.symbol_filters("BTCUSDT")
        assert calls["n"] == 1  # cached
        assert prov.environment == "real_market"
        result = filters.validate_order(qty="0.1519", price="100.019")
        assert str(result["qty"]) == "0.151"
        assert str(result["notional"]) == "15.10151"
        assert str(result["price"]) == "100.01"
        with pytest.raises(ValueError):
            filters.validate_order(qty="0.0005", price="100")
        with pytest.raises(ValueError):
            filters.validate_order(qty="0.01", price="100")  # 1 USDT < minNotional 5
        with pytest.raises(PublicGatewayError):
            await gw.symbol_filters("ETHUSDT")
        await gw.close()

    _run(scenario())


def test_order_book_ticker_and_trades_dedupe():
    async def scenario():
        trades = [{"a": 10 + i, "p": "100.0", "q": "0.5", "f": 1, "l": 1, "T": _now(), "m": i % 2 == 0} for i in range(5)]

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/api/v3/depth":
                return httpx.Response(200, json={"lastUpdateId": 77, "bids": [["100.0", "1"], ["99.9", "2"]],
                                                 "asks": [["100.1", "1"], ["100.2", "3"]]})
            if path == "/api/v3/ticker/24hr":
                return httpx.Response(200, json={"symbol": "BTCUSDT", "lastPrice": "100", "highPrice": "110",
                                                 "lowPrice": "90", "volume": "50", "quoteVolume": "5000",
                                                 "count": 1000, "closeTime": _now()})
            if path == "/api/v3/ticker/price":
                return httpx.Response(200, json={"symbol": "BTCUSDT", "price": "100.5"})
            if path == "/api/v3/aggTrades":
                return httpx.Response(200, json=trades)
            raise AssertionError(path)

        gw = _gateway(handler)
        book, _ = await gw.order_book("BTCUSDT", limit=5)
        assert book.best_bid == 100.0 and book.best_ask == 100.1
        assert round(book.spread, 6) == 0.1 and book.mid == 100.05
        ticker, _ = await gw.ticker_24h("BTCUSDT")
        assert ticker["range_pct_24h"] == 20.0 and ticker["quote_volume"] == 5000.0
        price, _ = await gw.ticker_price("BTCUSDT")
        assert price["price"] == 100.5
        first, _ = await gw.recent_trades("BTCUSDT", limit=5)
        second, _ = await gw.recent_trades("BTCUSDT", limit=5)
        assert len(first) == 5 and second == []  # duplicate events dropped
        await gw.close()

    _run(scenario())


def test_rate_limit_418_ban_429_retry_and_weight_budget():
    async def scenario():
        state = {"n": 0, "mode": "418"}

        def handler(request: httpx.Request) -> httpx.Response:
            state["n"] += 1
            if state["mode"] == "418":
                return httpx.Response(418, json={"msg": "IP banned"})
            if state["mode"] == "429" and state["n"] < 3:
                return httpx.Response(429, headers={"Retry-After": "0.01"}, json={})
            return httpx.Response(200, json={"symbol": "BTCUSDT", "price": "1"},
                                  headers={"X-MBX-USED-WEIGHT-1M": "99999"})

        gw = _gateway(handler, ban_cooldown_seconds=60)
        with pytest.raises(RateLimited) as banned:
            await gw.ticker_price("BTCUSDT")
        assert banned.value.banned_until_ms is not None
        with pytest.raises(RateLimited):
            await gw.ticker_price("BTCUSDT")  # still banned, no new request

        state["mode"] = "429"
        gw2 = _gateway(handler)
        result, _ = await gw2.ticker_price("BTCUSDT")
        assert result["price"] == 1.0 and state["n"] == 3
        with pytest.raises(RateLimited):
            await gw2.ticker_price("BTCUSDT")  # local weight budget exhausted

    _run(scenario())


def test_retry_on_5xx_is_bounded_and_errors_are_sanitized():
    async def scenario():
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(503, text="secret=leak")

        gw = _gateway(handler, max_retries=2)
        with pytest.raises(PublicGatewayError) as err:
            await gw.ticker_price("BTCUSDT")
        assert calls["n"] == 3
        assert "leak" not in str(err.value) and "secret" not in str(err.value)

    _run(scenario())


def test_realized_volatility_from_closed_candles():
    async def scenario():
        server_now = _now()
        interval = 3_600_000
        base = (server_now // interval) * interval - 25 * interval

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v3/time":
                return httpx.Response(200, json={"serverTime": server_now})
            closes = [100 * (1.01 if i % 2 else 0.99) ** 1 for i in range(25)]
            rows = []
            for i, close in enumerate(closes):
                ot = base + i * interval
                rows.append([ot, str(close), str(close * 1.001), str(close * 0.999), str(close), "1",
                             ot + interval - 1, "1", 1, "0", "0", "0"])
            return httpx.Response(200, json=rows)

        gw = _gateway(handler)
        vol, prov = await gw.realized_volatility("BTCUSDT", interval="1h", window=24)
        assert vol > 0 and prov.environment == "real_market"
        await gw.close()

    _run(scenario())


def test_stream_normalizer_dedup_stale_and_reconnect_backoff():
    normalizer = PublicStreamNormalizer(max_age_seconds=5)
    now = _now()
    kline = {"stream": "btcusdt@kline_1m", "data": {"e": "kline", "s": "BTCUSDT", "k": {
        "t": now - 1000, "o": "1", "h": "2", "l": "0.5", "c": "1.5", "v": "3", "u": 5, "x": False}}}
    assert normalizer.normalize(kline, now_ms=now)["environment"] == "real_market"
    assert normalizer.normalize(kline, now_ms=now) is None  # duplicate
    old = {"stream": "btcusdt@trade", "data": {"e": "aggTrade", "s": "BTCUSDT", "a": 1, "p": "1",
                                               "q": "1", "T": now - 60_000, "m": True}}
    assert normalizer.normalize(old, now_ms=now) is None  # stale
    normalizer.reset()
    assert normalizer.health()["reconnects"] == 1
    delays = [reconnect_delay(i, base_seconds=0.5, cap_seconds=30) for i in range(20)]
    assert all(0.5 <= d <= 37.5 for d in delays)
    assert max(delays) <= 37.5 and delays[0] < delays[5]
