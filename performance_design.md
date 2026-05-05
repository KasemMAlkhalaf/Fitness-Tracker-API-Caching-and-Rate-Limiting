# Performance Design: Caching & Rate Limiting
## Fitness Tracker API — Вариант 14

---

## 1. Анализ производительности

### Hot Paths (часто вызываемые операции)

| Endpoint | Причина высокой нагрузки |
|---|---|
| `GET /exercises/` | Каждая форма добавления тренировки загружает весь каталог |
| `GET /users/search` | Поиск по маске — полный скан таблицы пользователей |
| `GET /workouts/history/{user_id}` | Главная страница профиля; вызывается при каждом открытии |
| `GET /workouts/stats/{user_id}` | Агрегация за период — группировка + несколько JOIN-ов |

### Медленные операции

- **Поиск по маске имени/фамилии** — LIKE '%mask%' не использует индексы B-Tree; при большой БД требует seq scan.
- **Статистика тренировок за период** — агрегация через junction-таблицу `workout_exercises` + фильтрация по дате.
- **Получение каталога упражнений** — возвращает все строки таблицы каждый раз; без кеша = полный table scan.

### Требования к производительности

| Метрика | Цель |
|---|---|
| Время отклика (p95) | < 200 ms |
| Время отклика для статистики | < 500 ms |
| Пропускная способность | 500 RPS пиковая |
| Cache hit rate (цель) | > 80% для каталога упражнений |
| Uptime | 99.9% |

---

## 2. Стратегия кеширования

### Выбранные данные для кеширования

#### 2.1 Каталог упражнений (`GET /exercises/`)

**Стратегия: Read-Through + Write-Invalidate**

Каталог упражнений — это справочник с редкими изменениями. При каждом добавлении нового упражнения кеш списка инвалидируется. Отдельные упражнения кешируются по `id`.

**TTL: 3600 секунд (1 час)**

Обоснование: упражнения создаются редко (раз в несколько дней), данные практически статичные. Длинный TTL гарантирует высокий hit rate.

**Ключи кеша:**
```
exercises:list          — полный список
exercises:{id}          — отдельное упражнение
```

**Инвалидация:**
- При `POST /exercises/` → удаляем `exercises:list`.
- Отдельные записи живут до истечения TTL (изменение упражнения редко).

#### 2.2 Поиск пользователей (`GET /users/search`)

**Стратегия: Cache-Aside (Lazy Loading)**

Результаты поиска кешируются по параметрам запроса. При создании или изменении пользователя все ключи поиска инвалидируются паттерном.

**TTL: 600 секунд (10 минут)**

Обоснование: пользователи создаются редко, но чаще упражнений. 10 минут — компромисс между актуальностью и нагрузкой.

**Ключи кеша:**
```
users:search:{first_name}:{last_name}
users:login:{login}
```

**Инвалидация:**
- При `POST /users/` → `cache_delete_pattern("users:search:*")`
- При `PUT /users/{id}` → удаляем конкретные ключи + паттерн поиска

#### 2.3 История тренировок (`GET /workouts/history/{user_id}`)

**Стратегия: Cache-Aside**

Пагинированный список. TTL короткий, так как новые тренировки добавляются активно.

**TTL: 120 секунд (2 минуты)**

**Ключи кеша:**
```
workouts:history:{user_id}:{limit}:{offset}
```

**Инвалидация:**
- При `POST /workouts/` → `cache_delete_pattern("workouts:history:{user_id}:*")`
- При `POST /workouts/{id}/exercises` → аналогично

#### 2.4 Статистика тренировок (`GET /workouts/stats/{user_id}`)

**Стратегия: Cache-Aside**

Самый дорогой endpoint — агрегация. Допускается небольшая задержка в актуальности данных.

**TTL: 300 секунд (5 минут)**

**Ключи кеша:**
```
workouts:stats:{user_id}:{date_from}:{date_to}
```

**Инвалидация:**
- При добавлении тренировки или упражнения к тренировке → `cache_delete_pattern("workouts:stats:{user_id}:*")`

### Сводная таблица TTL

| Данные | TTL | Стратегия | Обоснование |
|---|---|---|---|
| Каталог упражнений | 3600 с | Read-Through + Invalidate | Статичный справочник |
| Пользователь по логину | 600 с | Cache-Aside | Стабильные данные |
| Результаты поиска | 600 с | Cache-Aside | Редко меняются |
| История тренировок | 120 с | Cache-Aside | Активно обновляется |
| Статистика | 300 с | Cache-Aside | Дорогая агрегация, допустима задержка |

### Конфигурация Redis

```
maxmemory 256mb
maxmemory-policy allkeys-lru
```

При переполнении Redis вытесняет наименее используемые ключи (LRU), что хорошо сочетается с нашей моделью — горячие данные остаются в кеше.

---

## 3. Стратегия Rate Limiting

### Алгоритм: Sliding Window Counter

Выбран алгоритм **Sliding Window Counter** как компромисс между точностью и потреблением памяти.

**Сравнение алгоритмов:**

| Алгоритм | Точность | Память | Пиковые запросы |
|---|---|---|---|
| Fixed Window Counter | Средняя (двойной пик на границе) | O(1) | Уязвим к burst |
| Token Bucket | Высокая | O(1) на клиента | Допускает burst |
| Sliding Window Log | Идеальная | O(n запросов) | Точный, дорогой |
| **Sliding Window Counter** | Высокая | O(2) на клиента | Хороший баланс |

**Реализация:** два Redis-ключа на клиента (текущее и предыдущее окно). Взвешенная формула:

```
estimated = prev_count × (1 - elapsed/window) + cur_count
```

### Лимиты по endpoint

| Endpoint | Лимит | Окно | Причина |
|---|---|---|---|
| `GET /users/search` | 30 req | 60 s | Дорогой seq scan |
| `GET /workouts/stats` | 20 req | 60 s | Тяжёлая агрегация |
| `GET/POST /users` | 60 req | 60 s | Стандартный CRUD |
| `GET/POST /workouts` | 60 req | 60 s | Стандартный CRUD |
| `GET/POST /exercises` | 100 req | 60 s | Лёгкие чтения |
| Default | 120 req | 60 s | Общий фолбек |

### HTTP-заголовки ответа

При каждом запросе возвращаются:

```http
X-RateLimit-Limit: 60
X-RateLimit-Remaining: 43
X-RateLimit-Reset: 1716900060
```

При превышении лимита:

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 12
X-RateLimit-Limit: 30
X-RateLimit-Remaining: 0
X-RateLimit-Reset: 1716900072
```

---

## 4. Анализ влияния на производительность

### Кеширование

**Без кеша:** каждый запрос `GET /exercises/` → SQL SELECT * FROM exercises → ~20–50 ms.

**С кешем (после warm-up):** Redis GET → ~0.5–2 ms. Ускорение в 10–25 раз.

**Статистика:** без кеша агрегация за год может занять 200–800 ms. С кешем — 1–2 ms.

**Снижение нагрузки на БД:** при hit rate 80% количество запросов к PostgreSQL снижается в 5 раз.

### Rate Limiting

- Защита от случайных петель (клиент в бесконечном цикле) и намеренных DDoS-атак.
- Гарантирует справедливое распределение ресурсов между клиентами.
- Снижает вероятность перегрузки дорогих endpoint-ов (`/stats`, `/search`).

---

## 5. Метрики мониторинга

### Cache Metrics

```
cache_hit_rate = hits / (hits + misses)           # цель: > 80%
cache_miss_latency_ms                              # время при промахе
cache_set_count                                    # частота записи
cache_invalidation_count                           # частота инвалидации
```

**Измерение hit rate в Redis:**

```bash
redis-cli info stats | grep -E "keyspace_hits|keyspace_misses"
# hit_rate = keyspace_hits / (keyspace_hits + keyspace_misses)
```

### Rate Limit Metrics

```
rate_limit_rejected_total          # 429-ответов в минуту
rate_limit_rejected_by_endpoint    # распределение по endpoint
```

### API Metrics

```
http_request_duration_p50/p95/p99  # латентность
http_requests_total по статусу     # трафик и ошибки
db_query_duration_ms               # нагрузка на БД
```

**Рекомендуемый стек:** Prometheus + Grafana, или встроенный `/metrics` через `prometheus-fastapi-instrumentator`.

---

## 6. Стратегия инвалидации: сводка

```
Событие                    → Инвалидируемые ключи
──────────────────────────────────────────────────────
POST /users/               → users:search:*
PUT  /users/{id}           → users:login:{old}, users:search:*
POST /exercises/           → exercises:list
POST /workouts/            → workouts:history:{uid}:*, workouts:stats:{uid}:*
POST /workouts/{id}/exs    → workouts:history:{uid}:*, workouts:stats:{uid}:*
```

Pattern-инвалидация реализована через `KEYS pattern` + `DEL` в Redis. В production при большом количестве ключей рекомендуется использовать `SCAN` вместо `KEYS` для неблокирующего удаления.
