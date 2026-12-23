"""B15 credential/data preflight. Public reads and account GET only; never sends orders.

Run with protected environment loaded. Outputs contain no credential values or
provider bodies. No redirects, proxies or live/Mainnet endpoints are used.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time
from datetime import datetime, timezone
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import redis
from sqlalchemy import text

from config.settings import Settings
from core.market_data_collector import UnifiedMarketDataCollector
from database_manager import DatabaseManager
from security.exchange_connection_manager import ExchangeConnectionManager
from security.exchange_credentials import ExchangeCredentials

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/evidence/b15"
NOW = datetime.now(timezone.utc).isoformat()
CLIENT = httpx.Client(timeout=12.0, follow_redirects=False, trust_env=False)


def write(path: str, data: dict) -> None:
    target = OUT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def check(source: str, mode: str, expected: str, actual: dict, *, errors=None, limitations=None) -> dict:
    return {
        "timestamp_utc": NOW, "code_version": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "dataset_id": None, "model_id": None, "execution_mode": mode, "scenario": "b15_lightweight_connectivity_preflight",
        "expected": expected, "actual": actual, "result": "PASSED" if not errors else "BLOCKED",
        "errors": errors or [], "limitations": limitations or ["No financial order, training or production execution"],
    }


def credentials(settings: Settings) -> dict:
    values = {
        "BINANCE_TESTNET_KEY": os.getenv("BINANCE_TESTNET_KEY"), "BINANCE_TESTNET_SECRET": os.getenv("BINANCE_TESTNET_SECRET"),
        "ZIA_AWS_KMS_KEY_ID": os.getenv("ZIA_AWS_KMS_KEY_ID"),
        "AWS_ACCESS_KEY_ID": os.getenv("AWS_ACCESS_KEY_ID"),
        "AWS_SECRET_ACCESS_KEY": os.getenv("AWS_SECRET_ACCESS_KEY"),
        "ALPHA_VANTAGE_API_KEY": os.getenv("ALPHA_VANTAGE_API_KEY"), "COINGECKO_API_KEY": os.getenv("COINGECKO_API_KEY"),
    }
    return {name: {"available": bool(value), "masked": "***configured***" if value else "missing"} for name, value in values.items()}


def public_check(name: str, url: str, headers=None) -> dict:
    started = time.monotonic()
    try:
        response = CLIENT.get(url, headers=headers or {})
        code = response.json().get("code") if response.status_code >= 400 else None
        error = "restricted_location" if response.status_code == 451 else "rate_limited" if response.status_code == 429 else "http_error" if response.status_code >= 400 else None
        if code == 0:
            error = "restricted_location"
        actual = {"http_status": response.status_code, "latency_ms": int((time.monotonic() - started) * 1000), "body_omitted": True, "provider_error_code": code if isinstance(code, int) else None}
        return check(name, "public_connectivity_read_only", "allowed public endpoint", actual, errors=[error] if error else [])
    except httpx.HTTPError as exc:
        return check(name, "public_connectivity_read_only", "public endpoint responds", {"error_type": type(exc).__name__}, errors=["transport_error"])


def kms_check(settings: Settings) -> dict:
    try:
        import boto3
        session = boto3.Session()
        client = session.client("kms", region_name=urlsplit(os.getenv("ZIA_AWS_KMS_KEY_ID", "")).netloc or "us-east-2")
        info = client.describe_key(KeyId=os.getenv("ZIA_AWS_KMS_KEY_ID", ""))["KeyMetadata"]
        return check("kms_identity_and_key_read", "kms_read_only", "authorized metadata read; no encrypt/decrypt/order",
                     {"identity_resolved": True, "key_state": info.get("KeyState"), "key_enabled": info.get("Enabled"), "key_arn_matches_reference": info.get("Arn") == os.getenv("ZIA_AWS_KMS_KEY_ID", "")})
    except Exception as exc:
        return check("kms_identity_and_key_read", "kms_read_only", "authorized metadata read", {}, errors=[f"kms_access_{type(exc).__name__}"])


def storage_checks(settings: Settings) -> dict:
    results = {}
    try:
        manager = DatabaseManager(settings.DATABASE_URL)
        with manager.SessionLocal() as session:
            session.execute(text("SELECT 1"))
        results["postgresql"] = check("postgresql", "local_database_read_only", "SELECT 1 succeeds", {"persistent_driver": settings.DATABASE_URL.startswith("postgresql"), "connection_ok": True})
    except Exception as exc:
        results["postgresql"] = check("postgresql", "local_database_read_only", "SELECT 1 succeeds", {}, errors=[f"database_{type(exc).__name__}"])
    try:
        conn = redis.from_url(settings.REDIS_URL, socket_timeout=5)
        conn.ping()
        info = conn.info("keyspace")
        count = int(info.get("db0", {}).get("keys", 0))
        conn.close()
        results["redis"] = check("redis", "local_cache_read_only", "PING succeeds", {"persistent_endpoint": not urlsplit(settings.REDIS_URL).hostname in {"localhost", "127.0.0.1"}, "connection_ok": True, "db0_keys": count})
    except Exception as exc:
        results["redis"] = check("redis", "local_cache_read_only", "PING succeeds", {}, errors=[f"redis_{type(exc).__name__}"])
    return results


async def providers(settings: Settings) -> dict:
    collector = UnifiedMarketDataCollector(settings, None)
    # Existing collector requires explicit provider opt-in; no trading feed is mutated.
    settings.MARKET_DATA_INGESTION_ENABLED = True
    settings.MARKET_DATA_BINANCE_PUBLIC_ENABLED = True
    settings.MARKET_DATA_ALPHA_VANTAGE_ENABLED = True
    results = {}
    try:
        result = await collector.collect(asset_class="crypto", symbols=["BTC/USDT"], providers=["binance_public"], timeframe="1h", limit=35, dry_run=True)
        entry = result["provider_results"][0]
        results["binance_public_candles"] = check("binance_public_candles", "historical_real_public_ohlcv", "35 closed valid candles", entry, errors=[entry["error_code"]] if entry["error_code"] else [], limitations=["Lightweight recent public feed, not a trading authorization"])
    except Exception as exc:
        results["binance_public_candles"] = check("binance_public_candles", "historical_real_public_ohlcv", "35 closed valid candles", {}, errors=[f"provider_{type(exc).__name__}"])
    try:
        result = await collector.collect(asset_class="equity", symbols=["SPY"], providers=["alpha_vantage"], timeframe="1d", limit=30, dry_run=True)
        entry = result["provider_results"][0]
        results["alpha_vantage_daily"] = check("alpha_vantage_daily", "historical_real_public_ohlcv", "closed daily reference candles", entry, errors=[entry["error_code"]] if entry["error_code"] else [], limitations=["Read-only daily equity reference, never crypto/Testnet execution data"])
    except Exception as exc:
        results["alpha_vantage_daily"] = check("alpha_vantage_daily", "historical_real_public_ohlcv", "closed daily reference candles", {}, errors=[f"provider_{type(exc).__name__}"])
    try:
        endpoint = settings.COINGECKO_BASE_URL.rstrip("/") + "/simple/price"
        response = CLIENT.get(endpoint, params={"ids": "bitcoin", "vs_currencies": "usd"}, headers={"x_cg_demo_api_key": settings.COINGECKO_API_KEY or ""})
        payload = response.json()
        valid = response.status_code == 200 and isinstance(payload, dict) and payload.get("bitcoin", {}).get("usd", 0) > 0
        error = "restricted_or_invalid_key" if response.status_code in {401, 403} else "rate_limited" if response.status_code == 429 else "invalid_response" if not valid else None
        results["coingecko_market_context"] = check("coingecko_market_context", "live_public_aggregate_context", "positive USD price, no candle/order claim", {"http_status": response.status_code, "positive_btc_usd_price": valid, "body_omitted": True}, errors=[error] if error else [], limitations=["Aggregate market price context; not executable exchange OHLCV"])
    except Exception as exc:
        results["coingecko_market_context"] = check("coingecko_market_context", "live_public_aggregate_context", "positive USD price", {}, errors=[f"provider_{type(exc).__name__}"])
    await collector.aclose()
    return results


async def websocket_check() -> dict:
    import websockets
    try:
        async with websockets.connect("wss://data-stream.binance.vision/ws/btcusdt@trade", open_timeout=10) as ws:
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            valid = message.get("e") == "trade" and float(message.get("p", 0)) > 0
            return check("binance_public_market_websocket", "live_public_market_trade_only", "public BTCUSDT trade frame",
                         {"frame_received": True, "event_type": "trade" if valid else "invalid", "positive_price": valid}, errors=[] if valid else ["invalid_frame"])
    except Exception as exc:
        return check("binance_public_market_websocket", "live_public_market_trade_only", "public trade frame", {}, errors=[f"websocket_{type(exc).__name__}"])


def news_check() -> dict:
    url = "https://news.google.com/rss/search?q=bitcoin+etf+when:1d&hl=en-US&gl=US&ceid=US:en"
    try:
        response = CLIENT.get(url)
        items = re.findall(r"<item>", response.text)
        valid = response.status_code == 200 and len(items) > 0
        return check("financial_news_public_rss", "live_public_financial_news", "available public news headlines; no trade authorization",
                     {"http_status": response.status_code, "headline_count": len(items), "body_omitted": True}, errors=[] if valid else ["empty_or_unavailable"], limitations=["Headline availability only; no sentiment reliability or shock gate approval claimed"])
    except Exception as exc:
        return check("financial_news_public_rss", "live_public_financial_news", "public news availability", {}, errors=[f"news_{type(exc).__name__}"])


def testnet_check(settings: Settings) -> dict:
    if not os.getenv("BINANCE_TESTNET_KEY", "") or not os.getenv("BINANCE_TESTNET_SECRET", ""):
        return check("binance_testnet_account_get", "testnet_account_read_only", "no order; fail closed when keys missing", {}, errors=["missing_credentials"])
    if settings.ENVIRONMENT not in {"development", "test", "testing"}:
        return check("binance_testnet_account_get", "testnet_account_read_only", "development-only preflight", {}, errors=["unsafe_environment"])
    result = ExchangeConnectionManager(settings).validate(exchange="binance", environment="testnet", credentials=ExchangeCredentials(provider="binance", api_key=os.getenv("BINANCE_TESTNET_KEY", ""), secret_key=os.getenv("BINANCE_TESTNET_SECRET", "")))
    return check("binance_testnet_account_get", "testnet_account_read_only", "authenticated GET only; no financial order",
                 {"passed": result.passed, "status": result.status, "error_code": result.error_code, "http_status": result.http_status, "latency_ms": result.latency_ms, "permission_count": len(result.permissions), "account_identity": result.account_identity},
                 errors=[] if result.passed else [result.error_code or "testnet_validation_failed"], limitations=["Testnet credentials/account only; never production or Mainnet"])


async def main() -> None:
    settings = Settings(_env_file=None)
    assert not settings.LIVE_TRADING_ENABLED and not settings.LIVE_MODE
    assert settings.BINANCE_MODE == "simulated"
    cred = credentials(settings)
    write("credential_status.json", check("credentials", "configuration_presence_only", "authorized references available; values never emitted", {"credentials": cred, "environment": settings.ENVIRONMENT, "auth_mode": settings.AUTH_MODE, "live_enabled": False, "mainnet_enabled": False}))
    results = {"binance_testnet_account_get": testnet_check(settings), "binance_public_time": public_check("binance_public_time", "https://data-api.binance.vision/api/v3/time")}
    results.update(storage_checks(settings))
    results["kms_identity_and_key_read"] = kms_check(settings)
    results.update(await providers(settings))
    results["binance_public_market_websocket"] = await websocket_check()
    results["financial_news_public_rss"] = news_check()
    write("connectivity.json", check("external_api_preflight", "public_and_testnet_read_only", "availability and restriction report", {"checks": results, "missing_configuration": [name for name, value in cred.items() if not value["available"]]}))
    write("data_classification.json", check("data_classification", "classification_only", "distinct data/execution classes", {"classes": {
        "synthetic": "Deterministic fixtures; never real-market evidence",
        "historical_real_market": "Certified Binance archive and downloaded public OHLCV",
        "live_public_market": "Public REST snapshot and WS trade; not executed trades",
        "simulated_orders": "Virtual broker fills and local ledger only",
        "testnet_orders": "None submitted in B15 preflight; Testnet account GET only",
        "production_execution": "Disabled; no live/Mainnet connectivity used",
    }, "orders_sent": 0, "mainnet_used": False}))
    counts = {"passed": sum(v["result"] == "PASSED" for v in results.values()), "blocked": sum(v["result"] != "PASSED" for v in results.values())}
    write("summary.json", check("preflight_summary", "engineering_read_only", "required configuration available; restrictions explicit", {"counts": counts, "checks": {k: v["result"] for k, v in results.items()}, "orders_sent": 0, "mainnet_used": False, "production_eligible": False}, errors=["external_restriction" if counts["blocked"] else None] if counts["blocked"] else []))
    print(json.dumps({"timestamp_utc": NOW, "passed": counts["passed"], "blocked": counts["blocked"], "checks": {k: {"result": v["result"], "errors": v["errors"]} for k, v in results.items()}}, indent=2))
    CLIENT.close()


if __name__ == "__main__":
    asyncio.run(main())
