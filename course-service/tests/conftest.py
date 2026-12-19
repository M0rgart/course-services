from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core import models
from src.core.config import DatabaseSettings, JWTSettings, Settings
from src.web.app import create_app
from src.web.lifespans import lifespan_app


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    database_path = (tmp_path / "test.db").as_posix()
    return Settings(
        db=DatabaseSettings(url=f"sqlite+aiosqlite:///{database_path}"),
        jwt=JWTSettings(secret=f"{uuid4().hex}{uuid4().hex}"),
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    from src.web.routers import all_routers

    return create_app(settings, all_routers, user_lifespan=_test_lifespan)


@asynccontextmanager
async def _test_lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with app.state.db.engine.begin() as connection:
        await connection.run_sync(models.Base.metadata.create_all)
    async with lifespan_app(app):
        yield


@pytest.fixture
def test_lifespan():
    return _test_lifespan


@pytest.fixture
def app_client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def token_factory(settings: Settings):
    def make_token(role: str, user_id: UUID, expires_in: int = 3600) -> str:
        return jwt.encode(
            {
                "sub": str(user_id),
                "role": role,
                "iss": settings.jwt.issuer,
                "aud": settings.jwt.audience,
                "exp": int(datetime.now(UTC).timestamp()) + expires_in,
            },
            settings.jwt.secret,
            algorithm=settings.jwt.algorithm,
        )

    return make_token
