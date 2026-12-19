import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from src.core.db import Base

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan_service_router(app: FastAPI) -> AsyncIterator[None]:
    logger.debug("Lifespan (service router) startup")
    yield
    logger.debug("Lifespan (service router) shutdown")


@asynccontextmanager
async def lifespan_app(app: FastAPI) -> AsyncIterator[None]:
    logger.debug("Lifespan (app) startup")
    settings = app.state.settings
    migration_dir = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    has_migrations = migration_dir.is_dir() and any(migration_dir.glob("*.py"))
    if settings.db.url.startswith("sqlite") and not has_migrations:
        db = app.state.db
        async with db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    elif has_migrations:
        logger.info("Alembic migrations are present; schema creation via metadata is skipped")
    yield
    logger.debug("Lifespan (app) shutdown")
