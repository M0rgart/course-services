from typing import Any

import httpx

from src.application.ports import ExternalOperationStatus
from src.core.exceptions import InvalidExternalResponseError


def decode_json(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except (ValueError, httpx.HTTPError) as exc:
        raise InvalidExternalResponseError() from exc
    if not isinstance(payload, dict):
        raise InvalidExternalResponseError()
    return payload


def required_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise InvalidExternalResponseError()
    return value


def optional_str(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidExternalResponseError()
    return value


def parse_status(payload: dict[str, Any]) -> ExternalOperationStatus:
    value = payload.get("status")
    if not isinstance(value, str):
        raise InvalidExternalResponseError()
    try:
        return ExternalOperationStatus(value)
    except ValueError as exc:
        raise InvalidExternalResponseError() from exc
