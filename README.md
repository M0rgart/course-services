# Course Services

Монорепозиторий backend-сервисов для учебной платформы.

## Сервисы

| Каталог               | Назначение                                | Состояние                                                                     |
| --------------------- | ----------------------------------------- | ----------------------------------------------------------------------------- |
| `course-service/`     | REST API курсов, заданий, сдач и проверок | Реализован на FastAPI; детали — в [README сервиса](course-service/README.md). |
| `bff/`                | Backend for Frontend                      | Каркас.                                                                       |
| `code-coordinator/`   | Координатор проверки кода                 | Каркас; course-service напрямую его не вызывает.                              |
| `plagiarism-service/` | Проверка на плагиат                       | Каркас; course-service напрямую его не вызывает.                              |

## Запуск и документация

- [Полная инструкция по запуску и демонстрации](DEMO.md): Docker Compose, API, Redis, Celery, тесты
  и анализаторы.
- [Правила внешних HTTP-интеграций](course-service/docs/integrations.md).

Для быстрого старта с Docker Desktop скопируйте `.env.example` в `.env`, замените секреты и
выполните из корня:

```powershell
docker compose up -d --build
Start-Process http://localhost:8000/docs
```