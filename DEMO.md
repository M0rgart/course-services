# Запуск и демонстрация Course Services

Инструкция для запуска проекта из корня репозитория. Для запуска нужны Docker Desktop с поддержкой
Docker Compose и PowerShell.

## Запуск проекта

Если файла `.env` ещё нет, создайте его из шаблона:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Для локального запуска замените демонстрационные значения секретов в `.env`. Затем из корня проекта
соберите образы и запустите сервисы:

```powershell
docker compose up -d --build
docker compose ps
Start-Process http://localhost:8000/docs
```

Compose поднимает Course Service, Redis, Celery worker и Celery beat. API доступен на
<http://localhost:8000>, Swagger UI — на <http://localhost:8000/docs>, проверка готовности — на
<http://localhost:8000/service>.

По умолчанию приложение использует SQLite. Для PostgreSQL укажите в корневом `.env`
`DB__URL=postgresql+asyncpg://course:course@postgres:5432/course` и пересоздайте контейнеры командой
`docker compose up -d --build`. PostgreSQL уже входит в Compose; миграции выполняются автоматически.

Полезные команды управления:

```powershell
# Посмотреть логи API
docker compose logs -f course-service

# Остановить контейнеры, сохранив данные в Docker volumes
docker compose down

# Остановить контейнеры и удалить данные базы и Redis
docker compose down -v
```

## Демонстрация проекта

Следующий блок заполняет базу учебными данными, проверяет состояние API и показывает запросы к курсам,
заданиям и сдачам. Выполняйте команды из корня репозитория после запуска Compose. Параметр `--reset`
перезаписывает демонстрационные данные в базе.

Перед вводом русскоязычных команд в Windows PowerShell 5.1 включите UTF-8 в текущем окне:

```powershell
chcp 65001 > $null
$utf8 = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
```

Это нужно сделать до ввода русских строк, иначе PowerShell может заменить их на `?` ещё до
отправки в API. Для JSON-запросов ниже также явно указан `charset=utf-8`.

```powershell
# Создать демонстрационные курсы, задания, сдачу и проверку
docker compose exec course-service python -m scripts.seed --reset

# Откройте вывод предыдущей команды и скопируйте оттуда JWT для student.
# Токены действуют 8 часов.
$baseUrl = "http://localhost:8000"
$studentToken = Read-Host "Вставьте JWT для student"
$headers = @{ Authorization = "Bearer $studentToken" }

# Проверить готовность сервиса (авторизация не нужна)
Invoke-RestMethod -Uri "$baseUrl/service" | ConvertTo-Json -Depth 10

# Посмотреть курсы, на которые записан студент
Invoke-RestMethod -Uri "$baseUrl/api/v1/courses" -Headers $headers |
    ConvertTo-Json -Depth 10

# Посмотреть доступные студенту задания
Invoke-RestMethod -Uri "$baseUrl/api/v1/assignments" -Headers $headers |
    ConvertTo-Json -Depth 10

# Посмотреть сдачи студента
Invoke-RestMethod -Uri "$baseUrl/api/v1/submissions" -Headers $headers |
    ConvertTo-Json -Depth 10
```

Интерактивную демонстрацию остальных операций (создание курса и задания, отправку решения,
асинхронные загрузки материалов и артефактов) можно провести в Swagger UI: откройте
<http://localhost:8000/docs>, нажмите **Authorize** и вставьте JWT из вывода seed-скрипта. Для
операций используйте роль, указанную в описании endpoint; например, `admin` для управления курсами,
`teacher` для заданий и `student` для сдачи решения. Seed-скрипт печатает токены для всех трёх ролей.

### Демонстрация: преподаватель

Преподаватель работает со своим курсом: создаёт задание и обновляет проверку уже отправленной работы.
Выполняйте после `seed --reset`; идентификаторы ниже принадлежат демонстрационным данным seed-скрипта.

```powershell
$baseUrl = "http://localhost:8000"
$teacherToken = Read-Host "Вставьте JWT для teacher"
$teacherHeaders = @{
    Authorization = "Bearer $teacherToken"
    "Idempotency-Key" = [guid]::NewGuid().ToString()
}
$courseId = "10000000-0000-0000-0000-000000000001"
$submissionId = "30000000-0000-0000-0000-000000000001"
$today = (Get-Date).ToString("yyyy-MM-dd")
$deadline = (Get-Date).AddDays(7).ToString("yyyy-MM-dd")

# Создать задание в курсе преподавателя
$assignment = Invoke-RestMethod -Method Post -Uri "$baseUrl/api/v1/assignments" `
    -Headers $teacherHeaders -ContentType "application/json; charset=utf-8" -Body (@{
        title = "Демонстрационное задание преподавателя"
        description = "Практика работы с API Course Service"
        course_id = $courseId
        submit_limit = 3
        date_start = $today
        date_end = $deadline
        materials_url = "https://example.test/materials/demo"
    } | ConvertTo-Json)
$assignment | ConvertTo-Json -Depth 10

# Оставить обратную связь по отправленной студентом работе
$reviewHeaders = @{ Authorization = "Bearer $teacherToken" }
Invoke-RestMethod -Method Patch -Uri "$baseUrl/api/v1/submissions/$submissionId/review" `
    -Headers $reviewHeaders -ContentType "application/json; charset=utf-8" -Body (@{
        mark = 98
        feedback = "Отличная работа: все требования выполнены."
    } | ConvertTo-Json) | ConvertTo-Json -Depth 10
```

### Демонстрация: администратор

Администратор создаёт курс и записывает на него студента. Для примера используется ID преподавателя
из seed-данных, а ID студента генерируется заново при каждом запуске.

```powershell
$baseUrl = "http://localhost:8000"
$adminToken = Read-Host "Вставьте JWT для admin"
$adminHeaders = @{
    Authorization = "Bearer $adminToken"
    "Idempotency-Key" = [guid]::NewGuid().ToString()
}
$teacherId = "00000000-0000-0000-0000-000000000002"
$studentId = [guid]::NewGuid().ToString()

# Создать курс и сохранить его ID для записи студента
$course = Invoke-RestMethod -Method Post -Uri "$baseUrl/api/v1/courses" `
    -Headers $adminHeaders -ContentType "application/json; charset=utf-8" -Body (@{
        title = "Демонстрационный курс администратора"
        description = "Курс создан администратором для демонстрации управления обучением."
        teacher_id = $teacherId
        status = "ACTIVE"
    } | ConvertTo-Json)
$course | ConvertTo-Json -Depth 10

# Записать студента на созданный курс (для POST нужен новый ключ идемпотентности)
$enrollmentHeaders = @{
    Authorization = "Bearer $adminToken"
    "Idempotency-Key" = [guid]::NewGuid().ToString()
}
Invoke-RestMethod -Method Post `
    -Uri "$baseUrl/api/v1/courses/$($course.id)/students/$studentId" `
    -Headers $enrollmentHeaders

# Проверить список записанных студентов
Invoke-RestMethod -Uri "$baseUrl/api/v1/courses/$($course.id)/students" `
    -Headers @{ Authorization = "Bearer $adminToken" } | ConvertTo-Json -Depth 10
```

Сервисы `bff`, `code-coordinator` и `plagiarism-service` в текущем проекте являются каркасами и в
этом сценарии не запускаются. Дополнительные сведения об API находятся в
[`course-service/README.md`](course-service/README.md), спецификация — в
[`course-service/openapi.yaml`](course-service/openapi.yaml).

## Запуск тестов

Команды выполняются из корня репозитория. Для подготовки окружения нужны `uv` и Docker: тесты
`integration` запускают Redis через Testcontainers.

Запустить все тесты:

```powershell
uv run --directory course-service --group test pytest
```

Для запуска по типу используйте метки `unit`, `api`, `database` или `integration`. В выборочных
запусках coverage отключён, поскольку порог покрытия проверяется на полном наборе:

```powershell
# Модульные тесты
uv run --directory course-service --group test pytest -m unit --no-cov

# Тесты HTTP API
uv run --directory course-service --group test pytest -m api --no-cov

# Тесты ORM и базы данных
uv run --directory course-service --group test pytest -m database --no-cov

# Интеграционные тесты с Testcontainers (требуется Docker)
uv run --directory course-service --group test pytest -m integration --no-cov
```
