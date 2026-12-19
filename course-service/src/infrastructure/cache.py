from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any, Protocol, cast

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


class RedisCommands(Protocol):
    async def get(self, name: str) -> str | None: ...

    async def set(self, name: str, value: str, ex: int) -> Any: ...

    async def scan_iter(self, match: str) -> AsyncIterator[str]: ...

    async def delete(self, *names: str) -> Any: ...

    async def incr(self, name: str) -> int: ...

    async def eval(self, script: str, numkeys: int, *keys_and_args: str | int) -> Any: ...


class RedisCache:
    def __init__(self, client: RedisCommands) -> None:
        self._client = client

    @classmethod
    def from_url(cls, url: str) -> tuple[RedisCache, Redis]:
        client = Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)
        return cls(client), client

    async def get_json(self, key: str) -> Any | None:
        try:
            value = await self._client.get(key)
            return json.loads(value) if value is not None else None
        except (RedisError, json.JSONDecodeError, TypeError):
            logger.warning("Redis cache read failed for key %s", key, exc_info=True)
            return None

    async def set_json(self, key: str, value: Any, ttl_seconds: int) -> None:
        try:
            await self._client.set(key, json.dumps(value, separators=(",", ":")), ex=ttl_seconds)
        except RedisError:
            logger.warning("Redis cache write failed for key %s", key, exc_info=True)

    async def course_version(self) -> int:
        try:
            value = await self._client.get("courses:version")
            return int(value) if value is not None else 0
        except (RedisError, ValueError, TypeError):
            logger.warning("Redis course cache version read failed", exc_info=True)
            return 0

    async def invalidate_courses(self) -> None:
        try:
            await self._client.incr("courses:version")
            keys = [
                key
                async for key in cast(
                    AsyncIterator[str], self._client.scan_iter(match="courses:list:*")
                )
            ]
            if keys:
                await self._client.delete(*keys)
        except RedisError:
            logger.warning("Redis course cache invalidation failed", exc_info=True)

    async def allow_request(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        script = """
        local count = redis.call('INCR', KEYS[1])
        if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
        local ttl = redis.call('TTL', KEYS[1])
        return {count, ttl}
        """
        try:
            count, ttl = await self._client.eval(script, 1, key, window_seconds)
            return int(count) <= limit, max(int(ttl), 0)
        except RedisError:
            logger.warning("Redis rate-limit check failed; allowing request", exc_info=True)
            return True, 0


async def close_redis(client: Redis | None) -> None:
    if client is not None:
        await client.aclose()
