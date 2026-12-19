import asyncio
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

from src.core.config import (
    CircuitBreakerSettings,
    HttpClientSettings,
    RetrySettings,
) #noqa
from src.core.exceptions import ExternalServiceError
from src.infrastructure.http.client import ResilientHttpClient

REPO_ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _wait_ready(base_url: str) -> None:
    deadline = time.monotonic() + 10
    async with httpx.AsyncClient() as client:
        while time.monotonic() < deadline:
            try:
                await client.get(base_url, timeout=0.2)
                return
            except httpx.HTTPError:
                await asyncio.sleep(0.1)
    raise RuntimeError("fake_service не запустился")


def _settings() -> HttpClientSettings:
    return HttpClientSettings(
        timeout_seconds=0.2,
        max_concurrency=2,
        retry=RetrySettings(
            max_attempts=2,
            base_delay_seconds=0.01,
            max_delay_seconds=0.02,
            jitter_seconds=0,
        ),
        circuit_breaker=CircuitBreakerSettings(
            failure_threshold=100,
            recovery_timeout_seconds=0.5,
            half_open_max_calls=1,
        ),
    )


async def _run(base_url: str) -> None:
    await _wait_ready(base_url)
    client = ResilientHttpClient(_settings(), base_url=base_url)
    checks: list[tuple[str, bool]] = []
    try:
        response = await client.get("/")
        checks.append(("200 OK", response.status_code == 200))

        try:
            await client.get("/?status_code=500")
        except ExternalServiceError:
            checks.append(("500 -> ExternalServiceError", True))
        else:
            checks.append(("500 -> ExternalServiceError", False))

        try:
            await client.get("/?delay=1")
        except ExternalServiceError:
            checks.append(("delay -> timeout error", True))
        else:
            checks.append(("delay -> timeout error", False))

        try:
            broken = await client.get("/?broken_content=true")
            broken.json()
        except ValueError, httpx.HTTPError, ExternalServiceError:
            checks.append(("broken_content -> invalid body", True))
        else:
            checks.append(("broken_content -> invalid body", False))

        try:
            await client.get("/?broken_stream=true&delay=0.1")
        except httpx.HTTPError, ExternalServiceError:
            checks.append(("broken_stream -> transport error", True))
        else:
            checks.append(("broken_stream -> transport error", False))

        try:
            await client.get("/?bet_on_fail=1")
        except ExternalServiceError:
            checks.append(("bet_on_fail -> connection error", True))
        else:
            checks.append(("bet_on_fail -> connection error", False))
    finally:
        await client.aclose()

    for name, passed in checks:
        print("PASS" if passed else "FAIL", name)
    if not all(passed for _name, passed in checks):
        raise SystemExit(1)


def main() -> None:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "fake_service:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=REPO_ROOT,
    )
    try:
        asyncio.run(_run(base_url))
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    main()
