import asyncio
from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis import Redis as SyncRedis
from redis.asyncio import Redis
from testcontainers.redis import RedisContainer

from src.core.config import Settings
from src.infrastructure.cache import RedisCache
from src.web.app import create_app
from src.web.lifespans import lifespan_app


@pytest.fixture(scope="module")
def redis_url() -> Iterator[str]:
    with RedisContainer("redis:7-alpine") as container:
        yield f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_redis_cache_and_shared_rate_limit(redis_url: str) -> None:
    client = Redis.from_url(redis_url, decode_responses=True)
    cache = RedisCache(client)
    try:
        await cache.set_json("courses:list:student", {"data": []}, ttl_seconds=30)
        assert await cache.get_json("courses:list:student") == {"data": []}

        await cache.invalidate_courses()
        assert await cache.get_json("courses:list:student") is None

        allowed, ttl = await cache.allow_request("rate-limit:test", limit=2, window_seconds=60)
        assert allowed
        assert ttl > 0
        assert (await cache.allow_request("rate-limit:test", limit=2, window_seconds=60))[0]
        allowed, retry_after = await cache.allow_request(
            "rate-limit:test", limit=2, window_seconds=60
        )
        assert not allowed
        assert retry_after > 0
    finally:
        await client.aclose()


@pytest.mark.integration
def test_api_uses_and_invalidates_redis_course_cache(
    redis_url: str, settings: Settings, token_factory
) -> None:
    from src.web.routers import all_routers

    settings.redis.url = redis_url
    settings.redis.rate_limit_requests = 100
    app = create_app(settings, all_routers, user_lifespan=lifespan_app)
    admin_id = uuid4()
    headers = {
        "Authorization": f"Bearer {token_factory('admin', admin_id)}",
        "Idempotency-Key": str(uuid4()),
    }
    cache_client = SyncRedis.from_url(redis_url, decode_responses=True)
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/courses", headers=headers)
            assert response.status_code == 200
            assert list(cache_client.scan_iter(match="courses:list:*"))

            created = client.post(
                "/api/v1/courses",
                headers=headers,
                json={
                    "title": "Cache invalidation demonstration course",
                    "description": "A sufficiently detailed course description used for Redis cache testing.",
                    "teacher_id": str(uuid4()),
                },
            )
            assert created.status_code == 201
            assert list(cache_client.scan_iter(match="courses:list:*")) == []

            refreshed = client.get("/api/v1/courses", headers=headers)
            assert refreshed.status_code == 200
            assert refreshed.json()["pagination"]["total"] == 1
    finally:
        cache_client.close()


@pytest.mark.integration
def test_api_enforces_redis_rate_limit(redis_url: str, settings: Settings, token_factory) -> None:
    from src.web.routers import all_routers

    isolated_redis_url = redis_url.rsplit("/", maxsplit=1)[0] + "/5"
    asyncio.run(_flush_redis(isolated_redis_url))
    settings.redis.url = isolated_redis_url
    settings.redis.rate_limit_requests = 1
    app = create_app(settings, all_routers, user_lifespan=lifespan_app)
    headers = {"Authorization": f"Bearer {token_factory('admin', uuid4())}"}

    with TestClient(app) as client:
        assert client.get("/api/v1/courses", headers=headers).status_code == 200
        limited = client.get("/api/v1/courses", headers=headers)

    assert limited.status_code == 429
    assert limited.headers["retry-after"]


async def _flush_redis(redis_url: str) -> None:
    client = Redis.from_url(redis_url, decode_responses=True)
    try:
        await client.flushdb()
    finally:
        await client.aclose()
