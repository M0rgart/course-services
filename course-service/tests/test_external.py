import asyncio
from typing import Any
from uuid import uuid4

import httpx
import pytest

from src.application.ports import (
    ArtifactUploadCommand,
    ExternalOperationStatus,
    MaterialUploadCommand,
)
from src.core.config import (
    CircuitBreakerSettings,
    HttpClientSettings,
    RetrySettings,
)
from src.core.exceptions import (
    ExternalServiceError,
    ExternalServiceTimeoutError,
    ExternalServiceUnavailableError,
    InvalidExternalResponseError,
    WebhookVerificationError,
)
from src.infrastructure.http.artifacts import HttpArtifactsGateway
from src.infrastructure.http.client import ResilientHttpClient
from src.infrastructure.http.external_service import SimulatedSubmissionEvaluator
from src.infrastructure.http.materials import HttpMaterialsGateway
from src.infrastructure.http.signature import sign_webhook
from src.infrastructure.http.webhooks import HmacWebhookVerifier

pytestmark = pytest.mark.unit

BASE_URL = "https://integration.example.test"
SECRET = "s" * 40


def _settings(**overrides) -> HttpClientSettings:
    values: dict[str, Any] = {
        "timeout_seconds": 1.0,
        "max_concurrency": 5,
        "retry": RetrySettings(
            max_attempts=1,
            base_delay_seconds=0,
            max_delay_seconds=0,
            jitter_seconds=0,
        ),
        "circuit_breaker": CircuitBreakerSettings(
            failure_threshold=100,
            recovery_timeout_seconds=10,
            half_open_max_calls=1,
        ),
    }
    values.update(overrides)
    return HttpClientSettings(**values)


def _client(
    handler,
    settings: HttpClientSettings,
    *,
    sleep=None,
) -> ResilientHttpClient:
    async def _no_sleep(_delay: float) -> None:
        return None

    return ResilientHttpClient(
        settings,
        base_url=BASE_URL,
        transport=httpx.MockTransport(handler),
        sleep=sleep or _no_sleep,
    )


@pytest.mark.asyncio
async def test_simulated_evaluator_returns_mark() -> None:
    result = await SimulatedSubmissionEvaluator().evaluate_submission(uuid4(), uuid4(), 75.0)
    assert result.auto_score == 75.0


@pytest.mark.asyncio
async def test_retry_succeeds_after_transient_failures() -> None:
    attempts = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    settings = _settings(
        retry=RetrySettings(
            max_attempts=3,
            base_delay_seconds=0,
            max_delay_seconds=0,
            jitter_seconds=0,
        )
    )
    client = _client(handler, settings)
    try:
        response = await client.get("/")
    finally:
        await client.aclose()
    assert response.status_code == 200
    assert attempts == 3


@pytest.mark.asyncio
async def test_timeout_is_mapped_to_domain_error() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    client = _client(handler, _settings(timeout_seconds=0.01))
    try:
        with pytest.raises(ExternalServiceTimeoutError):
            await client.get("/")
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_failures() -> None:
    attempts = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(500)

    settings = _settings(
        retry=RetrySettings(
            max_attempts=2,
            base_delay_seconds=0,
            max_delay_seconds=0,
            jitter_seconds=0,
        ),
        circuit_breaker=CircuitBreakerSettings(
            failure_threshold=2,
            recovery_timeout_seconds=10,
            half_open_max_calls=1,
        ),
    )
    client = _client(handler, settings)
    try:
        with pytest.raises(ExternalServiceError):
            await client.get("/")
        assert attempts == 2
        with pytest.raises(ExternalServiceUnavailableError):
            await client.get("/")
        assert attempts == 2
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_bulkhead_limits_concurrent_requests() -> None:
    active = 0
    maximum_active = 0

    async def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal active, maximum_active
        active += 1
        maximum_active = max(maximum_active, active)
        await asyncio.sleep(0.02)
        active -= 1
        return httpx.Response(200, json={"ok": True})

    client = _client(handler, _settings(max_concurrency=2))
    try:
        await asyncio.gather(*(client.get("/") for _ in range(6)))
    finally:
        await client.aclose()
    assert maximum_active == 2


@pytest.mark.asyncio
async def test_materials_gateway_transforms_request_and_response() -> None:
    captured: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(202, json={"operation_id": "materials-op-1"})

    client = _client(handler, _settings())
    command = MaterialUploadCommand(
        job_id=uuid4(),
        assignment_id=uuid4(),
        source_url="https://files.example.test/material.pdf",
        content_type="application/pdf",
        checksum="a" * 64,
    )
    try:
        operation = await HttpMaterialsGateway(client).submit(command)
    finally:
        await client.aclose()
    assert operation.external_id == "materials-op-1"
    assert operation.status is ExternalOperationStatus.PROCESSING
    request = captured[0]
    assert request.url.path == "/materials"
    payload = request.content.decode()
    assert str(command.job_id) in payload
    assert str(command.assignment_id) in payload
    assert "material.pdf" in payload


@pytest.mark.asyncio
async def test_artifacts_gateway_transforms_request_and_response() -> None:
    captured: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(202, json={"operation_id": "artifacts-op-1"})

    client = _client(handler, _settings())
    command = ArtifactUploadCommand(
        job_id=uuid4(),
        submission_id=uuid4(),
        student_id=uuid4(),
        source_url="https://files.example.test/solution.zip",
        content_type="application/zip",
        checksum="b" * 64,
    )
    try:
        operation = await HttpArtifactsGateway(client).submit(command)
    finally:
        await client.aclose()
    assert operation.external_id == "artifacts-op-1"
    request = captured[0]
    assert request.url.path == "/artifacts"
    payload = request.content.decode()
    assert str(command.submission_id) in payload
    assert str(command.student_id) in payload
    assert "solution.zip" in payload


@pytest.mark.asyncio
async def test_gateway_status_maps_external_status() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "stored",
                "url": "https://storage.example.test/material.pdf",
            },
        )

    client = _client(handler, _settings())
    try:
        operation = await HttpMaterialsGateway(client).get_status("materials-op-1")
    finally:
        await client.aclose()
    assert operation.status is ExternalOperationStatus.STORED
    assert operation.url == "https://storage.example.test/material.pdf"


@pytest.mark.asyncio
async def test_invalid_external_response_is_rejected() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"")

    client = _client(handler, _settings())
    try:
        with pytest.raises(InvalidExternalResponseError):
            await HttpMaterialsGateway(client).get_status("materials-op-1")
    finally:
        await client.aclose()


def test_webhook_signature_roundtrip() -> None:
    now = 1_700_000_000
    event_id = uuid4()
    body = b'{"event_type":"material.stored","data":{}}'
    headers = {
        "X-Webhook-Id": str(event_id),
        "X-Webhook-Timestamp": str(now),
        "X-Webhook-Signature": sign_webhook(SECRET, now, body),
    }
    verifier = HmacWebhookVerifier(SECRET, tolerance_seconds=300, clock=lambda: now)
    verified = verifier.verify(body, headers)
    assert verified.event_id == event_id
    assert verified.timestamp == now


def test_webhook_signature_rejects_tampering_and_expired_timestamps() -> None:
    now = 1_700_000_000
    body = b'{"event_type":"material.stored","data":{}}'
    headers = {
        "X-Webhook-Id": str(uuid4()),
        "X-Webhook-Timestamp": str(now),
        "X-Webhook-Signature": sign_webhook(SECRET, now, body),
    }
    verifier = HmacWebhookVerifier(SECRET, tolerance_seconds=300, clock=lambda: now)
    with pytest.raises(WebhookVerificationError):
        verifier.verify(body + b" ", headers)
    expired = HmacWebhookVerifier(SECRET, tolerance_seconds=300, clock=lambda: now + 301)
    with pytest.raises(WebhookVerificationError):
        expired.verify(body, headers)
    with pytest.raises(WebhookVerificationError):
        verifier.verify(body, {"X-Webhook-Id": str(uuid4())})
