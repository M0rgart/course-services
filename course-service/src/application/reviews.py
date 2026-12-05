from uuid import UUID

from src.application.common import (
    _check_idempotency,
    _get_submission,
    _remember_idempotency,
    _require_submission_access,
)
from src.application.dto import (
    Review,
    ReviewCreate,
    ReviewUpdate,
)
from src.application.ports import Repository, SubmissionEvaluator
from src.core import models
from src.core.exceptions import (
    ConflictError,
    ForbiddenError,
    InvalidExternalResponseError,
    ReviewNotFoundError,
)


async def create_review(
    repository: Repository,
    key: str,
    submission_id: UUID,
    payload: ReviewCreate,
    actor_id: UUID,
    role: str,
    evaluator: SubmissionEvaluator,
) -> Review:
    submission, course = await _get_submission(repository, submission_id)
    if role != "admin" and course.teacher_id != actor_id:
        raise ForbiddenError()
    payload_json = payload.model_dump_json()
    cached = await _check_idempotency(
        repository, key, payload_json, f"create_review:{submission_id}", actor_id
    )
    if cached is not None:
        return Review.model_validate(cached)
    if submission.review_id is not None:
        raise ConflictError("Сдача уже проверена")
    mark = payload.mark
    auto_score = payload.auto_score
    feedback = payload.feedback
    if payload.type.value == "AUTO":
        evaluation = await evaluator.evaluate_submission(
            submission_id, submission.assignment_id, payload.mark
        )
        if not 0 <= evaluation.auto_score <= 100:
            raise InvalidExternalResponseError()
        auto_score = evaluation.auto_score
        mark = auto_score
        if evaluation.feedback is not None:
            feedback = evaluation.feedback
    review = models.Review(
        submission_id=submission_id,
        reviewer_id=actor_id,
        type=models.ReviewType(payload.type),
        feedback=feedback,
        mark=mark,
        auto_score=auto_score,
        manual=payload.manual,
        status=models.ReviewStatus.COMPLETED,
    )
    repository.add(review)
    await repository.flush()
    submission.review_id = review.id
    submission.status = models.SubmissionStatus.COMPLETED
    await repository.flush()
    response = Review.model_validate(review)
    await _remember_idempotency(
        repository,
        key,
        payload_json,
        response.model_dump(),
        f"create_review:{submission_id}",
        actor_id,
    )
    return response


async def get_review(
    repository: Repository, submission_id: UUID, actor_id: UUID, role: str
) -> Review:
    submission, course = await _get_submission(repository, submission_id)
    if submission.review_id is None:
        raise ReviewNotFoundError()
    await _require_submission_access(submission, course, actor_id, role)
    review = await repository.get(models.Review, submission.review_id)
    if review is None:
        raise ReviewNotFoundError()
    return Review.model_validate(review)


async def update_review(
    repository: Repository,
    submission_id: UUID,
    payload: ReviewUpdate,
    actor_id: UUID,
    role: str,
) -> Review:
    submission, course = await _get_submission(repository, submission_id)
    if submission.review_id is None:
        raise ReviewNotFoundError()
    if role != "admin" and course.teacher_id != actor_id:
        raise ForbiddenError()
    review = await repository.get(models.Review, submission.review_id)
    if review is None:
        raise ReviewNotFoundError()
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(review, field, value)
    await repository.flush()
    return Review.model_validate(review)
