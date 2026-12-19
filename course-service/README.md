# Course Service

Сервис предоставляет REST API для управления учебными курсами, заданиями, отправками работ и проверками. Данные хранятся в SQLite, а автоматическая проверка использует симуляцию по умолчанию или подключаемый внешний сервис.

## Сервисы
- **Курсы** — `/api/v1/courses`.
- **Задания** — `/api/v1/assignments`.
- **Отправки и артефакты** — `/api/v1/submissions`.
- **Проверки работ** — `/api/v1/submissions/{id}/review`.
- **Материалы задания** — `/api/v1/assignments/{id}/materials`.
- **Артефакты сдачи** — `/api/v1/submissions/{id}/artifacts`.
- **Вебхуки** — `/api/v1/webhooks/materials`, `/api/v1/webhooks/artifacts`.
- **Статус сервиса** — `/service`.

## Архитектура и ADR

### ADR-001: гексагональная слоистая архитектура

| Паттерн | Что даёт | Применимость в course-service |
| --- | --- | --- |
| MVC / MVP / MVVM | Разделение модели, представления и контроллера | Не выбраны: у сервиса нет UI, представлением является HTTP/JSON |
| Layered Architecture | Слои controller → service → repository | Используется как основа, но бизнес-логика не должна зависеть от ORM |
| Hexagonal Architecture | Порты и адаптеры, изоляция ядра | **Выбрана**: `src/application` зависит от Protocol-портов, `src/infrastructure` — адаптеры |
| Clean Architecture | Максимальная изоляция сущностей и use case | Идея используется, но полный набор слоёв избыточен для сервиса (YAGNI) |

HTTP-адаптеры в `src/web` вызывают сценарии из `src/application`, те работают через порты из `src/application/ports.py`, а SQLAlchemy-адаптеры находятся в `src/infrastructure`. Так транспорт и хранение можно менять независимо. DTO контракта API находятся в `src/application/dto.py`, а `src/web/schemas.py` оставлен тонким реэкспортом для HTTP-адаптера.

`CreateCourseUseCase` (`src/application/create_course.py`) показывает изолированный сценарий; остальные сценарии разделены по модулям `courses`, `assignments`, `submissions`, `reviews`. `SqlAlchemyUnitOfWork` (`src/infrastructure/unit_of_work.py`) задаёт commit/rollback границу запроса. Репозитории и SQLAlchemy-адаптеры расположены в `src/infrastructure/sqlalchemy_repositories.py`. `submission.created` записывается в `outbox_events` вместе со сдачей, затем `OutboxDispatcher` (`src/infrastructure/outbox.py`) доставляет событие и повторяет неудачные попытки. Доставка at-least-once, потребителям следует дедуплицировать события по ID.

**GoF:** Adapter — SQLAlchemy-адаптеры реализуют порты; Strategy — `EventPublisher` позволяет заменить логирующую доставку брокером; Factory Method — `SqlAlchemyUnitOfWorkFactory.create()` создаёт UoW для запроса или фонового диспетчера. Repository, Unit of Work и Transactional Outbox — отдельные архитектурные patterns. Для сценария создания курса есть unit-тест с fake-репозиториями; зависимости направлены на интерфейсы (DIP/ISP), без добавления брокера до появления потребителя (KISS/YAGNI).

### ADR-002: асинхронный SQLAlchemy, Unit of Work и N+1

- ORM-модели наследуют `AsyncAttrs` + `DeclarativeBase` (`src/core/db.py`). В async-коде ленивая загрузка допустима только явно — через `awaitable_attrs` или eager-загрузку.
- Связи описаны через `relationship()`: `Course 1:N Assignment`, `Assignment 1:N Submission`, `Submission 1:1 Review`, `Course N:M User` через `course_students`. Для many-to-one/one-to-one используется `lazy="joined"`, коллекции загружаются явно (`selectinload`).
- `SqlAlchemyUnitOfWork` управляет транзакцией. `StaleDataError` и `IntegrityError` конвертируются в `ConflictError` (HTTP 409), а не в 500.
- N+1 устраняется `selectinload` в репозиторных методах `list_with_assignments` / `get_with_assignments`.

### ADR-003: интеграции через ACL и надёжный HTTP-клиент

- Прямые HTTP-интеграции ровно две: **Materials Storage** (`MATERIALS__URL`) и **Artefacts** (`ARTIFACTS__URL`). `bff`, `code-coordinator` и `plagiarism-service` остаются пустыми; AUTO-проверка выполняется локальной симуляцией.
- Application зависит от портов `MaterialsGateway`, `ArtifactsGateway` и `WebhookVerifier`; HTTP-реализации находятся в `src/infrastructure/http/materials.py` и `artifacts.py` (Anti-Corruption Layer). `src/application` не импортирует `httpx`.
- `ResilientHttpClient` применяет **Timeout**, **Retry** с экспоненциальной задержкой и jitter, **Circuit Breaker** и **Bulkhead**. Политики задаются отдельно для каждого сервиса через переменные окружения.
- Вебхуки входящие и раздельные: `/api/v1/webhooks/materials` и `/api/v1/webhooks/artifacts` со своими HMAC-секретами, окном времени и дедупликацией по `event_id` в `webhook_events`. Если вебхук потерян, фоновый reconciliator проверяет статус операции.

## ER-диаграмма

![ER-диаграмма course-service](docs/er-diagram.svg)

Основные связи:

- `courses 1:N assignments` — у курса много заданий.
- `assignments 1:N submissions` — у задания много сдач.
- `submissions 1:1 reviews` — у сдачи не более одной проверки (`reviews.submission_id` уникален).
- `courses N:M users` — ассоциативная таблица `course_students` связывает курс со студентами из внешнего Identity-сервиса.
- `assignments 1:N submission_attempt_counters` — атомарный счётчик попыток сдачи.
- `idempotency_keys`, `outbox_events` и `webhook_events` — инфраструктурные таблицы без внешних ключей.

## Запуск и демонстрация
Требуется Python 3.11+ и [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env
uv sync --group dev
uv run uvicorn src.main:app --host 127.0.0.1 --port 8888 --env-file .env --log-config log-config.yaml
```

Перед запуском замените `JWT__SECRET` на секретную случайную строку длиной не менее 32 символов.

При запуске SQLite-база создаётся автоматически. Документация API доступна на <http://127.0.0.1:8888/docs>; проверить статус можно командой `curl http://127.0.0.1:8888/service`.

## Настройки окружения

Настройки задаются в `.env` с разделителем `__` для вложенных групп. Для запуска обязательны `JWT__SECRET` (не менее 32 символов), `JWT__ALGORITHM`, `JWT__ISSUER` и `JWT__AUDIENCE`. Файл `.env` не следует добавлять в систему контроля версий.

AUTO-проверка использует локальную симуляцию с задержкой `REVIEW__SIMULATION_DELAY_SECONDS`.

Materials Storage: `MATERIALS__URL`, `MATERIALS__TIMEOUT_SECONDS`, `MATERIALS__MAX_CONCURRENCY`, `MATERIALS__RETRY__*`, `MATERIALS__CIRCUIT_BREAKER__*`, `MATERIALS__WEBHOOK_SECRET`, `MATERIALS__WEBHOOK_TOLERANCE_SECONDS`, `MATERIALS__RECONCILE_AFTER_SECONDS`, `MATERIALS__RECONCILE_INTERVAL_SECONDS`. Если URL пуст, используется локальная симуляция.

Artefacts: аналогичные `ARTIFACTS__*`. Секреты вебхуков (`MATERIALS__WEBHOOK_SECRET`, `ARTIFACTS__WEBHOOK_SECRET`) должны быть случайными строками не короче 16 символов.

База и SQL-логирование настраиваются через `DB__URL` и `DB__ECHO`; максимальный размер тела запроса — `SECURITY__BODY_LIMIT_BYTES`.

В Postman настройте переменные `baseUrl` (`http://127.0.0.1:8888`) и `bearerToken`. JWT должен содержать UUID в `sub`, одну из ролей `admin`/`teacher`/`student`, а также совпадающие с настройками `iss` и `aud`.

## Миграции и наполнение базы

```bash
uv run alembic upgrade head
uv run python -m scripts.seed --reset
```

Скрипт `scripts/seed.py` создаёт два курса, задания, записи студентов, сдачу с проверкой и событие в outbox, а затем печатает готовые JWT для `admin`, `teacher` и `student`. Скрипт использует `DB__URL` из `.env` и применяет Unit of Work.

Переключение между ревизиями:

```bash
uv run alembic current
uv run alembic history
uv run alembic downgrade -1
uv run alembic upgrade head
uv run alembic downgrade base
uv run alembic upgrade head
```

## Обнаружение и устранение N+1

Ленивая загрузка коллекции в цикле даёт запрос на каждый курс — классический N+1. В async-коде это выражается в лишних обращениях при `await course.awaitable_attrs.assignments`.

```bash
uv run python -m scripts.demo_n_plus_one
```

Скрипт печатает два числа:

- `1 + N` SQL-запросов при ленивой загрузке;
- `2` SQL-запроса при `selectinload(Course.assignments)`.

В рабочем коде используются методы `SqlAlchemyCourseRepository.list_with_assignments()` и `get_with_assignments()`: они загружают коллекцию одним дополнительным запросом. Регрессия проверяется тестом `tests/test_orm.py::test_lazy_loading_causes_n_plus_one_and_selectin_fixes_it`.

## Проверки

```bash
uv run pytest
uv run python -m scripts.check_fake_service
uv run ruff check ./src ./tests ./migrations
uv run black --check ./src ./tests ./migrations ./generated
uv run isort ./src ./tests ./migrations ./generated --check
uv run mypy ./src ./tests --config-file pyproject.toml
uv run pylint ./src --rcfile pyproject.toml
```

## Генерация каркаса API

Спецификация хранится в `openapi.yaml`; Postman использует её копию в `postman/specs/Course service/openapi.yaml`.
Для обновления справочного каркаса из контракта:

```bash
uvx --no-cache --from fastapi-code-generator==0.8.1 --with typing-extensions==4.15.0 --with pydantic==2.13.5 fastapi-codegen --input openapi.yaml --output generated --output-model-type pydantic_v2.BaseModel
```

Рабочие маршруты и модели находятся в `src`; сгенерированный каталог является каркасом и не импортируется приложением.


## Lab 06 — интеграции Materials Storage и Artefacts

Правила взаимодействия с двумя внешними сервисами зафиксированы в [`docs/integrations.md`](docs/integrations.md); код реализует именно эти правила.

| Сервис | Назначение | Env | Вебхук |
| --- | --- | --- | --- |
| **Materials Storage** | Асинхронная публикация материалов преподавателя | `MATERIALS__URL` | `POST /api/v1/webhooks/materials`, `MATERIALS__WEBHOOK_SECRET` |
| **Artefacts** | Асинхронная загрузка артефактов сдачи | `ARTIFACTS__URL` | `POST /api/v1/webhooks/artifacts`, `ARTIFACTS__WEBHOOK_SECRET` |

Других прямых HTTP-интеграций нет: `bff`, `code-coordinator` и `plagiarism-service` остаются пустыми, AUTO-проверка — локальная симуляция.

### Как это работает

1. `POST /api/v1/assignments/{id}/materials` или `POST /api/v1/submissions/{id}/artifacts` создаёт job, отправляет запрос во внешний сервис и сразу возвращает `202` с `job_id`. Большие данные не ждём.
2. Внешний сервис сохраняет файл и присылает подписанный вебхук на отдельный endpoint своего сервиса.
3. course-service проверяет HMAC, окно времени и `event_id`, обновляет job и `materials_url` / `artifacts_url`.
4. Если вебхук не пришёл за `*__RECONCILE_AFTER_SECONDS`, фоновый `IntegrationReconciler` запрашивает `GET /materials/{operation_id}` или `GET /artifacts/{operation_id}` и завершает job. Это защита от потери вебхука.

### ACL и надёжность

- Порты application: `MaterialsGateway`, `ArtifactsGateway`.
- HTTP-адаптеры: `src/infrastructure/http/materials.py`, `src/infrastructure/http/artifacts.py`. Они преобразуют доменные команды в JSON внешнего API и обратно, валидируют ответы и не пропускают внешние форматы в бизнес-логику.
- `ResilientHttpClient`: **Timeout** на попытку, **Retry** с экспоненциальным backoff и jitter, **Circuit Breaker**, **Bulkhead**. Порядок: Bulkhead → Circuit Breaker → Timeout → запрос → Retry.
- Параметры каждого сервиса задаются отдельно в env и сведены в таблицу в `docs/integrations.md`.

### Проверка

```bash
# все сценарии fake_service: 200, 500, delay, broken content, broken stream, падение процесса
uv run python -m scripts.check_fake_service
```

Тесты надёжности, ACL и HMAC: `tests/test_external.py`. Тесты асинхронных загрузок, раздельных вебхуков и сверки потерянных вебхуков: `tests/test_webhooks.py`.
