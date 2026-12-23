"""Rate limiting distribuído por IP/usuário (B4-RL).

Fecha o item B4-RL: antes o limitador era um dicionário em memória de cada
processo, então N workers da API multiplicavam o limite efetivo por N e um
reinício zerava a janela. Aqui o contador vive no Redis, compartilhado por
todos os processos, com uma janela fixa atômica (``INCR`` + ``PEXPIRE`` em um
único script Lua).

Regras de segurança:

- a chave do Redis é um SHA-256 truncado do cliente; IP/token em claro nunca é
  gravado no Redis nem aparece em logs;
- ``X-Forwarded-For`` só é aceito quando ``RATE_LIMIT_TRUST_PROXY=true``;
  caso contrário qualquer cliente forjaria o header e escaparia do limite;
- se o Redis falhar, o limitador cai para o contador local do processo e marca
  ``degraded=True`` no health — o serviço continua disponível, mas o limite
  volta a ser por processo (documentado, nunca silencioso);
- o backend é escolhido por ``RATE_LIMIT_BACKEND`` (``local`` ou ``redis``);
  em produção a validação de startup exige ``redis``.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from typing import Any

from security.rate_limiter import RateLimiter

logger = logging.getLogger(__name__)

_HIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('PTTL', KEYS[1])
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int
    backend: str
    scope: str
    degraded: bool = False


def _client_digest(client_id: str) -> str:
    return hashlib.sha256(str(client_id).encode("utf-8")).hexdigest()[:24]


class DistributedRateLimiter:
    """Janela fixa compartilhada por Redis, com fallback local controlado."""

    def __init__(
        self,
        *,
        scope: str,
        limit: int,
        interval: int,
        backend: str = "local",
        redis_url: str | None = None,
        prefix: str = "zia:rl",
        timeout: float = 0.25,
        local_limiter: RateLimiter | None = None,
    ) -> None:
        self.scope = str(scope)
        self.limit = max(1, int(limit))
        self.interval = max(1, int(interval))
        self.backend = "redis" if str(backend).lower() == "redis" else "local"
        self.redis_url = (redis_url or "").strip()
        self.prefix = prefix
        self.timeout = max(0.01, float(timeout))
        self._local = local_limiter or RateLimiter(self.limit, self.interval)
        self._redis: Any = None
        self._degraded = False
        self._last_error: str | None = None
        if self.backend == "redis" and not self.redis_url:
            logger.error("RATE_LIMIT_BACKEND=redis sem RATE_LIMIT_REDIS_URL; usando fallback local")
            self.backend = "local"
            self._degraded = True
            self._last_error = "redis_url_missing"

    # ------------------------------------------------------------ redis
    def _client(self) -> Any:
        if self._redis is None:
            import redis

            self._redis = redis.Redis.from_url(
                self.redis_url,
                socket_timeout=self.timeout,
                socket_connect_timeout=self.timeout,
                decode_responses=True,
            )
        return self._redis

    def _key(self, client_id: str) -> str:
        return f"{self.prefix}:{self.scope}:{_client_digest(client_id)}"

    async def _hit_redis(self, client_id: str) -> tuple[int, int]:
        client = self._client()
        current, ttl_ms = await asyncio.to_thread(
            client.eval, _HIT_SCRIPT, 1, self._key(client_id), int(self.interval * 1000)
        )
        ttl = max(0, int(int(ttl_ms) / 1000))
        return int(current), ttl

    async def _peek_ttl(self, client_id: str) -> int:
        """Lê o TTL restante sem incrementar o contador (não consome cota)."""
        ttl_ms = await asyncio.to_thread(self._client().pttl, self._key(client_id))
        return max(0, int(int(ttl_ms) / 1000)) if ttl_ms and ttl_ms > 0 else 0

    # ---------------------------------------------------------- public
    async def check(self, client_id: str) -> RateLimitDecision:
        if self.backend == "redis":
            try:
                current, ttl = await self._hit_redis(client_id)
                if self._degraded:
                    logger.warning("Rate limit Redis recuperado; fim do modo degradado")
                self._degraded = False
                self._last_error = None
                remaining = max(0, self.limit - current)
                allowed = current <= self.limit
                retry_after = ttl if not allowed else 0
                return RateLimitDecision(
                    allowed=allowed,
                    limit=self.limit,
                    remaining=remaining,
                    retry_after=max(1, retry_after) if not allowed else 0,
                    backend="redis",
                    scope=self.scope,
                )
            except Exception as exc:  # noqa: BLE001 - disponibilidade não pode cair
                self._degraded = True
                self._last_error = type(exc).__name__
                logger.warning(
                    "Rate limit Redis indisponível (%s); fallback local por processo",
                    type(exc).__name__,
                )
        allowed = await asyncio.to_thread(self._local.allow, client_id)
        return RateLimitDecision(
            allowed=allowed,
            limit=self.limit,
            remaining=max(0, self.limit - len(self._local.clients.get(str(client_id), []))),
            retry_after=0 if allowed else max(1, self._local.retry_after(client_id)),
            backend="local",
            scope=self.scope,
            degraded=self._degraded,
        )

    async def allow(self, client_id: str) -> bool:
        return (await self.check(client_id)).allowed

    async def retry_after(self, client_id: str) -> int:
        if self.backend == "redis" and not self._degraded:
            try:
                return max(1, await self._peek_ttl(client_id))
            except Exception:  # noqa: BLE001
                pass
        return max(1, self._local.retry_after(client_id))

    def health(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "scope": self.scope,
            "limit": self.limit,
            "interval": self.interval,
            "degraded": self._degraded,
            "last_error": self._last_error,
            "distributed": self.backend == "redis" and not self._degraded,
        }

    async def ping(self) -> bool:
        if self.backend != "redis":
            return True
        try:
            return bool(await asyncio.to_thread(self._client().ping))
        except Exception:  # noqa: BLE001
            return False

    async def close(self) -> None:
        if self._redis is not None:
            try:
                await asyncio.to_thread(self._redis.close)
            finally:
                self._redis = None


def build_rate_limiter(settings: Any, *, scope: str, limit: int, interval: int) -> DistributedRateLimiter:
    backend = str(getattr(settings, "RATE_LIMIT_BACKEND", "local")).lower()
    return DistributedRateLimiter(
        scope=scope,
        limit=limit,
        interval=interval,
        backend=backend,
        redis_url=str(getattr(settings, "RATE_LIMIT_REDIS_URL", "") or ""),
        timeout=float(getattr(settings, "RATE_LIMIT_REDIS_TIMEOUT_SECONDS", 0.25)),
        prefix=str(getattr(settings, "RATE_LIMIT_KEY_PREFIX", "zia:rl") or "zia:rl"),
    )
