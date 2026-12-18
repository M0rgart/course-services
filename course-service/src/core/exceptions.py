class DomainError(Exception):
    code: str = "DOMAIN_ERROR"
    status: int = 400
    message: str = "Domain error"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        self.message = message or self.message


class AuthenticationError(DomainError):
    status = 401

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class NotFoundError(DomainError):
    code = "NOT_FOUND"
    status = 404
    message = "Ресурс не найден"


class CourseNotFoundError(NotFoundError):
    code = "COURSE_NOT_FOUND"
    message = "Курс не существует"


class AssignmentNotFoundError(NotFoundError):
    code = "ASSIGNMENT_NOT_FOUND"
    message = "Задание не существует"


class SubmissionNotFoundError(NotFoundError):
    code = "SUBMISSION_NOT_FOUND"
    message = "Сдача не существует"


class ReviewNotFoundError(NotFoundError):
    code = "REVIEW_NOT_FOUND"
    message = "Проверка не существует"


class IntegrationJobNotFoundError(NotFoundError):
    code = "INTEGRATION_JOB_NOT_FOUND"
    message = "Операция интеграции не найдена"


class ForbiddenError(DomainError):
    code = "FORBIDDEN"
    status = 403
    message = "Недостаточно прав"


class ConflictError(DomainError):
    code = "CONFLICT"
    status = 409
    message = "Конфликт состояния"


class ValidationError(DomainError):
    code = "VALIDATION_ERROR"
    status = 422
    message = "Ошибка валидации"


class IdempotencyConflictError(ConflictError):
    code = "IDEMPOTENCY_CONFLICT"
    message = "Повторный запрос с тем же Idempotency-Key и другими данными"


class RateLimitError(DomainError):
    code = "RATE_LIMITED"
    status = 429
    message = "Слишком много запросов"


class ExternalServiceError(DomainError):
    code = "EXTERNAL_SERVICE_ERROR"
    status = 502
    message = "Ошибка внешнего сервиса"


class ExternalServiceTimeoutError(ExternalServiceError):
    code = "EXTERNAL_SERVICE_TIMEOUT"
    status = 504
    message = "Внешний сервис не ответил вовремя"


class ExternalServiceUnavailableError(ExternalServiceError):
    code = "EXTERNAL_SERVICE_UNAVAILABLE"
    status = 503
    message = "Внешний сервис временно недоступен"


class InvalidExternalResponseError(ExternalServiceError):
    code = "EXTERNAL_SERVICE_INVALID_RESPONSE"
    status = 502
    message = "Внешний сервис вернул некорректный ответ"


class WebhookVerificationError(DomainError):
    code = "WEBHOOK_VERIFICATION_FAILED"
    status = 401
    message = "Не удалось проверить подпись вебхука"


class WebhookPayloadError(ValidationError):
    code = "WEBHOOK_INVALID_PAYLOAD"
    message = "Некорректный payload вебхука"


class WebhookEventConflictError(ConflictError):
    code = "WEBHOOK_EVENT_CONFLICT"
    message = "Событие с таким ID уже обработано с другим payload"
