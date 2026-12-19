import logging
import time
from uuid import UUID, uuid4

from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from src.core.config import Settings

logger = logging.getLogger(__name__)


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id_header = request.headers.get("X-Request-Id")
        try:
            request_id = str(UUID(request_id_header)) if request_id_header else str(uuid4())
        except ValueError:
            request_id = str(uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response


class JSONCharsetMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        content_type = response.headers.get("Content-Type", "")
        media_type = content_type.partition(";")[0]
        is_json = media_type.endswith("/json") or media_type.endswith("+json")
        if is_json and "charset=" not in content_type.lower():
            response.headers["Content-Type"] = f"{content_type}; charset=utf-8"
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        super().__init__(app)
        self.max_bytes = max_bytes

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        length = request.headers.get("content-length")
        if length is not None and length.isdecimal() and int(length) > self.max_bytes:
            return JSONResponse(
                status_code=413,
                content={
                    "error": {
                        "code": "BODY_TOO_LARGE",
                        "message": "Размер тела запроса превышает допустимый предел",
                        "status": 413,
                        "path": request.url.path,
                        "request_id": request.state.request_id,
                    }
                },
                media_type="application/problem+json",
            )
        return await call_next(request)


class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "%s %s -> %s (%.2f ms) request_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            getattr(request.state, "request_id", "-"),
        )
        return response


class RedisRateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        settings = request.app.state.settings.redis
        cache = getattr(request.app.state, "cache", None)
        if cache is None or not request.url.path.startswith("/api/"):
            return await call_next(request)

        client_ip = request.client.host if request.client is not None else "unknown"
        allowed, retry_after = await cache.allow_request(
            f"rate-limit:{client_ip}",
            settings.rate_limit_requests,
            settings.rate_limit_window_seconds,
        )
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Превышен лимит запросов",
                        "status": 429,
                        "path": request.url.path,
                        "request_id": getattr(request.state, "request_id", ""),
                    }
                },
                headers={"Retry-After": str(retry_after)},
                media_type="application/problem+json",
            )
        return await call_next(request)


def install_middlewares(app: FastAPI, settings: Settings) -> None:
    app.add_middleware(RedisRateLimitMiddleware)
    app.add_middleware(LoggingMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.security.body_limit_bytes)
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(JSONCharsetMiddleware)
