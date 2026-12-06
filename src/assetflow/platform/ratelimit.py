"""Redis sliding-window-counter rate limiter; one atomic Lua call per hit, server-side clock."""

from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

_SCRIPT = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local bucket = math.floor(now / window)
local cur_key = KEYS[1] .. ':' .. bucket
local prev_key = KEYS[1] .. ':' .. (bucket - 1)
local cur = tonumber(redis.call('GET', cur_key) or '0')
local prev = tonumber(redis.call('GET', prev_key) or '0')
local elapsed = (now % window) / window
local estimated = prev * (1 - elapsed) + cur
local reset_ms = window - (now % window)
if estimated + 1 > limit then
  return {0, 0, reset_ms}
end
redis.call('INCR', cur_key)
redis.call('PEXPIRE', cur_key, window * 2)
return {1, math.max(0, math.floor(limit - estimated - 1)), reset_ms}
"""


class RateLimiterUnavailableError(RuntimeError):
    """Redis could not be reached; callers decide whether to fail open or closed."""


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_s: int  # also the Retry-After value when rejected


class RateLimiter:
    def __init__(self, redis: Redis, *, prefix: str = "af:rl") -> None:
        self._script = redis.register_script(_SCRIPT)
        self._prefix = prefix

    async def hit(self, key: str, *, limit: int, window_s: int) -> RateLimitResult:
        try:
            allowed, remaining, reset_ms = await self._script(
                keys=[f"{self._prefix}:{key}"], args=[window_s * 1000, limit]
            )
        except RedisError as exc:
            raise RateLimiterUnavailableError from exc
        return RateLimitResult(
            allowed=bool(allowed),
            limit=limit,
            remaining=int(remaining),
            reset_s=max(1, -(-int(reset_ms) // 1000)),
        )
