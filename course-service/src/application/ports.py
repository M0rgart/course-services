from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol, Self, TypeVar
from uuid import UUID

from sqlalchemy.engine import Result
from sqlalchemy.sql import Executable

from src.core.models import Course, IntegrationJob, IntegrationService, OutboxEvent

EntityT = TypeVar("EntityT")


class Repository(Protocol):
    async def get(self, entity_type: type[EntityT], entity_id: Any) -> EntityT | None: ...

    async def execute(self, statement: Executable) -> Result[Any]: ...

    def add(self, entity: Any) -> None: ...

    async def delete(self, entity: Any) -> None: ...

    async def flush(self) -> None: ...

    async def claim_idempotency(self, key: str, payload_hash: str) -> bool: ...

    async def reserve_submission_attempt(
        self,
        assignment_id: UUID,
        student_id: UUID,
        initial_count: int,
        submit_limit: int,
    ) -> int | None: ...


@dataclass(frozen=True)
class OutboxMessage:
    id: UUID
    event_type: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class EvaluationResult:
    auto_score: float
    feedback: str | None = None


class SubmissionEvaluator(Protocol):
    async def evaluate_submission(
        self, submission_id: UUID, assignment_id: UUID, mark: float
    ) -> EvaluationResult: ...


@dataclass(frozen=True)
class VerifiedWebhook:
    event_id: UUID
    timestamp: int


class WebhookVerifier(Protocol):
    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> VerifiedWebhook: ...


class WebhookEventRepository(Protocol):
    async def claim(self, event_id: UUID, event_type: str, payload_hash: str) -> str | None: ...


class ExternalOperationStatus(StrEnum):
    PROCESSING = "processing"
    STORED = "stored"
    FAILED = "failed"


@dataclass(frozen=True)
class ExternalOperation:
    external_id: str
    status: ExternalOperationStatus
    url: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class MaterialUploadCommand:
    job_id: UUID
    assignment_id: UUID
    source_url: str
    content_type: str | None = None
    checksum: str | None = None


@dataclass(frozen=True)
class ArtifactUploadCommand:
    job_id: UUID
    submission_id: UUID
    student_id: UUID
    source_url: str
    content_type: str | None = None
    checksum: str | None = None


class MaterialsGateway(Protocol):
    async def submit(self, command: MaterialUploadCommand) -> ExternalOperation: ...

    async def get_status(self, external_id: str) -> ExternalOperation: ...


class ArtifactsGateway(Protocol):
    async def submit(self, command: ArtifactUploadCommand) -> ExternalOperation: ...

    async def get_status(self, external_id: str) -> ExternalOperation: ...


class IntegrationJobRepository(Protocol):
    def add(self, job: IntegrationJob) -> None: ...

    async def get(self, job_id: UUID) -> IntegrationJob | None: ...

    async def list_stale(
        self,
        service: IntegrationService,
        older_than: datetime,
        limit: int,
    ) -> list[IntegrationJob]: ...

    async def flush(self) -> None: ...


class CourseRepository(Protocol):
    async def add(self, course: Course) -> None: ...

    async def flush(self) -> None: ...

    async def list_with_assignments(self, offset: int, limit: int) -> list[Course]: ...

    async def get_with_assignments(self, course_id: UUID) -> Course | None: ...


class IdempotencyRepository(Protocol):
    async def claim(
        self, key: str, payload: str, operation: str, actor_id: UUID
    ) -> dict[str, Any] | None: ...

    async def remember(
        self,
        key: str,
        payload: str,
        response: dict[str, Any],
        operation: str,
        actor_id: UUID,
    ) -> None: ...


class OutboxRepository(Protocol):
    async def add(self, event: OutboxEvent) -> None: ...

    async def claim_next(self) -> OutboxMessage | None: ...

    async def mark_completed(self, event_id: UUID) -> None: ...

    async def mark_failed(self, event_id: UUID, error: str) -> None: ...


class UnitOfWork(Protocol):
    repository: Repository
    courses: CourseRepository
    idempotency: IdempotencyRepository
    outbox: OutboxRepository
    webhooks: WebhookEventRepository
    jobs: IntegrationJobRepository

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def close(self) -> None: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None: ...


class EventPublisher(Protocol):
    def publish(self, message: OutboxMessage) -> Awaitable[None]: ...


class UnitOfWorkFactory(Protocol):
    def create(self) -> UnitOfWork: ...
