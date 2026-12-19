import functools
from typing import Any, cast, final

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseModel):
    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "1.0.0"
    docs_url: str = "/docs"
    redoc_url: str = "/redoc"
    openapi_url: str = "/openapi.json"


class DatabaseSettings(BaseModel):
    url: str = "sqlite+aiosqlite:///./course.db"
    echo: bool = False


class JWTSettings(BaseModel):
    secret: str = Field(min_length=32)
    algorithm: str = "HS256"
    issuer: str = "course-service"
    audience: str = "course-service-clients"
    leeway: int = 5


class SecuritySettings(BaseModel):
    body_limit_bytes: int = 1_048_576


class RedisSettings(BaseModel):
    url: str | None = None
    cache_ttl_seconds: int = Field(default=30, ge=1)
    rate_limit_requests: int = Field(default=120, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)


class CelerySettings(BaseModel):
    broker_url: str = "redis://localhost:6379/1"
    task_max_retries: int = Field(default=3, ge=0, le=10)


class RetrySettings(BaseModel):
    max_attempts: int = Field(default=3, ge=1, le=10)
    base_delay_seconds: float = Field(default=0.1, ge=0)
    max_delay_seconds: float = Field(default=2.0, ge=0)
    jitter_seconds: float = Field(default=0.1, ge=0)


class CircuitBreakerSettings(BaseModel):
    failure_threshold: int = Field(default=5, ge=1)
    recovery_timeout_seconds: float = Field(default=10.0, gt=0)
    half_open_max_calls: int = Field(default=1, ge=1)


class HttpClientSettings(BaseModel):
    timeout_seconds: float = Field(default=2.0, gt=0)
    max_concurrency: int = Field(default=5, ge=1)
    retry: RetrySettings = Field(default_factory=RetrySettings)
    circuit_breaker: CircuitBreakerSettings = Field(default_factory=CircuitBreakerSettings)


class ReviewSettings(BaseModel):
    simulation_delay_seconds: float = Field(default=0.1, ge=0)


class IntegrationServiceSettings(HttpClientSettings):
    timeout_seconds: float = Field(default=10, gt=0)
    max_concurrency: int = Field(default=4, ge=1)
    retry: RetrySettings = Field(
        default_factory=lambda: RetrySettings(
            max_attempts=4,
            base_delay_seconds=0.5,
            max_delay_seconds=8,
            jitter_seconds=0.5,
        )
    )
    circuit_breaker: CircuitBreakerSettings = Field(
        default_factory=lambda: CircuitBreakerSettings(
            failure_threshold=5,
            recovery_timeout_seconds=30,
            half_open_max_calls=1,
        )
    )
    reconcile_after_seconds: float = Field(default=60, ge=0)
    reconcile_interval_seconds: float = Field(default=30, gt=0)


class MaterialsSettings(IntegrationServiceSettings):
    url: str | None = None
    webhook_secret: str = Field(default="dev-materials-webhook-secret", min_length=16)
    webhook_tolerance_seconds: int = Field(default=300, ge=1)


class ArtifactsSettings(IntegrationServiceSettings):
    url: str | None = None
    webhook_secret: str = Field(default="dev-artifacts-webhook-secret", min_length=16)
    webhook_tolerance_seconds: int = Field(default=300, ge=1)


@final
class Settings(BaseSettings):
    app: AppSettings = Field(default_factory=AppSettings)
    db: DatabaseSettings = Field(default_factory=DatabaseSettings)
    jwt: JWTSettings
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    celery: CelerySettings = Field(default_factory=CelerySettings)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    materials: MaterialsSettings = Field(default_factory=MaterialsSettings)
    artifacts: ArtifactsSettings = Field(default_factory=ArtifactsSettings)

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    settings_type = cast(Any, Settings)
    return cast(Settings, settings_type())
