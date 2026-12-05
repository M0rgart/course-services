import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from src.application.ports import UnitOfWork, WebhookVerifier
from src.core.exceptions import WebhookEventConflictError, WebhookPayloadError


class WebhookStatus(StrEnum):
    PROCESSED = "processed"
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"


@dataclass(frozen=True)
class WebhookResult:
    event_id: UUID
    status: WebhookStatus


@dataclass(frozen=True)
class ClaimedEvent:
    event_id: UUID
    duplicate: bool


def parse_payload(raw_body: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise WebhookPayloadError("Тело вебхука не является JSON") from exc
    if not isinstance(payload, dict):
        raise WebhookPayloadError("Тело вебхука должно быть JSON-объектом")
    event_type = payload.get("event_type")
    if not isinstance(event_type, str) or not event_type:
        raise WebhookPayloadError("Поле event_type обязательно")
    data = payload.get("data", {})
    if not isinstance(data, dict):
        raise WebhookPayloadError("Поле data должно быть объектом")
    return payload


def required_uuid(data: Mapping[str, Any], field: str) -> UUID:
    value = data.get(field)
    if not isinstance(value, str):
        raise WebhookPayloadError(f"Поле {field} обязательно")
    try:
        return UUID(value)
    except ValueError as exc:
        raise WebhookPayloadError(f"Поле {field} имеет неверный формат") from exc


def optional_str(data: Mapping[str, Any], field: str) -> str | None:
    value = data.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise WebhookPayloadError(f"Поле {field} должно быть строкой")
    return value


async def claim_event(
    unit_of_work: UnitOfWork,
    verifier: WebhookVerifier,
    raw_body: bytes,
    headers: Mapping[str, str],
    event_type: str,
) -> ClaimedEvent:
    verified = verifier.verify(raw_body, headers)
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    stored_hash = await unit_of_work.webhooks.claim(verified.event_id, event_type, payload_hash)
    if stored_hash is not None:
        if stored_hash != payload_hash:
            raise WebhookEventConflictError()
        return ClaimedEvent(event_id=verified.event_id, duplicate=True)
    return ClaimedEvent(event_id=verified.event_id, duplicate=False)
