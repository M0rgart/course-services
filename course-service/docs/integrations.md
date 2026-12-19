# Правила HTTP-интеграций course-service

## 1. Границы

`course-service` взаимодействует напрямую по HTTP только с двумя внешними сервисами:

1. **Materials Storage** — хранение материалов преподавателя.
2. **Artefacts** — хранение артефактов (архивов решений) студента.

`bff`, `code-coordinator` и `plagiarism-service` остаются пустыми и не вызываются. Автоматическая
проверка сдачи (`AUTO`) выполняется локальной симуляцией и не является HTTP-интеграцией.

## 2. Общие правила надёжности

Все внешние вызовы идут через `ResilientHttpClient` (`src/infrastructure/http/client.py`). Порядок
обработки:

1. **Bulkhead** — семафор ограничивает число одновременных вызовов, чтобы внешний сервис не утянул
   за собой пул course-service.
2. **Circuit Breaker** — после заданного числа ошибок вызовы блокируются; через recovery timeout
   допускается один пробный вызов (half-open).
3. **Timeout** — ограничение на каждую попытку: connect/read/write/pool.
4. **Retry** — только для таймаутов, сетевых ошибок, `429` и `5xx`; экспоненциальная задержка с
   jitter. Обычные `4xx` не повторяются.

Параметры задаются отдельно для каждого сервиса через env. Значения по умолчанию подобраны для
нестабильной сети и больших файлов:

| Параметр                                       | Materials | Artefacts | Смысл                                              |
| ---------------------------------------------- | --------- | --------- | -------------------------------------------------- |
| `*__TIMEOUT_SECONDS`                           | 10        | 10        | общий timeout одной попытки, включая чтение ответа |
| `*__MAX_CONCURRENCY`                           | 4         | 4         | bulkhead: одновременные вызовы                     |
| `*__RETRY__MAX_ATTEMPTS`                       | 4         | 4         | попыток на один вызов                              |
| `*__RETRY__BASE_DELAY_SECONDS`                 | 0.5       | 0.5       | базовая задержка                                   |
| `*__RETRY__MAX_DELAY_SECONDS`                  | 8         | 8         | потолок задержки                                   |
| `*__RETRY__JITTER_SECONDS`                     | 0.5       | 0.5       | случайный разброс                                  |
| `*__CIRCUIT_BREAKER__FAILURE_THRESHOLD`        | 5         | 5         | ошибок до открытия                                 |
| `*__CIRCUIT_BREAKER__RECOVERY_TIMEOUT_SECONDS` | 30        | 30        | пауза перед half-open                              |
| `*__CIRCUIT_BREAKER__HALF_OPEN_MAX_CALLS`      | 1         | 1         | пробных вызовов                                    |
| `*__RECONCILE_AFTER_SECONDS`                   | 60        | 60        | через сколько проверять потерянный вебхук          |
| `*__RECONCILE_INTERVAL_SECONDS`                | 30        | 30        | период фоновой сверки                              |

## 3. Anti-Corruption Layer

Каждый сервис имеет отдельный порт в application и HTTP-адаптер в infrastructure:

- `src/application/ports.py` — `MaterialsGateway`, `ArtifactsGateway`.
- `src/infrastructure/http/materials.py` — преобразование `MaterialUploadCommand` в тело запроса
  Materials Storage и обратное преобразование ответа/статуса.
- `src/infrastructure/http/artifacts.py` — то же для Artefacts.

Application не знает про HTTP, JSON-ключи внешнего API и коды ответов. Адаптер валидирует ответ,
преобразует внешние статусы в доменные и выбрасывает доменные ошибки (`ExternalServiceError`,
`ExternalServiceTimeoutError`, `InvalidExternalResponseError`).

## 4. Materials Storage

### 4.1. Запуск загрузки

`POST {MATERIALS__URL}/materials`

```json
{
  "client_reference": "UUID job_id",
  "assignment_id": "UUID",
  "source_url": "https://...",
  "content_type": "application/pdf",
  "checksum": "sha256 hex (optional)"
}
```

Ожидаемый ответ: `202 Accepted`

```json
{ "operation_id": "external-operation-id" }
```

`client_reference` — идемпотентный ключ, чтобы повторный запрос не создал дубль.

### 4.2. Проверка статуса

`GET {MATERIALS__URL}/materials/{operation_id}`

```json
{ "status": "processing|stored|failed", "url": "https://...", "error": "..." }
```

Используется фоновой сверкой, если вебхук не пришёл.

### 4.3. Вебхук

`POST /api/v1/webhooks/materials`

Заголовки:

- `X-Webhook-Id` — UUID события;
- `X-Webhook-Timestamp` — Unix-время;
- `X-Webhook-Signature` — `sha256=HMAC-SHA256(MATERIALS__WEBHOOK_SECRET, "{timestamp}.{raw_body}")`.

События:

- `material.stored` — материал сохранён;
- `material.failed` — ошибка сохранения.

Payload:

```json
{
  "event_type": "material.stored",
  "data": {
    "job_id": "UUID",
    "operation_id": "external-operation-id",
    "url": "https://...",
    "error": null
  }
}
```

### 4.4. Результат

При `material.stored` у assignment обновляется `materials_url`. При `material.failed` job получает
статус `FAILED` и `error`.

## 5. Artefacts

### 5.1. Запуск загрузки

`POST {ARTIFACTS__URL}/artifacts`

```json
{
  "client_reference": "UUID job_id",
  "submission_id": "UUID",
  "student_id": "UUID",
  "source_url": "https://...",
  "content_type": "application/zip",
  "checksum": "sha256 hex (optional)"
}
```

Ответ: `202 Accepted` `{"operation_id": "..."}`.

### 5.2. Проверка статуса

`GET {ARTIFACTS__URL}/artifacts/{operation_id}`

```json
{ "status": "processing|stored|failed", "url": "https://...", "error": "..." }
```

### 5.3. Вебхук

`POST /api/v1/webhooks/artifacts` — отдельный endpoint и отдельный секрет
`ARTIFACTS__WEBHOOK_SECRET`.

События: `artifact.stored`, `artifact.failed`.

Payload:

```json
{
  "event_type": "artifact.stored",
  "data": {
    "job_id": "UUID",
    "operation_id": "external-operation-id",
    "url": "https://...",
    "error": null
  }
}
```

### 5.4. Результат

При `artifact.stored` у submission обновляется `artifacts_url`. При `artifact.failed` job получает
статус `FAILED`.

## 6. Защита вебхуков

- HMAC-SHA256 от `timestamp.body` с секретом конкретного сервиса.
- Проверка окна времени (`MATERIALS__WEBHOOK_TOLERANCE_SECONDS`,
  `ARTIFACTS__WEBHOOK_TOLERANCE_SECONDS`).
- Идемпотентность по `event_id` в таблице `webhook_events`.
- Один endpoint на сервис: универсальных хуков нет.
- Если вебхук не пришёл за `*__RECONCILE_AFTER_SECONDS`, фоновый reconciliator запрашивает статус
  операции у сервиса. Это защита от потери вебхука.
- После успешной сверки/вебхука job переходит в `COMPLETED`; повторные события не меняют результат
  (dedup).

## 7. Асинхронный сценарий

1. Клиент вызывает `POST /api/v1/assignments/{id}/materials` или
   `POST /api/v1/submissions/{id}/artifacts`.
2. course-service создаёт `integration_jobs` запись `PENDING`, затем отправляет запрос во внешний
   сервис.
3. Внешний сервис отвечает `202` и `operation_id`; job становится `PROCESSING`.
4. course-service сразу возвращает клиенту `202` с `job_id` — большие данные не ждём.
5. Внешний сервис присылает подписанный вебхук; job и сущность обновляются.
6. Если вебхук потерян, reconciliator через заданный интервал проверяет `GET .../{operation_id}` и
   завершает job.
