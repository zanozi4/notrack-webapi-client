# notrack-webapi-client

Неофициальный Python-клиент и локальный REST API-сервер для работы с веб-API `https://notrack.ai/ru/chat` как с обычным API. Репозиторий: https://github.com/zanozi4/notrack-webapi-client

> ⚠️ Это неофициальный reverse-engineered клиент. Он не связан с notrack.ai. Эндпоинты и формат ответов могут измениться со стороны сайта. Используйте на свой страх и риск.

Небольшой локальный проект (без внешних зависимостей) для работы с `https://notrack.ai/ru/chat` как с обычным API.

Что умеет:
- получить список чатов
- создать новый чат (отправка первого сообщения)
- отправить сообщение в существующий чат
- получить сообщения чата
- удалить чат
- регенерировать последний ответ AI в чате
- редактировать конкретное сообщение пользователя (по `message_id`) с перегенерацией ответа от этой точки

Проект сделан в двух слоях:
- `src/notrack_client.py` — Python-клиент к неофициальному web API notrack.ai
- `src/server.py` — локальный HTTP API-сервер (удобно дергать из любых языков/скриптов)

## Как это работает (коротко)

Сайт использует анонимную cookie-сессию (`uid`) и web endpoint'ы:
- `GET /api/chats` — список чатов
- `GET /api/chat?id=<chat_id>&limit=50` — чат и сообщения
- `DELETE /api/chat?id=<chat_id>` — удалить чат
- `POST /api/dispatch` — отправка сообщения (SSE-ответ со стриминг-событиями)

Клиент сам:
- хранит cookie-сессию в `data/session.json`
- парсит SSE (`chat_meta`, `delta`, `message`, `done`, `error`)
- возвращает нормальный JSON-результат

## Требования

- Python 3.10+ (проверялось на Python 3.15)

Внешние пакеты не нужны.

## Структура

```text
.
├─ src/
│  ├─ notrack_client.py   # клиент к notrack.ai
│  └─ server.py           # локальный HTTP API-сервер
├─ examples/
│  └─ client_example.py   # пример прямого использования клиента
├─ data/                  # сюда создаётся session.json (в .gitignore)
├─ requirements.txt
├─ LICENSE
└─ README.md
```

## Быстрый старт (как библиотека/клиент)

```powershell
python examples/client_example.py
```

Пример в коде:

```python
from src.notrack_client import NotrackClient

client = NotrackClient(session_path="data/session.json")

# создать чат
created = client.create_chat("Привет! Ответь коротко")
chat_id = created["chat_id"]
print(created["reply"])

# написать в чат
r = client.send_message("Продолжай", chat_id=chat_id)
print(r["reply"])

# список чатов
print(client.list_chats())

# сообщения чата
print(client.get_chat(chat_id, limit=50))

# удалить чат
print(client.delete_chat(chat_id))
```

## Запуск локального API-сервера

```powershell
python src/server.py
```

По умолчанию поднимется на `http://127.0.0.1:8787`.

Можно поменять через env:

```powershell
$env:HOST="127.0.0.1"; $env:PORT="8787"; python src/server.py
```

## HTTP API локального сервера

### Проверка статуса
`GET /health`

Пример:
```bash
curl http://127.0.0.1:8787/health
```

### Список чатов
`GET /chats`

```bash
curl http://127.0.0.1:8787/chats
```

### Создать чат (первое сообщение)
`POST /chats`

Body:
```json
{
  "message": "Привет! Кто ты?",
  "model": "gpt-4o-mini",
  "mode": "usual",
  "persona": "default",
  "max_turns": 3
}
```

```bash
curl -X POST http://127.0.0.1:8787/chats ^
  -H "Content-Type: application/json" ^
  -d "{\"message\":\"Привет! Ответь одним словом: pong\"}"
```

Ответ содержит `chat_id` и финальный `reply`.

### Получить чат (метаданные + сообщения)
`GET /chats/{chat_id}?limit=50`

```bash
curl "http://127.0.0.1:8787/chats/<CHAT_ID>?limit=50"
```

### Получить только сообщения (удобный вариант)
`GET /chats/{chat_id}/messages?limit=50`

```bash
curl "http://127.0.0.1:8787/chats/<CHAT_ID>/messages?limit=50"
```

### Отправить сообщение в чат
`POST /chats/{chat_id}/messages`

Body:
```json
{
  "message": "Продолжай"
}
```

```bash
curl -X POST http://127.0.0.1:8787/chats/<CHAT_ID>/messages ^
  -H "Content-Type: application/json" ^
  -d "{\"message\":\"Ответь одним словом: ок\"}"
```

### Регенерация последнего ответа AI
`POST /chats/{chat_id}/regenerate`

Тело можно не передавать (или передать `message` как подсказку; по умолчанию отправляется служебный prompt).

```bash
curl -X POST http://127.0.0.1:8787/chats/<CHAT_ID>/regenerate ^
  -H "Content-Type: application/json" ^
  -d "{}"
```

### Редактирование конкретного сообщения пользователя (и перегенерация от него)
`PUT /chats/{chat_id}/messages/{message_id}` (также поддерживается `PATCH`)

`message_id` нужно взять из `GET /chats/{chat_id}` (у сообщений пользователя `type: "user"`).

```bash
curl -X PUT http://127.0.0.1:8787/chats/<CHAT_ID>/messages/<MESSAGE_ID> ^
  -H "Content-Type: application/json" ^
  -d "{\"message\":\"Новый текст моего сообщения\"}"
```

Важно: это повторяет поведение сайта — сообщение пользователя заменяется, а ответ генерируется заново от этой точки (ветка после него переписывается).

### Удалить чат
`DELETE /chats/{chat_id}`

```bash
curl -X DELETE http://127.0.0.1:8787/chats/<CHAT_ID>
```

## Формат ответа при отправке сообщения

`POST /chats` и `POST /chats/{id}/messages` возвращают:

```json
{
  "ok": true,
  "status": 200,
  "chat_id": "...",
  "reply": "текст ответа",
  "events": [ "...сырой список SSE событий..." ],
  "error": null
}
```

Это удобно для отладки: если нужно, можно смотреть сырой `events`.

## Примечания / ограничения

- Авторизация не требуется, но сессия привязана к cookie `uid` (хранится в `data/session.json`).
- Поддержаны базовые операции чата (список/чтение/создание/отправка/удаление/регенерация/редактирование сообщения пользователя).
- Голос и анализ изображений намеренно не реализованы.
- Сайт может менять внутренние поля/формат SSE — тогда потребуется обновить парсер/клиент.
- Для отправки используется `mode=usual` по умолчанию (как обычный чат).
- `edit`/`regenerate` зависят от поведения notrack.ai (как в веб-интерфейсе) и могут возвращать `429` при частых запросах.

## Проверка

Синтаксис:
```powershell
python -m py_compile src/notrack_client.py src/server.py
```

Быстрый smoke-тест делался реальным запросом к notrack.ai (создание чата, отправка сообщения, чтение, удаление) — прошло.
