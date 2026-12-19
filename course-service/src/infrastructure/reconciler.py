import asyncio
import logging
from contextlib import suppress

from src.application.ports import ArtifactsGateway, MaterialsGateway, UnitOfWorkFactory
from src.application.reconciliation import reconcile_pending_jobs

logger = logging.getLogger(__name__)


class IntegrationReconciler:
    def __init__(
        self,
        unit_of_work_factory: UnitOfWorkFactory,
        materials_gateway: MaterialsGateway,
        artifacts_gateway: ArtifactsGateway,
        *,
        materials_after_seconds: float,
        artifacts_after_seconds: float,
        interval_seconds: float,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._materials_gateway = materials_gateway
        self._artifacts_gateway = artifacts_gateway
        self._materials_after_seconds = materials_after_seconds
        self._artifacts_after_seconds = artifacts_after_seconds
        self._interval_seconds = interval_seconds

    async def run_once(self) -> int:
        async with self._unit_of_work_factory.create() as unit_of_work:
            return await reconcile_pending_jobs(
                unit_of_work,
                self._materials_gateway,
                self._artifacts_gateway,
                materials_after_seconds=self._materials_after_seconds,
                artifacts_after_seconds=self._artifacts_after_seconds,
            )

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await self.run_once()
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Integration reconciliation failed")
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), self._interval_seconds)
