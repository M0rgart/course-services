from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

from src.application.common import (
    _check_idempotency,
    _get_submission,
    _remember_idempotency,
    _require_submission_access,
)
from src.application.dto import ArtifactUploadRequest, IntegrationJobResponse
from src.application.ports import (
    ArtifactsGateway,
    ArtifactUploadCommand,
    ExternalOperationStatus,
    UnitOfWork,
    WebhookVerifier,
)
from src.application.webhooks import (
    WebhookResult,
    WebhookStatus,
    claim_event,
    optional_str,
    parse_payload,
    required_uuid,
)
from src.core import models
from src.core.exceptions import (
    ConflictError,
    ExternalServiceError,
    ForbiddenError,
    IntegrationJobNotFoundError,
    SubmissionNotFoundError,
    WebhookPayloadError,
)

ARTIFACT_EVENTS = frozenset({"artifact.stored", "artifact.failed"})


def artifact_job_response(job: models.IntegrationJob) -> IntegrationJobResponse:
    return IntegrationJobResponse(
        job_id=job.id,
        service=job.service.value,
        status=job.status.value,
        external_id=job.external_id,
        result_url=job.result_url,
        error=job.error,
    )


async def request_artifact_upload(
    unit_of_work: UnitOfWork,
    gateway: ArtifactsGateway,
    key: str,
    submission_id: UUID,
    payload: ArtifactUploadRequest,
    actor_id: UUID,
) -> IntegrationJobResponse:
    submission = await unit_of_work.repository.get(models.Submission, submission_id)
    if submission is None:
        raise SubmissionNotFoundError()
    if submission.student_id != actor_id:
        raise ForbiddenError()
    payload_json = payload.model_dump_json()
    cached = await _check_idempotency(
        unit_of_work.repository,
        key,
        payload_json,
        "request_artifact_upload",
        actor_id,
    )
    if cached is not None:
        return IntegrationJobResponse.model_validate(cached)
    job = models.IntegrationJob(
        service=models.IntegrationService.ARTIFACTS,
        status=models.IntegrationJobStatus.PENDING,
        entity_id=submission_id,
        payload_json=payload_json,
    )
    unit_of_work.jobs.add(job)
    await unit_of_work.jobs.flush()
    operation = await gateway.submit(
        ArtifactUploadCommand(
            job_id=job.id,
            submission_id=submission_id,
            student_id=actor_id,
            source_url=str(payload.source_url),
            content_type=payload.content_type,
            checksum=payload.checksum,
        )
    )
    job.external_id = operation.external_id
    job.status = models.IntegrationJobStatus.PROCESSING
    job.attempts += 1
    await unit_of_work.jobs.flush()
    response = artifact_job_response(job)
    await _remember_idempotency(
        unit_of_work.repository,
        key,
        payload_json,
        response.model_dump(),
        "request_artifact_upload",
        actor_id,
    )
    return response


async def get_artifact_job(
    unit_of_work: UnitOfWork,
    submission_id: UUID,
    job_id: UUID,
    actor_id: UUID,
    role: str,
) -> IntegrationJobResponse:
    submission, course = await _get_submission(unit_of_work.repository, submission_id)
    await _require_submission_access(submission, course, actor_id, role)
    job = await unit_of_work.jobs.get(job_id)
    if (
        job is None
        or job.service is not models.IntegrationService.ARTIFACTS
        or job.entity_id != submission_id
    ):
        raise IntegrationJobNotFoundError()
    return artifact_job_response(job)


async def receive_artifact_webhook(
    unit_of_work: UnitOfWork,
    verifier: WebhookVerifier,
    raw_body: bytes,
    headers: Mapping[str, str],
) -> WebhookResult:
    payload = parse_payload(raw_body)
    event_type = str(payload["event_type"])
    claimed = await claim_event(unit_of_work, verifier, raw_body, headers, event_type)
    if claimed.duplicate:
        return WebhookResult(event_id=claimed.event_id, status=WebhookStatus.DUPLICATE)
    if event_type not in ARTIFACT_EVENTS:
        return WebhookResult(event_id=claimed.event_id, status=WebhookStatus.ACCEPTED)
    data = payload["data"]
    job_id = required_uuid(data, "job_id")
    job = await unit_of_work.jobs.get(job_id)
    if job is None:
        raise IntegrationJobNotFoundError()
    if job.service is not models.IntegrationService.ARTIFACTS:
        raise ConflictError("Событие относится к другому сервису")
    operation_id = optional_str(data, "operation_id")
    if operation_id is not None:
        job.external_id = operation_id
    if event_type == "artifact.stored":
        url = optional_str(data, "url")
        if url is None:
            raise WebhookPayloadError("Поле url обязательно для artifact.stored")
        job.status = models.IntegrationJobStatus.COMPLETED
        job.result_url = url
        job.error = None
        submission = await unit_of_work.repository.get(models.Submission, job.entity_id)
        if submission is not None:
            submission.artifacts_url = url
    else:
        job.status = models.IntegrationJobStatus.FAILED
        job.error = optional_str(data, "error") or "Artefacts reported failure"
    await unit_of_work.jobs.flush()
    return WebhookResult(event_id=claimed.event_id, status=WebhookStatus.PROCESSED)


async def reconcile_artifacts(
    unit_of_work: UnitOfWork,
    gateway: ArtifactsGateway,
    older_than: datetime,
    limit: int = 50,
) -> int:
    jobs = await unit_of_work.jobs.list_stale(
        models.IntegrationService.ARTIFACTS, older_than, limit
    )
    updated = 0
    for job in jobs:
        if job.external_id is None:
            continue
        try:
            operation = await gateway.get_status(job.external_id)
        except ExternalServiceError as exc:
            job.last_checked_at = datetime.now(tz=UTC)
            job.error = str(exc)
            updated += 1
            continue
        job.last_checked_at = datetime.now(tz=UTC)
        job.attempts += 1
        if operation.status is ExternalOperationStatus.STORED and operation.url is not None:
            job.status = models.IntegrationJobStatus.COMPLETED
            job.result_url = operation.url
            job.error = None
            submission = await unit_of_work.repository.get(models.Submission, job.entity_id)
            if submission is not None:
                submission.artifacts_url = operation.url
        elif operation.status is ExternalOperationStatus.FAILED:
            job.status = models.IntegrationJobStatus.FAILED
            job.error = operation.error or "Artefacts reported failure"
        updated += 1
    await unit_of_work.jobs.flush()
    return updated
