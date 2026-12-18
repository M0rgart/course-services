import hmac
import time
from collections.abc import Callable, Mapping
from uuid import UUID

from src.application.ports import VerifiedWebhook, WebhookVerifier
from src.core.exceptions import WebhookVerificationError
from src.infrastructure.http.signature import sign_webhook


class HmacWebhookVerifier(WebhookVerifier):
    def __init__(
        self,
        secret: str,
        tolerance_seconds: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._secret = secret
        self._tolerance_seconds = tolerance_seconds
        self._clock = clock

    def verify(self, raw_body: bytes, headers: Mapping[str, str]) -> VerifiedWebhook:
        normalized = {key.lower(): value for key, value in headers.items()}
        event_id = self._event_id(normalized)
        timestamp = self._timestamp(normalized)
        signature = normalized.get("x-webhook-signature")
        if not signature:
            raise WebhookVerificationError("Подпись вебхука отсутствует")
        if abs(self._clock() - timestamp) > self._tolerance_seconds:
            raise WebhookVerificationError("Метка времени вебхука истекла")
        expected = sign_webhook(self._secret, timestamp, raw_body)
        if not hmac.compare_digest(signature, expected):
            raise WebhookVerificationError("Подпись вебхука не совпадает")
        return VerifiedWebhook(event_id=event_id, timestamp=timestamp)

    @staticmethod
    def _event_id(headers: Mapping[str, str]) -> UUID:
        value = headers.get("x-webhook-id")
        if not value:
            raise WebhookVerificationError("Заголовок X-Webhook-Id отсутствует")
        try:
            return UUID(value)
        except ValueError as exc:
            raise WebhookVerificationError("X-Webhook-Id имеет неверный формат") from exc

    @staticmethod
    def _timestamp(headers: Mapping[str, str]) -> int:
        value = headers.get("x-webhook-timestamp")
        if not value:
            raise WebhookVerificationError("Заголовок X-Webhook-Timestamp отсутствует")
        try:
            return int(value)
        except ValueError as exc:
            raise WebhookVerificationError("X-Webhook-Timestamp имеет неверный формат") from exc
