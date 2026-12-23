"""B4 — testes de `RedisCache` contra um Redis real (sem fakes).

Gated: só rodam com `ZIA_REDIS_TEST_URL` apontando para uma instância descartável
(ex.: `redis://127.0.0.1:6379/0`, criada por `scripts/sandbox/redis_local.sh`).
Sem a variável, os testes são explicitamente SKIPPED — a suíte padrão e o CI
continuam sem dependência de serviço externo.

Todas as chaves usam prefixo único por teste e são removidas ao final; o banco
não é esvaziado (`FLUSHDB` nunca é chamado).
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid

import pytest

from infra.redis_cache import RedisCache

REDIS_URL = os.getenv("ZIA_REDIS_TEST_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not REDIS_URL, reason="ZIA_REDIS_TEST_URL ausente (integração Redis real desativada)"
)


def _key(name: str) -> str:
    return f"zia:test:{name}:{uuid.uuid4().hex[:12]}"


async def _cleanup(cache: RedisCache, *keys: str) -> None:
    for key in keys:
        await cache.delete_state(key)


def test_real_redis_is_persistent_and_reports_backend():
    cache = RedisCache(REDIS_URL)
    health = cache.health()
    assert cache.is_persistent is True
    assert health["persistent"] is True
    assert health["backend"] == "redis"


def test_state_roundtrip_json_and_delete():
    cache = RedisCache(REDIS_URL)
    key = _key("state")

    async def run():
        await cache.set_state(key, {"symbol": "BTC/USDT", "qty": 0.001, "nested": {"ok": True}})
        assert await cache.get_state(key) == {"symbol": "BTC/USDT", "qty": 0.001, "nested": {"ok": True}}
        await cache.set_state(key, "texto-simples")
        assert await cache.get_state(key) == "texto-simples"
        await cache.delete_state(key)
        assert await cache.get_state(key) is None

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(cache, key))


def test_expire_removes_state_after_ttl():
    cache = RedisCache(REDIS_URL)
    key = _key("ttl")

    async def run():
        await cache.set_state(key, {"v": 1}, expire=1)
        assert await cache.get_state(key) == {"v": 1}
        await asyncio.sleep(1.3)
        assert await cache.get_state(key) is None

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(cache, key))


def test_lock_is_exclusive_across_two_clients():
    first, second = RedisCache(REDIS_URL), RedisCache(REDIS_URL)
    key = _key("lock")

    async def run():
        token = await first.try_acquire_lock(key, ttl_seconds=5)
        assert token
        assert await second.try_acquire_lock(key, ttl_seconds=5) is None
        assert await first.release_lock(key, token) is True
        assert await second.try_acquire_lock(key, ttl_seconds=5)

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(first, key))


def test_lease_renewal_keeps_lock_alive_past_ttl():
    cache = RedisCache(REDIS_URL)
    key = _key("lease")

    async def run():
        lease = await cache.acquire_lock(key, ttl_seconds=2, renew_seconds=1)
        assert lease is not None
        try:
            await asyncio.sleep(3.2)
            # Sem renovação o lock teria expirado em 2s.
            assert await cache.try_acquire_lock(key, ttl_seconds=2) is None
        finally:
            await lease.release()
        assert await cache.try_acquire_lock(key, ttl_seconds=2) is not None

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(cache, key))


def test_release_is_idempotent_and_scoped_to_token():
    cache = RedisCache(REDIS_URL)
    key = _key("release")

    async def run():
        token = await cache.try_acquire_lock(key, ttl_seconds=10)
        assert token
        assert await cache.release_lock(key, "token-de-outro-dono") is False
        assert await cache.try_acquire_lock(key, ttl_seconds=10) is None  # lock intacto
        assert await cache.release_lock(key, token) is True
        assert await cache.release_lock(key, token) is False  # repetir não quebra

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(cache, key))


def test_stale_owner_cannot_release_lock_taken_by_new_owner():
    """Regressão do CAS atômico: TTL expira, outro dono assume, o antigo não apaga."""
    stale, fresh = RedisCache(REDIS_URL), RedisCache(REDIS_URL)
    key = _key("stale")

    async def run():
        old_token = await stale.try_acquire_lock(key, ttl_seconds=2)
        assert old_token
        await asyncio.sleep(2.3)
        new_token = await fresh.try_acquire_lock(key, ttl_seconds=10)
        assert new_token and new_token != old_token
        assert await stale.release_lock(key, old_token) is False
        assert await fresh.try_acquire_lock(key, ttl_seconds=10) is None  # lock do novo dono segue vivo
        assert await fresh.release_lock(key, new_token) is True

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(stale, key))


def test_renew_by_non_owner_fails_and_does_not_extend():
    cache = RedisCache(REDIS_URL)
    key = _key("renew")

    async def run():
        token = await cache.try_acquire_lock(key, ttl_seconds=2)
        assert token
        assert await cache.renew_lock(key, "token-invasor", ttl_seconds=30) is False
        await asyncio.sleep(2.2)
        assert await cache.get_state(key) is None  # TTL original preservado

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(cache, key))


def test_concurrent_acquire_has_single_winner():
    cache = RedisCache(REDIS_URL)
    key = _key("race")

    async def run():
        results = await asyncio.gather(*(cache.try_acquire_lock(key, ttl_seconds=5) for _ in range(8)))
        winners = [token for token in results if token]
        assert len(winners) == 1
        await cache.release_lock(key, winners[0])

    try:
        asyncio.run(run())
    finally:
        asyncio.run(_cleanup(cache, key))


def test_unreachable_redis_falls_back_to_memory_and_flags_it():
    cache = RedisCache("redis://127.0.0.1:6399/0")
    assert cache.is_persistent is False
    # B18: health inclui reachable (real PING); fallback de memória continua permitido aqui.
    assert cache.health() == {"persistent": False, "backend": "memory_fallback", "reachable": False}
    started = time.monotonic()

    async def run():
        await cache.set_state("zia:test:fallback", {"ok": True})
        assert await cache.get_state("zia:test:fallback") == {"ok": True}
        await cache.delete_state("zia:test:fallback")

    asyncio.run(run())
    assert time.monotonic() - started < 5


def test_release_and_renew_have_no_toctou_window():
    """Regressão B4: renovar/liberar não pode ler o dono em chamada separada.

    Com `GET` + `DEL`/`EXPIRE` existe uma janela em que o TTL expira e outro dono
    assume o lock; o `DEL` do dono antigo apagaria o lock do novo. A versão
    atômica usa um único `EVAL` (compare-and-swap no servidor), então nenhuma
    chamada `get` deve preceder a mutação.
    """
    cache = RedisCache(REDIS_URL)
    key = _key("toctou")
    calls: list[str] = []
    original = cache._call

    async def spy(method, *args, **kwargs):
        calls.append(method)
        return await original(method, *args, **kwargs)

    cache._call = spy  # type: ignore[method-assign]

    async def run():
        token = await cache.try_acquire_lock(key, ttl_seconds=5)
        assert token
        calls.clear()
        assert await cache.renew_lock(key, token, ttl_seconds=5) is True
        assert await cache.release_lock(key, token) is True

    try:
        asyncio.run(run())
    finally:
        cache._call = original  # type: ignore[method-assign]
        asyncio.run(_cleanup(cache, key))

    assert "get" not in calls, f"janela TOCTOU: release/renew usaram GET separado {calls}"
    assert "eval" in calls, f"esperado EVAL atômico, chamadas: {calls}"
