"""Redis cache-aside for report bodies (ADR-0007): version-stamped keys, single flight, fail open.

Correctness rests on three rules:
- The cache key carries a per-tenant *epoch*. Any successful write through the API bumps it, so old
  entries become unreachable at once instead of waiting for their TTL.
- A reader fetches the epoch *before* it queries the database, so a slow read that races a write
  stores its result under the old epoch, where nobody looks any more.
- Redis being slow or down never fails a request: the cache is skipped and the database answers.
"""

import asyncio
import contextlib
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from assetflow.platform.metrics import METRICS
from assetflow.platform.principal import Principal

log = structlog.get_logger()

_SCHEMA = "v1"  # bump when the cached body format changes
_EPOCH_TTL_S = 7 * 24 * 3600
_LOCK_MS = 5_000
_WAIT_S = 1.0
_POLL_S = 0.05
_RELEASE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) else return 0 end"
)
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class ReportCache:
    def __init__(self, redis: Redis, *, ttl_s: int, op_timeout_s: float = 0.25) -> None:
        self._redis = redis
        self._ttl = ttl_s
        self._timeout = op_timeout_s

    @property
    def enabled(self) -> bool:
        return self._ttl > 0

    async def _op[T](self, call: Awaitable[T]) -> T:
        async with asyncio.timeout(self._timeout):
            return await call

    @staticmethod
    def _epoch_key(tenant: UUID) -> str:
        return f"af:{tenant}:rpt:epoch"

    async def _epoch(self, tenant: UUID) -> str:
        key = self._epoch_key(tenant)
        value = await self._op(self._redis.get(key))
        if value is None:
            # Start from a unique number so an evicted epoch can never repeat an old one.
            await self._op(self._redis.set(key, time.time_ns(), nx=True, ex=_EPOCH_TTL_S))
            value = await self._op(self._redis.get(key))
        return str(value)

    async def bump(self, tenant: UUID) -> None:
        """Make every cached report of this tenant unreachable. Never raises."""
        if not self.enabled:
            return
        key = self._epoch_key(tenant)
        try:
            await self._op(self._redis.incr(key))
            await self._op(self._redis.expire(key, _EPOCH_TTL_S))
        except (RedisError, TimeoutError, OSError):
            METRICS.report_cache.labels("bump_error").inc()
            log.warning("report_cache_bump_failed", tenant_id=str(tenant))

    async def get_or_compute(
        self,
        tenant: UUID,
        name: str,
        params: dict[str, Any],
        compute: Callable[[], Awaitable[bytes]],
    ) -> bytes:
        if not self.enabled:
            METRICS.report_cache.labels("bypass").inc()
            return await compute()
        digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:16]
        try:
            epoch = await self._epoch(tenant)
            key = f"af:{tenant}:rpt:{epoch}:{name}:{digest}:{_SCHEMA}"
            cached = await self._op(self._redis.get(key))
            if cached is not None:
                METRICS.report_cache.labels("hit").inc()
                return str(cached).encode()
        except (RedisError, TimeoutError, OSError):
            METRICS.report_cache.labels("error").inc()
            return await compute()
        return await self._fill(key, compute)

    async def _fill(self, key: str, compute: Callable[[], Awaitable[bytes]]) -> bytes:
        lock, token = f"{key}:lock", uuid4().hex
        try:
            won = await self._op(self._redis.set(lock, token, nx=True, px=_LOCK_MS))
        except (RedisError, TimeoutError, OSError):
            METRICS.report_cache.labels("error").inc()
            return await compute()
        if not won:  # someone else is computing: wait briefly for their result
            deadline = time.monotonic() + _WAIT_S
            while time.monotonic() < deadline:
                await asyncio.sleep(_POLL_S)
                try:
                    cached = await self._op(self._redis.get(key))
                except (RedisError, TimeoutError, OSError):
                    break
                if cached is not None:
                    METRICS.report_cache.labels("wait_hit").inc()
                    return str(cached).encode()
        METRICS.report_cache.labels("miss").inc()
        try:
            body = await compute()
            try:
                await self._op(self._redis.set(key, body.decode(), ex=self._ttl))
            except (RedisError, TimeoutError, OSError):
                METRICS.report_cache.labels("error").inc()
            return body
        finally:
            if won:
                with contextlib.suppress(RedisError, TimeoutError, OSError):  # lock expires anyway
                    await self._op(self._redis.eval(_RELEASE, 1, lock, token))


class ReportEpochMiddleware:
    """Bumps the tenant's report epoch before a successful write's response leaves the server."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in _WRITE_METHODS:
            await self.app(scope, receive, send)
            return

        async def bump_then_send(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] < 400:
                principal = scope.get("state", {}).get("principal")
                container = getattr(scope["app"].state, "container", None)
                if isinstance(principal, Principal) and container is not None:
                    await container.report_cache.bump(principal.tenant_id)
            await send(message)

        await self.app(scope, receive, bump_then_send)
