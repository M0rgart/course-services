import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

import httpx

from src.core.config import CircuitBreakerSettings, HttpClientSettings
from src.core.exceptions import (
    ExternalServiceError,
    ExternalServiceTimeoutError,
    ExternalServiceUnavailableError,
)

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
DEFAULT_EXPECTED_STATUSES = frozenset({200, 201, 202, 204})


class CircuitState(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(
        self,
        settings: CircuitBreakerSettings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._clock = clock
        self._state = CircuitState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._half_open_calls = 0
        self._lock = asyncio.Lock()

    @property
    def state(self) -> CircuitState:
        return self._state

    async def before_request(self) -> None:
        async with self._lock:
            if self._state is CircuitState.OPEN:
                elapsed = self._clock() - self._opened_at
                if elapsed < self._settings.recovery_timeout_seconds:
                    raise ExternalServiceUnavailableError()
                self._state = CircuitState.HALF_OPEN
                self._half_open_calls = 0
            if self._state is CircuitState.HALF_OPEN:
                if self._half_open_calls >= self._settings.half_open_max_calls:
                    raise ExternalServiceUnavailableError()
                self._half_open_calls += 1

    async def record_success(self) -> None:
        async with self._lock:
            self._state = CircuitState.CLOSED
            self._failures = 0
            self._half_open_calls = 0

    async def record_failure(self) -> None:
        async with self._lock:
            self._failures += 1
            if (
                self._state is CircuitState.HALF_OPEN
                or self._failures >= self._settings.failure_threshold
            ):
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._half_open_calls = 0


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int
    base_delay_seconds: float
    max_delay_seconds: float
    jitter_seconds: float

    def delay(self, attempt: int) -> float:
        backoff = float(
            min(
                self.max_delay_seconds,
                self.base_delay_seconds * (2 ** (attempt - 1)),
            )
        )
        jitter = self.jitter_seconds * float(secrets.randbelow(1000)) / 1000.0
        return backoff + jitter


class ResilientHttpClient:
    def __init__(
        self,
        settings: HttpClientSettings,
        *,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=base_url or "",
            timeout=httpx.Timeout(settings.timeout_seconds),
            transport=transport,
        )
        self._timeout_seconds = settings.timeout_seconds
        self._retry = RetryPolicy(
            max_attempts=settings.retry.max_attempts,
            base_delay_seconds=settings.retry.base_delay_seconds,
            max_delay_seconds=settings.retry.max_delay_seconds,
            jitter_seconds=settings.retry.jitter_seconds,
        )
        self._breaker = CircuitBreaker(settings.circuit_breaker, clock)
        self._bulkhead = asyncio.Semaphore(settings.max_concurrency)
        self._sleep = sleep

    async def get(
        self,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        expected_statuses: frozenset[int] = DEFAULT_EXPECTED_STATUSES,
    ) -> httpx.Response:
        return await self._request(
            "GET",
            path,
            headers=headers,
            expected_statuses=expected_statuses,
        )

    async def post_json(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        headers: Mapping[str, str] | None = None,
        expected_statuses: frozenset[int] = DEFAULT_EXPECTED_STATUSES,
    ) -> httpx.Response:
        return await self._request(
            "POST",
            path,
            json=payload,
            headers=headers,
            expected_statuses=expected_statuses,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
        expected_statuses: frozenset[int],
    ) -> httpx.Response:
        async with self._bulkhead:
            last_error: ExternalServiceError | None = None
            for attempt in range(1, self._retry.max_attempts + 1):
                await self._breaker.before_request()
                try:
                    response = await self._client.request(
                        method,
                        path,
                        json=json,
                        headers=headers,
                        timeout=self._timeout_seconds,
                    )
                except httpx.TimeoutException:
                    await self._breaker.record_failure()
                    last_error = ExternalServiceTimeoutError()
                except httpx.HTTPError:
                    await self._breaker.record_failure()
                    last_error = ExternalServiceError()
                else:
                    if response.status_code in expected_statuses:
                        await self._breaker.record_success()
                        return response
                    if response.status_code in RETRYABLE_STATUS_CODES:
                        await self._breaker.record_failure()
                        last_error = ExternalServiceError(
                            f"Внешний сервис вернул {response.status_code}"
                        )
                    else:
                        await self._breaker.record_failure()
                        raise ExternalServiceError(f"Внешний сервис вернул {response.status_code}")
                if attempt < self._retry.max_attempts:
                    delay = self._retry.delay(attempt)
                    logger.warning(
                        "External request %s failed (attempt %s/%s), retry in %.2fs",
                        path,
                        attempt,
                        self._retry.max_attempts,
                        delay,
                    )
                    await self._sleep(delay)
            if last_error is not None:
                raise last_error
            raise ExternalServiceError()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
