from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

from src.application.common import (
    _check_idempotency,
    _remember_idempotency,
    _require_assignment_access,
)
from src.application.dto import IntegrationJobResponse, MaterialUploadRequest
from src.application.ports import (
    ExternalOperationStatus,
    MaterialsGateway,
    MaterialUploadCommand,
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
    AssignmentNotFoundError,
    ConflictError,
    ExternalServiceError,
    IntegrationJobNotFoundError,
    WebhookPayloadError,
)

MATERIAL_EVENTS = frozenset({"material.stored", "material.failed"})


def material_job_response(job: models.IntegrationJob) -> IntegrationJobResponse:
    return IntegrationJobResponse(
        job_id=job.id,
        service=job.service.value,
        status=job.status.value,
        external_id=job.external_id,
        result_url=job.result_url,
        error=job.error,
    )


async def request_material_upload(
    unit_of_work: UnitOfWork,
    gateway: MaterialsGateway,
    key: str,
    assignment_id: UUID,
    payload: MaterialUploadRequest,
    actor_id: UUID,
    role: str,
) -> IntegrationJobResponse:
    assignment = await unit_of_work.repository.get(models.Assignment, assignment_id)
    if assignment is None:
        raise AssignmentNotFoundError()
    await _require_assignment_access(unit_of_work.repository, assignment, actor_id, role)
    payload_json = payload.model_dump_json()
    cached = await _check_idempotency(
        unit_of_work.repository,
        key,
        payload_json,
        "request_material_upload",
        actor_id,
    )
    if cached is not None:
        return IntegrationJobResponse.model_validate(cached)
    job = models.IntegrationJob(
        service=models.IntegrationService.MATERIALS,
        status=models.IntegrationJobStatus.PENDING,
        entity_id=assignment_id,
        payload_json=payload_json,
    )
    unit_of_work.jobs.add(job)
    await unit_of_work.jobs.flush()
    operation = await gateway.submit(
        MaterialUploadCommand(
            job_id=job.id,
            assignment_id=assignment_id,
            source_url=str(payload.source_url),
            content_type=payload.content_type,
            checksum=payload.checksum,
        )
    )
    job.external_id = operation.external_id
    job.status = models.IntegrationJobStatus.PROCESSING
    job.attempts += 1
    await unit_of_work.jobs.flush()
    response = material_job_response(job)
    await _remember_idempotency(
        unit_of_work.repository,
        key,
        payload_json,
        response.model_dump(),
        "request_material_upload",
        actor_id,
    )
    return response


async def get_material_job(
    unit_of_work: UnitOfWork,
    assignment_id: UUID,
    job_id: UUID,
    actor_id: UUID,
    role: str,
) -> IntegrationJobResponse:
    assignment = await unit_of_work.repository.get(models.Assignment, assignment_id)
    if assignment is None:
        raise AssignmentNotFoundError()
    await _require_assignment_access(unit_of_work.repository, assignment, actor_id, role)
    job = await unit_of_work.jobs.get(job_id)
    if (
        job is None
        or job.service is not models.IntegrationService.MATERIALS
        or job.entity_id != assignment_id
    ):
        raise IntegrationJobNotFoundError()
    return material_job_response(job)


async def receive_material_webhook(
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
    if event_type not in MATERIAL_EVENTS:
        return WebhookResult(event_id=claimed.event_id, status=WebhookStatus.ACCEPTED)
    data = payload["data"]
    job_id = required_uuid(data, "job_id")
    job = await unit_of_work.jobs.get(job_id)
    if job is None:
        raise IntegrationJobNotFoundError()
    if job.service is not models.IntegrationService.MATERIALS:
        raise ConflictError("Событие относится к другому сервису")
    operation_id = optional_str(data, "operation_id")
    if operation_id is not None:
        job.external_id = operation_id
    if event_type == "material.stored":
        url = optional_str(data, "url")
        if url is None:
            raise WebhookPayloadError("Поле url обязательно для material.stored")
        job.status = models.IntegrationJobStatus.COMPLETED
        job.result_url = url
        job.error = None
        assignment = await unit_of_work.repository.get(models.Assignment, job.entity_id)
        if assignment is not None:
            assignment.materials_url = url
    else:
        job.status = models.IntegrationJobStatus.FAILED
        job.error = optional_str(data, "error") or "Materials Storage reported failure"
    await unit_of_work.jobs.flush()
    return WebhookResult(event_id=claimed.event_id, status=WebhookStatus.PROCESSED)


async def reconcile_materials(
    unit_of_work: UnitOfWork,
    gateway: MaterialsGateway,
    older_than: datetime,
    limit: int = 50,
) -> int:
    jobs = await unit_of_work.jobs.list_stale(
        models.IntegrationService.MATERIALS, older_than, limit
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
            assignment = await unit_of_work.repository.get(models.Assignment, job.entity_id)
            if assignment is not None:
                assignment.materials_url = operation.url
        elif operation.status is ExternalOperationStatus.FAILED:
            job.status = models.IntegrationJobStatus.FAILED
            job.error = operation.error or "Materials Storage reported failure"
        updated += 1
    await unit_of_work.jobs.flush()
    return updated
