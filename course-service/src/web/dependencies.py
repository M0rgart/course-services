from dataclasses import dataclass
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import Depends, Header, Query, Request

from src.application.ports import (
    ArtifactsGateway,
    MaterialsGateway,
    Repository,
    SubmissionEvaluator,
    UnitOfWork,
    WebhookVerifier,
)
from src.core.config import Settings, get_settings
from src.core.db import get_repository, get_uow
from src.web.schemas import Pagination


@dataclass(frozen=True)
class Page:
    offset: int
    limit: int

    def apply(self, items: list[Any]) -> list[Any]:
        return items[self.offset : self.offset + self.limit]

    def pagination(self, total: int) -> Pagination:
        return Pagination(offset=self.offset, limit=self.limit, total=total)


def get_page(
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> Page:
    return Page(offset=offset, limit=limit)


IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def get_submission_evaluator(request: Request) -> SubmissionEvaluator:
    return cast(SubmissionEvaluator, request.app.state.submission_evaluator)


def get_materials_gateway(request: Request) -> MaterialsGateway:
    return cast(MaterialsGateway, request.app.state.materials_gateway)


def get_artifacts_gateway(request: Request) -> ArtifactsGateway:
    return cast(ArtifactsGateway, request.app.state.artifacts_gateway)


def get_materials_webhook_verifier(request: Request) -> WebhookVerifier:
    return cast(WebhookVerifier, request.app.state.materials_webhook_verifier)


def get_artifacts_webhook_verifier(request: Request) -> WebhookVerifier:
    return cast(WebhookVerifier, request.app.state.artifacts_webhook_verifier)


SubmissionEvaluatorDep = Annotated[SubmissionEvaluator, Depends(get_submission_evaluator)]
MaterialsGatewayDep = Annotated[MaterialsGateway, Depends(get_materials_gateway)]
ArtifactsGatewayDep = Annotated[ArtifactsGateway, Depends(get_artifacts_gateway)]
MaterialsWebhookVerifierDep = Annotated[WebhookVerifier, Depends(get_materials_webhook_verifier)]
ArtifactsWebhookVerifierDep = Annotated[WebhookVerifier, Depends(get_artifacts_webhook_verifier)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
UnitOfWorkDep = Annotated[UnitOfWork, Depends(get_uow)]
RepositoryDep = Annotated[Repository, Depends(get_repository)]
