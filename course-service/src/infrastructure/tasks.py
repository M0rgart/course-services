import asyncio

from celery import Celery, Task  # type: ignore[import-untyped]

from src.core.config import get_settings
from src.core.db import Database
from src.infrastructure.outbox import LoggingEventPublisher, OutboxDispatcher
from src.infrastructure.unit_of_work import SqlAlchemyUnitOfWorkFactory

settings = get_settings()
celery_app = Celery("course_service", broker=settings.celery.broker_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "dispatch-pending-outbox": {
            "task": "src.infrastructure.tasks.dispatch_pending_outbox",
            "schedule": 5.0,
        }
    },
)


async def _dispatch_batch() -> int:
    database = Database(settings)
    dispatcher = OutboxDispatcher(
        SqlAlchemyUnitOfWorkFactory(database.session_factory), LoggingEventPublisher()
    )
    try:
        dispatched = 0
        for _ in range(100):
            if not await dispatcher.dispatch_once():
                break
            dispatched += 1
        return dispatched
    finally:
        await database.dispose()


@celery_app.task(
    bind=True,
    name="src.infrastructure.tasks.dispatch_pending_outbox",
    max_retries=settings.celery.task_max_retries,
    default_retry_delay=2,
)
def dispatch_pending_outbox(task: Task) -> int:
    try:
        return asyncio.run(_dispatch_batch())
    except Exception as exc:
        raise task.retry(exc=exc) from exc
