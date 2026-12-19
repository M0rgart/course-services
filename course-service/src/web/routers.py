import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from src.application import (
    artifacts,
    assignments,
    common,
    courses,
    materials,
    reviews,
    submissions,
    webhooks,
)
from src.application.create_course import CreateCourseUseCase
from src.core.security import AdminDep, CurrentUserDep, StudentDep, TeacherDep
from src.web.dependencies import (
    ArtifactsGatewayDep,
    ArtifactsWebhookVerifierDep,
    IdempotencyKey,
    MaterialsGatewayDep,
    MaterialsWebhookVerifierDep,
    Page,
    RepositoryDep,
    SubmissionEvaluatorDep,
    UnitOfWorkDep,
    get_page,
)
from src.web.lifespans import lifespan_service_router
from src.web.schemas import (
    Artifacts,
    ArtifactUploadRequest,
    Assignment,
    AssignmentCreate,
    Assignments,
    AssignmentUpdate,
    Course,
    CourseCreate,
    CourseReplace,
    Courses,
    CourseStatus,
    CourseStudents,
    CourseUpdate,
    Error,
    IntegrationJobResponse,
    MaterialUploadRequest,
    Review,
    ReviewCreate,
    ReviewUpdate,
    ServiceInfo,
    Submission,
    SubmissionCreate,
    Submissions,
    WebhookAccepted,
    WebhookEvent,
)

PageDep = Annotated[Page, Depends(get_page)]

service_router = APIRouter(prefix="/service", lifespan=lifespan_service_router, tags=["service"])
assignments_router = APIRouter(prefix="/api/v1/assignments", tags=["Assignments"])
courses_router = APIRouter(prefix="/api/v1/courses", tags=["Courses"])
submissions_router = APIRouter(prefix="/api/v1/submissions", tags=["Submissions"])
reviews_router = APIRouter(prefix="/api/v1/submissions", tags=["Reviews"])
webhooks_router = APIRouter(prefix="/api/v1/webhooks", tags=["Webhooks"])

WEBHOOK_OPENAPI_EXTRA = {
    "parameters": [
        {
            "name": "X-Webhook-Id",
            "in": "header",
            "required": True,
            "schema": {"type": "string", "format": "uuid"},
        },
        {
            "name": "X-Webhook-Timestamp",
            "in": "header",
            "required": True,
            "schema": {"type": "integer"},
        },
        {
            "name": "X-Webhook-Signature",
            "in": "header",
            "required": True,
            "schema": {"type": "string"},
        },
    ],
}


async def _invalidate_courses(request: Request) -> None:
    cache = getattr(request.app.state, "cache", None)
    if cache is not None:
        await cache.invalidate_courses()


@service_router.get("", response_model=ServiceInfo, status_code=200)
def service_info() -> ServiceInfo:
    return common.get_service_info()


@assignments_router.post(
    "",
    response_model=Assignment,
    status_code=201,
    responses={"401": {"model": Error}, "403": {"model": Error}, "422": {"model": Error}},
)
async def create_assignment(
    idempotency_key: IdempotencyKey,
    body: AssignmentCreate,
    user: TeacherDep,
    repository: RepositoryDep,
) -> Assignment:
    return await assignments.create_assignment(
        repository, str(idempotency_key), body, user.id, user.role
    )


@assignments_router.get("", response_model=Assignments, responses={"401": {"model": Error}})
async def list_assignments(
    user: CurrentUserDep,
    page: PageDep,
    repository: RepositoryDep,
    course_id: UUID | None = None,
) -> Assignments:
    return await assignments.list_assignments(
        repository, page.offset, page.limit, course_id, user.id, user.role
    )


@assignments_router.get(
    "/{assignment_id}",
    response_model=Assignment,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_assignment(
    assignment_id: UUID, user: CurrentUserDep, repository: RepositoryDep
) -> Assignment:
    return await assignments.get_assignment(repository, assignment_id, user.id, user.role)


@assignments_router.patch(
    "/{assignment_id}",
    response_model=Assignment,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def update_assignment(
    assignment_id: UUID,
    body: AssignmentUpdate,
    user: TeacherDep,
    repository: RepositoryDep,
) -> Assignment:
    return await assignments.update_assignment(repository, assignment_id, body, user.id, user.role)


@assignments_router.delete(
    "/{assignment_id}",
    status_code=204,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def delete_assignment(
    assignment_id: UUID, user: TeacherDep, repository: RepositoryDep
) -> None:
    await assignments.delete_assignment(repository, assignment_id, user.id, user.role)


@assignments_router.post(
    "/{assignment_id}/materials",
    response_model=IntegrationJobResponse,
    status_code=202,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "422": {"model": Error},
        "502": {"model": Error},
        "503": {"model": Error},
        "504": {"model": Error},
    },
)
async def request_material_upload(
    assignment_id: UUID,
    idempotency_key: IdempotencyKey,
    body: MaterialUploadRequest,
    user: TeacherDep,
    unit_of_work: UnitOfWorkDep,
    gateway: MaterialsGatewayDep,
) -> IntegrationJobResponse:
    return await materials.request_material_upload(
        unit_of_work,
        gateway,
        str(idempotency_key),
        assignment_id,
        body,
        user.id,
        user.role,
    )


@assignments_router.get(
    "/{assignment_id}/materials/{job_id}",
    response_model=IntegrationJobResponse,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_material_job(
    assignment_id: UUID,
    job_id: UUID,
    user: CurrentUserDep,
    unit_of_work: UnitOfWorkDep,
) -> IntegrationJobResponse:
    return await materials.get_material_job(unit_of_work, assignment_id, job_id, user.id, user.role)


@courses_router.get("", response_model=Courses, responses={"401": {"model": Error}})
async def list_courses(
    request: Request,
    user: CurrentUserDep,
    page: PageDep,
    repository: RepositoryDep,
    sort: str | None = None,
    status: CourseStatus | None = None,
) -> Courses:
    cache = getattr(request.app.state, "cache", None)
    cache_version = await cache.course_version() if cache is not None else 0
    cache_key = f"courses:list:v{cache_version}:" + json.dumps(
        {
            "actor": str(user.id),
            "role": user.role,
            "offset": page.offset,
            "limit": page.limit,
            "sort": sort,
            "status": status.value if status is not None else None,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    if cache is not None:
        cached = await cache.get_json(cache_key)
        if cached is not None:
            return Courses.model_validate(cached)

    result = await courses.list_courses(
        repository, page.offset, page.limit, sort, status, user.id, user.role
    )
    if cache is not None:
        await cache.set_json(
            cache_key,
            result.model_dump(mode="json"),
            request.app.state.settings.redis.cache_ttl_seconds,
        )
    return result


@courses_router.post(
    "",
    response_model=Course,
    status_code=201,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "409": {"model": Error},
        "422": {"model": Error},
    },
)
async def create_course(
    request: Request,
    idempotency_key: IdempotencyKey,
    body: CourseCreate,
    user: AdminDep,
    unit_of_work: UnitOfWorkDep,
) -> Course:
    course = await CreateCourseUseCase(unit_of_work).execute(str(idempotency_key), body, user.id)
    await unit_of_work.commit()
    await _invalidate_courses(request)
    return course


@courses_router.get(
    "/{course_id}/students",
    response_model=CourseStudents,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_course_students(
    course_id: UUID, user: TeacherDep, repository: RepositoryDep
) -> CourseStudents:
    return await courses.get_course_students(repository, course_id, user.id, user.role)


@courses_router.post(
    "/{course_id}/students/{student_id}",
    status_code=201,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "409": {"model": Error},
    },
)
async def enroll_student(
    request: Request,
    course_id: UUID,
    student_id: UUID,
    idempotency_key: IdempotencyKey,
    _user: AdminDep,
    unit_of_work: UnitOfWorkDep,
) -> None:
    await courses.enroll_student(
        unit_of_work.repository, str(idempotency_key), course_id, student_id, _user.id
    )
    await unit_of_work.commit()
    await _invalidate_courses(request)


@courses_router.delete(
    "/{course_id}/students/{student_id}",
    status_code=204,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def unenroll_student(
    request: Request,
    course_id: UUID,
    student_id: UUID,
    _user: AdminDep,
    unit_of_work: UnitOfWorkDep,
) -> None:
    await courses.unenroll_student(unit_of_work.repository, course_id, student_id)
    await unit_of_work.commit()
    await _invalidate_courses(request)


@courses_router.get(
    "/{course_id}",
    response_model=Course,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_course(course_id: UUID, user: CurrentUserDep, repository: RepositoryDep) -> Course:
    return await courses.get_course(repository, course_id, user.id, user.role)


@courses_router.patch(
    "/{course_id}",
    response_model=Course,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "422": {"model": Error},
    },
)
async def update_course(
    request: Request,
    course_id: UUID,
    body: CourseUpdate,
    user: TeacherDep,
    unit_of_work: UnitOfWorkDep,
) -> Course:
    course = await courses.update_course(
        unit_of_work.repository, course_id, body, user.id, user.role
    )
    await unit_of_work.commit()
    await _invalidate_courses(request)
    return course


@courses_router.put(
    "/{course_id}",
    response_model=Course,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "422": {"model": Error},
    },
)
async def replace_course(
    request: Request,
    course_id: UUID,
    body: CourseReplace,
    user: AdminDep,
    unit_of_work: UnitOfWorkDep,
) -> Course:
    course = await courses.update_course(
        unit_of_work.repository, course_id, body, user.id, user.role
    )
    await unit_of_work.commit()
    await _invalidate_courses(request)
    return course


@courses_router.delete(
    "/{course_id}",
    status_code=204,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def delete_course(
    request: Request, course_id: UUID, _user: AdminDep, unit_of_work: UnitOfWorkDep
) -> None:
    await courses.delete_course(unit_of_work.repository, course_id)
    await unit_of_work.commit()
    await _invalidate_courses(request)


@submissions_router.post(
    "",
    response_model=Submission,
    status_code=201,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "422": {"model": Error},
        "429": {"model": Error},
    },
)
async def create_submission(
    idempotency_key: IdempotencyKey,
    body: SubmissionCreate,
    user: StudentDep,
    unit_of_work: UnitOfWorkDep,
) -> Submission:
    return await submissions.create_submission(
        unit_of_work.repository,
        str(idempotency_key),
        body,
        user.id,
        unit_of_work.outbox,
    )


@submissions_router.get("", response_model=Submissions, responses={"401": {"model": Error}})
async def list_submissions(
    user: CurrentUserDep,
    page: PageDep,
    repository: RepositoryDep,
    assignment_id: UUID | None = None,
) -> Submissions:
    return await submissions.list_submissions(
        repository, page.offset, page.limit, assignment_id, user.id, user.role
    )


@submissions_router.get(
    "/{submission_id}",
    response_model=Submission,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_submission(
    submission_id: UUID, user: CurrentUserDep, repository: RepositoryDep
) -> Submission:
    return await submissions.get_submission(repository, submission_id, user.id, user.role)


@submissions_router.get(
    "/{submission_id}/artifacts",
    response_model=Artifacts,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_submission_artifacts(
    submission_id: UUID, user: CurrentUserDep, repository: RepositoryDep
) -> Artifacts:
    return await submissions.get_submission_artifacts(repository, submission_id, user.id, user.role)


@submissions_router.post(
    "/{submission_id}/artifacts",
    response_model=IntegrationJobResponse,
    status_code=202,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "422": {"model": Error},
        "502": {"model": Error},
        "503": {"model": Error},
        "504": {"model": Error},
    },
)
async def request_artifact_upload(
    submission_id: UUID,
    idempotency_key: IdempotencyKey,
    body: ArtifactUploadRequest,
    user: StudentDep,
    unit_of_work: UnitOfWorkDep,
    gateway: ArtifactsGatewayDep,
) -> IntegrationJobResponse:
    return await artifacts.request_artifact_upload(
        unit_of_work,
        gateway,
        str(idempotency_key),
        submission_id,
        body,
        user.id,
    )


@submissions_router.get(
    "/{submission_id}/artifacts/{job_id}",
    response_model=IntegrationJobResponse,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_artifact_job(
    submission_id: UUID,
    job_id: UUID,
    user: CurrentUserDep,
    unit_of_work: UnitOfWorkDep,
) -> IntegrationJobResponse:
    return await artifacts.get_artifact_job(unit_of_work, submission_id, job_id, user.id, user.role)


@reviews_router.post(
    "/{submission_id}/review",
    response_model=Review,
    status_code=201,
    responses={
        "401": {"model": Error},
        "403": {"model": Error},
        "404": {"model": Error},
        "422": {"model": Error},
        "502": {"model": Error},
        "504": {"model": Error},
    },
)
async def create_review(
    submission_id: UUID,
    idempotency_key: IdempotencyKey,
    body: ReviewCreate,
    user: TeacherDep,
    repository: RepositoryDep,
    evaluator: SubmissionEvaluatorDep,
) -> Review:
    return await reviews.create_review(
        repository,
        str(idempotency_key),
        submission_id,
        body,
        user.id,
        user.role,
        evaluator,
    )


@reviews_router.get(
    "/{submission_id}/review",
    response_model=Review,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def get_review(
    submission_id: UUID, user: CurrentUserDep, repository: RepositoryDep
) -> Review:
    return await reviews.get_review(repository, submission_id, user.id, user.role)


@reviews_router.patch(
    "/{submission_id}/review",
    response_model=Review,
    responses={"401": {"model": Error}, "403": {"model": Error}, "404": {"model": Error}},
)
async def update_review(
    submission_id: UUID,
    body: ReviewUpdate,
    user: TeacherDep,
    repository: RepositoryDep,
) -> Review:
    return await reviews.update_review(repository, submission_id, body, user.id, user.role)


def _webhook_response(result: webhooks.WebhookResult) -> JSONResponse:
    status_code = 200 if result.status is webhooks.WebhookStatus.DUPLICATE else 202
    response = WebhookAccepted(event_id=result.event_id, status=result.status.value)
    return JSONResponse(status_code=status_code, content=response.model_dump(mode="json"))


@webhooks_router.post(
    "/materials",
    response_model=WebhookAccepted,
    status_code=202,
    responses={
        "200": {"model": WebhookAccepted, "description": "Событие уже обработано"},
        "401": {"model": Error},
        "409": {"model": Error},
        "422": {"model": Error},
    },
    openapi_extra=WEBHOOK_OPENAPI_EXTRA,
)
async def receive_materials_webhook(
    request: Request,
    _body: WebhookEvent,
    unit_of_work: UnitOfWorkDep,
    verifier: MaterialsWebhookVerifierDep,
) -> JSONResponse:
    raw_body = await request.body()
    result = await materials.receive_material_webhook(
        unit_of_work, verifier, raw_body, request.headers
    )
    return _webhook_response(result)


@webhooks_router.post(
    "/artifacts",
    response_model=WebhookAccepted,
    status_code=202,
    responses={
        "200": {"model": WebhookAccepted, "description": "Событие уже обработано"},
        "401": {"model": Error},
        "409": {"model": Error},
        "422": {"model": Error},
    },
    openapi_extra=WEBHOOK_OPENAPI_EXTRA,
)
async def receive_artifacts_webhook(
    request: Request,
    _body: WebhookEvent,
    unit_of_work: UnitOfWorkDep,
    verifier: ArtifactsWebhookVerifierDep,
) -> JSONResponse:
    raw_body = await request.body()
    result = await artifacts.receive_artifact_webhook(
        unit_of_work, verifier, raw_body, request.headers
    )
    return _webhook_response(result)


all_routers = (
    service_router,
    assignments_router,
    courses_router,
    submissions_router,
    reviews_router,
    webhooks_router,
)
