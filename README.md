# Fitness Tracker API
### ДЗ-05: Кеширование и Rate Limiting | Вариант 14

REST API для фитнес-трекера с реализованным кешированием (Redis) и rate limiting на базе алгоритма Sliding Window Counter.

---

## Быстрый старт

```bash
# Клонируйте репозиторий
git clone <repo-url>
cd fitness-tracker

# Запуск через Docker Compose (Redis + API + RedisInsight)
docker compose up --build

# API доступен на:  http://localhost:8000
# Swagger UI:       http://localhost:8000/docs
# RedisInsight:     http://localhost:8001
```

---

## Структура проекта

```
fitness-tracker/
├── app/
│   ├── main.py                  # FastAPI приложение, lifecycle hooks
│   ├── models/
│   │   └── models.py            # SQLAlchemy модели (User, Exercise, Workout)
│   ├── routers/
│   │   ├── users.py             # CRUD пользователей + кеш
│   │   ├── exercises.py         # CRUD упражнений + кеш
│   │   └── workouts.py          # Тренировки, история, статистика + кеш
│   ├── cache/
│   │   └── redis_client.py      # Redis клиент, helpers, TTL-константы
│   └── middleware/
│       └── rate_limit.py        # Sliding Window Counter middleware
├── Dockerfile
├── docker-compose.yaml
├── requirements.txt
├── performance_design.md        # Проектное решение по кешированию и RL
└── README.md
```

---

## API Endpoints

### Пользователи

| Метод | URL | Описание | Кеш |
|---|---|---|---|
| POST | `/api/v1/users/` | Создать пользователя | Инвалидирует поиск |
| GET | `/api/v1/users/login/{login}` | Найти по логину | ✅ TTL 10 мин |
| GET | `/api/v1/users/search?first_name=&last_name=` | Поиск по маске | ✅ TTL 10 мин |
| PUT | `/api/v1/users/{id}` | Обновить пользователя | Инвалидирует кеш |

### Упражнения

| Метод | URL | Описание | Кеш |
|---|---|---|---|
| POST | `/api/v1/exercises/` | Создать упражнение | Инвалидирует список |
| GET | `/api/v1/exercises/` | Список всех упражнений | ✅ TTL 1 час |
| GET | `/api/v1/exercises/{id}` | Получить упражнение | ✅ TTL 1 час |

### Тренировки

| Метод | URL | Описание | Кеш |
|---|---|---|---|
| POST | `/api/v1/workouts/` | Создать тренировку | Инвалидирует историю |
| POST | `/api/v1/workouts/{id}/exercises` | Добавить упражнение | Инвалидирует историю |
| GET | `/api/v1/workouts/history/{user_id}` | История тренировок | ✅ TTL 2 мин |
| GET | `/api/v1/workouts/stats/{user_id}?date_from=&date_to=` | Статистика за период | ✅ TTL 5 мин |

---

## Реализованные оптимизации

### Кеширование (Redis, Cache-Aside)

**Endpoint 1: `GET /exercises/`**
- Стратегия: Read-Through + Write-Invalidate
- TTL: 3600 с (каталог почти не меняется)
- Инвалидация: при создании нового упражнения

**Endpoint 2: `GET /users/search`**
- Стратегия: Cache-Aside
- TTL: 600 с
- Инвалидация по паттерну при изменении данных пользователей

**Endpoint 3: `GET /workouts/stats/{user_id}`**
- Стратегия: Cache-Aside
- TTL: 300 с (допустима задержка для аналитики)
- Самый дорогой endpoint — агрегация экономит 100–500 ms

### Rate Limiting (Sliding Window Counter)

Middleware применяется ко всем `/api/v1/*` маршрутам.

```
/users/search     → 30 req/60s   (защита дорогого поиска)
/workouts/stats   → 20 req/60s   (защита агрегации)
/users            → 60 req/60s
/workouts         → 60 req/60s
/exercises        → 100 req/60s
default           → 120 req/60s
```

При превышении лимита:
```http
HTTP 429 Too Many Requests
X-RateLimit-Limit: 30
X-RateLimit-Remaining: 0
X-RateLimit-Reset: 1716900072
Retry-After: 12
```

---

## Примеры запросов

```bash
# Создать пользователя
curl -X POST http://localhost:8000/api/v1/users/ \
  -H "Content-Type: application/json" \
  -d '{"login":"iivanov","first_name":"Ivan","last_name":"Ivanov","email":"ii@test.com"}'

# Поиск по маске (результат кешируется)
curl "http://localhost:8000/api/v1/users/search?last_name=Ivan"

# Создать упражнение
curl -X POST http://localhost:8000/api/v1/exercises/ \
  -H "Content-Type: application/json" \
  -d '{"name":"Bench Press","muscle_group":"chest"}'

# Создать тренировку
curl -X POST http://localhost:8000/api/v1/workouts/ \
  -H "Content-Type: application/json" \
  -d '{"user_id":1,"title":"Chest day","duration_minutes":60}'

# Статистика за период
curl "http://localhost:8000/api/v1/workouts/stats/1?date_from=2024-01-01&date_to=2024-12-31"
```

---

## Технологии

- **FastAPI** — REST framework
- **Redis 7** — кеш и хранилище счётчиков rate limiting
- **SQLAlchemy** — ORM (модели)
- **Docker / docker-compose** — контейнеризация
- **RedisInsight** — мониторинг Redis (порт 8001)
