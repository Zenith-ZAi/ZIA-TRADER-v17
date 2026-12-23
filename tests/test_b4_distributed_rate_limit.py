"""B4-RL — rate limit distribuído por IP/usuário (Redis real quando disponível).

Testes com Redis usam ``ZIA_REDIS_TEST_URL`` e prefixo único; sem a variável
ficam SKIPPED com motivo explícito. Os testes de fallback local rodam sempre.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from b4_support import make_settings, make_test_app, sqlite_factory_file
from security.distributed_rate_limiter import DistributedRateLimiter

REDIS_URL = os.getenv("ZIA_REDIS_TEST_URL", "").strip()
requires_redis = pytest.mark.skipif(
    not REDIS_URL, reason="ZIA_REDIS_TEST_URL ausente (Redis real não configurado)"
)


def _limiter(limit: int, *, interval: int = 60, backend: str = "redis") -> DistributedRateLimiter:
    return DistributedRateLimiter(
        scope="test",
        limit=limit,
        interval=interval,
        backend=backend,
        redis_url=REDIS_URL,
        prefix=f"zia:test:rl:{uuid.uuid4().hex[:8]}",
    )


@requires_redis
def test_two_workers_share_the_same_counter():
    async def scenario():
        first = _limiter(3)
        second = _limiter(3)
        second.prefix = first.prefix  # dois processos no mesmo Redis
        try:
            decisions = [await first.check("203.0.113.9") for _ in range(3)]
            assert all(item.allowed and item.backend == "redis" for item in decisions)
            blocked = await second.check("203.0.113.9")
            assert blocked.allowed is False
            assert blocked.retry_after >= 1
        finally:
            await first.close()
            await second.close()

    asyncio.run(scenario())


@requires_redis
def test_retry_after_does_not_consume_quota():
    async def scenario():
        limiter = _limiter(2)
        try:
            assert (await limiter.check("198.51.100.7")).allowed is True
            assert await limiter.retry_after("198.51.100.7") >= 1
            assert (await limiter.check("198.51.100.7")).allowed is True
            assert (await limiter.check("198.51.100.7")).allowed is False
        finally:
            await limiter.close()

    asyncio.run(scenario())


@requires_redis
def test_redis_key_never_contains_the_raw_client_identifier():
    async def scenario():
        import redis.asyncio as redis_asyncio

        limiter = _limiter(5)
        client_id = "10.20.30.40"
        await limiter.check(client_id)
        client = redis_asyncio.from_url(REDIS_URL, decode_responses=True)
        try:
            keys = [key async for key in client.scan_iter(match=f"{limiter.prefix}*")]
            assert keys
            assert all(client_id not in key for key in keys)
        finally:
            await client.aclose()
            await limiter.close()

    asyncio.run(scenario())


@requires_redis
def test_window_expires_and_allows_again():
    async def scenario():
        limiter = _limiter(1, interval=1)
        try:
            assert (await limiter.check("192.0.2.55")).allowed is True
            assert (await limiter.check("192.0.2.55")).allowed is False
            await asyncio.sleep(1.2)
            assert (await limiter.check("192.0.2.55")).allowed is True
        finally:
            await limiter.close()

    asyncio.run(scenario())


def test_unreachable_redis_falls_back_to_local_and_reports_degraded():
    async def scenario():
        limiter = DistributedRateLimiter(
            scope="test",
            limit=2,
            interval=60,
            backend="redis",
            redis_url="redis://127.0.0.1:6390/0",
            timeout=0.05,
        )
        try:
            decision = await limiter.check("172.16.0.1")
            assert decision.allowed is True
            assert decision.backend == "local"
            assert decision.degraded is True
            health = limiter.health()
            assert health["degraded"] is True
            assert health["distributed"] is False
        finally:
            await limiter.close()

    asyncio.run(scenario())


@requires_redis
def test_middleware_returns_429_with_shared_counter(monkeypatch, tmp_path):
    settings = make_settings(
        API_RATE_LIMIT_BY_IP=2,
        API_RATE_LIMIT_BY_USER=100,
        RATE_LIMIT_BACKEND="redis",
        RATE_LIMIT_REDIS_URL=REDIS_URL,
        RATE_LIMIT_KEY_PREFIX=f"zia:test:rl:mw:{uuid.uuid4().hex[:8]}",
    )
    factory = sqlite_factory_file(str(tmp_path / "rl.db"))
    app = make_test_app(settings, factory, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 200
        assert client.get("/metrics").status_code == 200
        blocked = client.get("/metrics")
        assert blocked.status_code == 429
        assert blocked.json()["scope"] == "ip"
        assert int(blocked.headers["Retry-After"]) >= 1


@requires_redis
def test_spoofed_forwarded_for_is_ignored_unless_proxy_is_trusted(monkeypatch, tmp_path):
    settings = make_settings(
        API_RATE_LIMIT_BY_IP=1,
        API_RATE_LIMIT_BY_USER=100,
        RATE_LIMIT_BACKEND="redis",
        RATE_LIMIT_REDIS_URL=REDIS_URL,
        RATE_LIMIT_TRUST_PROXY=False,
        RATE_LIMIT_KEY_PREFIX=f"zia:test:rl:proxy:{uuid.uuid4().hex[:8]}",
    )
    factory = sqlite_factory_file(str(tmp_path / "rl_proxy.db"))
    app = make_test_app(settings, factory, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/metrics").status_code == 200
        spoofed = client.get("/health", headers={"X-Forwarded-For": "1.2.3.4"})
        assert spoofed.status_code == 429
