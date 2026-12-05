from datetime import UTC, datetime, timedelta

from src.application.artifacts import reconcile_artifacts
from src.application.materials import reconcile_materials
from src.application.ports import ArtifactsGateway, MaterialsGateway, UnitOfWork


async def reconcile_pending_jobs(
    unit_of_work: UnitOfWork,
    materials_gateway: MaterialsGateway,
    artifacts_gateway: ArtifactsGateway,
    *,
    materials_after_seconds: float,
    artifacts_after_seconds: float,
    limit: int = 50,
) -> int:
    now = datetime.now(tz=UTC)
    materials_updated = await reconcile_materials(
        unit_of_work,
        materials_gateway,
        now - timedelta(seconds=materials_after_seconds),
        limit,
    )
    artifacts_updated = await reconcile_artifacts(
        unit_of_work,
        artifacts_gateway,
        now - timedelta(seconds=artifacts_after_seconds),
        limit,
    )
    return materials_updated + artifacts_updated
