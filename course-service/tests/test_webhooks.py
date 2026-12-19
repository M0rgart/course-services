import json
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.application.ports import (
    ArtifactUploadCommand,
    ExternalOperation,
    ExternalOperationStatus,
    MaterialUploadCommand,
)
from src.application.reconciliation import reconcile_pending_jobs
from src.core.config import Settings
from src.core.db import Base
from src.core.models import (
    Assignment,
    Course,
    IntegrationJob,
    IntegrationJobStatus,
    IntegrationService,
)
from src.infrastructure.http.signature import sign_webhook
from src.infrastructure.unit_of_work import SqlAlchemyUnitOfWorkFactory

pytestmark = pytest.mark.api


def _auth(token_factory, role: str, user_id: UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {token_factory(role, user_id)}"}


def _create_assignment(app_client: TestClient, token_factory) -> tuple[str, dict[str, str]]:
    teacher_id = uuid4()
    admin = _auth(token_factory, "admin", uuid4())
    teacher = _auth(token_factory, "teacher", teacher_id)
    course = app_client.post(
        "/api/v1/courses",
        json={
            "title": "A sufficiently long course title",
            "description": "A description long enough to meet the sixty-four character course minimum.",
            "teacher_id": str(teacher_id),
        },
        headers={**admin, "Idempotency-Key": str(uuid4())},
    ).json()
    assignment = app_client.post(
        "/api/v1/assignments",
        json={
            "title": "Assignment one",
            "course_id": course["id"],
            "submit_limit": 3,
            "date_start": date.today().isoformat(),
            "date_end": (date.today() + timedelta(days=7)).isoformat(),
        },
        headers={**teacher, "Idempotency-Key": str(uuid4())},
    ).json()
    return assignment["id"], teacher


def _create_submission(
    app_client: TestClient, token_factory
) -> tuple[str, dict[str, str], dict[str, str]]:
    assignment_id, teacher = _create_assignment(app_client, token_factory)
    admin = _auth(token_factory, "admin", uuid4())
    student_id = uuid4()
    student = _auth(token_factory, "student", student_id)
    course_id = app_client.get(f"/api/v1/assignments/{assignment_id}", headers=teacher).json()[
        "course_id"
    ]
    app_client.post(
        f"/api/v1/courses/{course_id}/students/{student_id}",
        headers={**admin, "Idempotency-Key": str(uuid4())},
    )
    submission = app_client.post(
        "/api/v1/submissions",
        json={"assignment_id": assignment_id},
        headers={**student, "Idempotency-Key": str(uuid4())},
    ).json()
    return submission["id"], student, teacher


def _send_webhook(
    app_client: TestClient,
    secret: str,
    path: str,
    body: dict[str, Any],
    *,
    event_id: UUID | None = None,
    timestamp: int | None = None,
    signature: str | None = None,
):
    raw_body = json.dumps(body, separators=(",", ":")).encode()
    event_id = event_id or uuid4()
    timestamp = int(time.time()) if timestamp is None else timestamp
    headers = {
        "Content-Type": "application/json",
        "X-Webhook-Id": str(event_id),
        "X-Webhook-Timestamp": str(timestamp),
        "X-Webhook-Signature": signature or sign_webhook(secret, timestamp, raw_body),
    }
    return app_client.post(path, content=raw_body, headers=headers)


def test_material_upload_and_materials_webhook(
    app_client: TestClient, token_factory, settings: Settings
) -> None:
    assignment_id, teacher = _create_assignment(app_client, token_factory)
    upload = app_client.post(
        f"/api/v1/assignments/{assignment_id}/materials",
        json={
            "source_url": "https://files.example.test/material.pdf",
            "content_type": "application/pdf",
        },
        headers={**teacher, "Idempotency-Key": str(uuid4())},
    )
    assert upload.status_code == 202
    job = upload.json()
    job_id = job["job_id"]
    assert job["status"] == "PROCESSING"

    pending = app_client.get(
        f"/api/v1/assignments/{assignment_id}/materials/{job_id}", headers=teacher
    )
    assert pending.status_code == 200
    assert pending.json()["status"] == "PROCESSING"

    response = _send_webhook(
        app_client,
        settings.materials.webhook_secret,
        "/api/v1/webhooks/materials",
        {
            "event_type": "material.stored",
            "data": {
                "job_id": job_id,
                "operation_id": job["external_id"],
                "url": "https://storage.example.test/material.pdf",
                "error": None,
            },
        },
    )
    assert response.status_code == 202
    assert response.json()["status"] == "processed"

    completed = app_client.get(
        f"/api/v1/assignments/{assignment_id}/materials/{job_id}", headers=teacher
    )
    assert completed.json()["status"] == "COMPLETED"
    assignment = app_client.get(f"/api/v1/assignments/{assignment_id}", headers=teacher)
    assert assignment.json()["materials_url"] == "https://storage.example.test/material.pdf"


def test_artifact_upload_and_artifacts_webhook(
    app_client: TestClient, token_factory, settings: Settings
) -> None:
    submission_id, student, teacher = _create_submission(app_client, token_factory)
    upload = app_client.post(
        f"/api/v1/submissions/{submission_id}/artifacts",
        json={
            "source_url": "https://files.example.test/solution.zip",
            "content_type": "application/zip",
        },
        headers={**student, "Idempotency-Key": str(uuid4())},
    )
    assert upload.status_code == 202
    job = upload.json()

    response = _send_webhook(
        app_client,
        settings.artifacts.webhook_secret,
        "/api/v1/webhooks/artifacts",
        {
            "event_type": "artifact.stored",
            "data": {
                "job_id": job["job_id"],
                "operation_id": job["external_id"],
                "url": "https://storage.example.test/solution.zip",
                "error": None,
            },
        },
    )
    assert response.status_code == 202
    assert response.json()["status"] == "processed"

    completed = app_client.get(
        f"/api/v1/submissions/{submission_id}/artifacts/{job['job_id']}",
        headers=teacher,
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "COMPLETED"
    submission = app_client.get(f"/api/v1/submissions/{submission_id}", headers=teacher)
    assert submission.json()["artifacts_url"] == "https://storage.example.test/solution.zip"


def test_duplicate_material_webhook_is_idempotent(
    app_client: TestClient, token_factory, settings: Settings
) -> None:
    assignment_id, teacher = _create_assignment(app_client, token_factory)
    upload = app_client.post(
        f"/api/v1/assignments/{assignment_id}/materials",
        json={"source_url": "https://files.example.test/material.pdf"},
        headers={**teacher, "Idempotency-Key": str(uuid4())},
    ).json()
    event_id = uuid4()
    body = {
        "event_type": "material.stored",
        "data": {
            "job_id": upload["job_id"],
            "url": "https://storage.example.test/material.pdf",
        },
    }
    first = _send_webhook(
        app_client,
        settings.materials.webhook_secret,
        "/api/v1/webhooks/materials",
        body,
        event_id=event_id,
    )
    second = _send_webhook(
        app_client,
        settings.materials.webhook_secret,
        "/api/v1/webhooks/materials",
        body,
        event_id=event_id,
    )
    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"


def test_webhooks_use_separate_secrets(
    app_client: TestClient, token_factory, settings: Settings
) -> None:
    submission_id, _student, _teacher = _create_submission(app_client, token_factory)
    response = _send_webhook(
        app_client,
        settings.materials.webhook_secret,
        "/api/v1/webhooks/artifacts",
        {
            "event_type": "artifact.stored",
            "data": {
                "job_id": str(uuid4()),
                "url": "https://storage.example.test/solution.zip",
            },
        },
    )
    assert submission_id
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "WEBHOOK_VERIFICATION_FAILED"


def test_webhook_rejects_expired_timestamp(
    app_client: TestClient, token_factory, settings: Settings
) -> None:
    assignment_id, teacher = _create_assignment(app_client, token_factory)
    upload = app_client.post(
        f"/api/v1/assignments/{assignment_id}/materials",
        json={"source_url": "https://files.example.test/material.pdf"},
        headers={**teacher, "Idempotency-Key": str(uuid4())},
    ).json()
    response = _send_webhook(
        app_client,
        settings.materials.webhook_secret,
        "/api/v1/webhooks/materials",
        {
            "event_type": "material.stored",
            "data": {
                "job_id": upload["job_id"],
                "url": "https://storage.example.test/material.pdf",
            },
        },
        timestamp=int(time.time()) - 1000,
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "WEBHOOK_VERIFICATION_FAILED"


def test_unknown_material_event_is_accepted(app_client: TestClient, settings: Settings) -> None:
    response = _send_webhook(
        app_client,
        settings.materials.webhook_secret,
        "/api/v1/webhooks/materials",
        {"event_type": "unrelated.event", "data": {"key": "value"}},
    )
    assert response.status_code == 202
    assert response.json()["status"] == "accepted"


class FakeMaterialsGateway:
    async def submit(self, command: MaterialUploadCommand) -> ExternalOperation:
        return ExternalOperation(
            external_id="materials-op",
            status=ExternalOperationStatus.PROCESSING,
        )

    async def get_status(self, external_id: str) -> ExternalOperation:
        return ExternalOperation(
            external_id=external_id,
            status=ExternalOperationStatus.STORED,
            url="https://storage.example.test/reconciled-material.pdf",
        )


class FakeArtifactsGateway:
    async def submit(self, command: ArtifactUploadCommand) -> ExternalOperation:
        return ExternalOperation(
            external_id="artifacts-op",
            status=ExternalOperationStatus.PROCESSING,
        )

    async def get_status(self, external_id: str) -> ExternalOperation:
        return ExternalOperation(
            external_id=external_id,
            status=ExternalOperationStatus.PROCESSING,
        )


@pytest.mark.asyncio
async def test_reconciliation_completes_lost_material_webhook(tmp_path) -> None:
    database_path = (tmp_path / "reconcile.db").as_posix()
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
    factory = SqlAlchemyUnitOfWorkFactory(async_sessionmaker(engine, expire_on_commit=False))
    assignment_id = uuid4()
    job_id = uuid4()
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory.create() as unit_of_work:
            course = Course(id=uuid4(), title="Reconciliation course", teacher_id=uuid4())
            unit_of_work.repository.add(course)
            await unit_of_work.repository.flush()
            assignment = Assignment(
                id=assignment_id,
                title="Reconciliation assignment",
                course_id=course.id,
                submit_limit=3,
                date_start=date.today(),
                date_end=date.today() + timedelta(days=7),
            )
            unit_of_work.repository.add(assignment)
            job = IntegrationJob(
                id=job_id,
                service=IntegrationService.MATERIALS,
                status=IntegrationJobStatus.PROCESSING,
                entity_id=assignment_id,
                external_id="materials-op",
                payload_json="{}",
                created_at=datetime.now(tz=UTC) - timedelta(minutes=5),
                updated_at=datetime.now(tz=UTC) - timedelta(minutes=5),
            )
            unit_of_work.jobs.add(job)

        async with factory.create() as unit_of_work:
            updated = await reconcile_pending_jobs(
                unit_of_work,
                FakeMaterialsGateway(),
                FakeArtifactsGateway(),
                materials_after_seconds=0,
                artifacts_after_seconds=0,
            )
        assert updated == 1
        async with factory.create() as unit_of_work:
            reconciled = await unit_of_work.jobs.get(job_id)
            assert reconciled is not None
            assert reconciled.status is IntegrationJobStatus.COMPLETED
            reconciled_assignment = await unit_of_work.repository.get(Assignment, assignment_id)
            assert reconciled_assignment is not None
            assert (
                reconciled_assignment.materials_url
                == "https://storage.example.test/reconciled-material.pdf"
            )
    finally:
        await engine.dispose()
