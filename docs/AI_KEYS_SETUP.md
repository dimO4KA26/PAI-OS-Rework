# AI_KEYS_SETUP — бесплатные ключи и секреты

Все сервисы ниже имеют бесплатные тиры. Платить не нужно. Ключи — секреты:
не коммитьте их, не вставляйте в чат и не публикуйте на скриншотах.

Итог — заполнить `.env` (локально) или `/etc/pai-os/backend.env` (на сервере).
Шаблон — [.env.example](../.env.example).

---

## 1. Gemini Flash (основной текст, зрение, поиск)

1. Откройте https://aistudio.google.com/apikey (вход через Google-аккаунт).
2. **Create API key** → выберите проект (или создайте новый) → **Copy**.
3. Вставьте в `.env`:

```env
GEMINI_API_KEY=ваш_ключ
```

Модель по умолчанию — `gemini-flash-latest`. Если Google переименует модель,
поправьте `AI_TEXT_MODEL` / `AI_VISION_MODEL` / `AI_SEARCH_MODEL` на актуальный
бесплатный ID (например, `gemini-2.5-flash`).

## 2. Groq Whisper (транскрибация аудио)

1. Откройте https://console.groq.com/keys и войдите.
2. **Create API Key** → назовите ключ → **Copy**.
3. Вставьте:

```env
GROQ_API_KEY=ваш_ключ
```

Модель по умолчанию — `whisper-large-v3-turbo`. Бесплатный лимит Groq обычно
покрывает личное использование; при исчерпании лимита сработает fallback.

## 3. OpenRouter (опциональный fallback)

1. Откройте https://openrouter.ai/keys → **Create Key**.
2. Вставьте:

```env
OPENROUTER_API_KEY=ваш_ключ
AI_FALLBACK_PROVIDER=openrouter
AI_FALLBACK_MODEL=openrouter/free
```

`openrouter/free` — автоматический выбор бесплатной модели. Для конкретной
модели укажите её ID (например, `google/gemini-2.0-flash-exp:free`). Для аудио
можно задать `AI_AUDIO_FALLBACK_MODEL`, если у fallback есть транскрибация.

## 4. TMDB (опционально, постеры и описания фильмов)

1. Откройте https://www.themoviedb.org/settings/api и войдите.
2. Создайте API-ключ (Developer → заполнить форму) → скопируйте **API Key (v3 auth)**.
3. Вставьте:

```env
TMDB_API_KEY=ваш_ключ
```

Без ключа фильмы работают, но постеры/описания не подтягиваются (без выдуманных
данных).

## 5. Telegram-бот

1. В Telegram откройте **@BotFather** → `/newbot`.
2. Задайте имя и username (username должен заканчиваться на `bot`).
3. BotFather выдаст токен вида `123456789:AAF...` — это `TELEGRAM_BOT_TOKEN`.

```env
TELEGRAM_BOT_TOKEN=123456789:AAF...
```

### Кнопка Mini App

- @BotFather → `/mybots` → выберите бота → **Bot Settings** → **Menu Button** →
  **Configure menu button** → укажите `https://pai.example.com`.
- Либо прямая ссылка после привязки веб-приложения: `https://t.me/<bot_username>/<app>`.

## 6. OWNER_TELEGRAM_ID

Ваш числовой ID в Telegram:

- напишите **@userinfobot** — он ответит `Id: 123456789`;
- либо отправьте боту любое сообщение и выполните:

```bash
curl -s "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/getUpdates" | grep -o '"id":[0-9]*' | head
```

```env
OWNER_TELEGRAM_ID=123456789
```

Без этого ID доступ к API и боту закрыт (fail-closed).

## 7. WEBHOOK_SECRET

Случайный секрет для защиты `/webhook`:

```bash
openssl rand -hex 32
```

```env
WEBHOOK_SECRET=<результат команды>
```

## 8. Соберите .env

Локально (`.env` в корне репозитория):

```env
APP_ENV=development
TIMEZONE=Europe/Chisinau
PUBLIC_BASE_URL=
TELEGRAM_BOT_TOKEN=123456789:AAF...
OWNER_TELEGRAM_ID=123456789
WEBHOOK_SECRET=...
GEMINI_API_KEY=...
GROQ_API_KEY=...
OPENROUTER_API_KEY=...
AI_FALLBACK_PROVIDER=openrouter
AI_FALLBACK_MODEL=openrouter/free
TMDB_API_KEY=
VIDEO_CONCURRENCY=1
```

На сервере — `/etc/pai-os/backend.env`, обязательно с правами 600:

```bash
sudo install -m 600 /opt/pai-os/.env.example /etc/pai-os/backend.env
sudoedit /etc/pai-os/backend.env
```

Для production добавьте `APP_ENV=production` и `PUBLIC_BASE_URL=https://pai.example.com`
(адрес используется для регистрации вебхука Telegram).

## 9. Проверка

```bash
# локально
cd backend && uvicorn app.main:app --reload
curl -s http://127.0.0.1:8000/api/health

# на сервере
sudo systemctl restart pai-os-backend
curl -fsS https://pai.example.com/api/health
```

Затем напишите боту `/help` — он должен ответить. Откройте Mini App через кнопку
меню: вкладка «Сегодня» загрузится, внизу видна версия `v1.0.0 ·· <sha>`.

## 10. Если ключ утёк

1. Немедленно отзовите ключ в консоли сервиса (Google AI Studio / Groq /
   OpenRouter / TMDB) и выпустите новый.
2. Замените значение в `.env`/`backend.env`, перезапустите сервис.
3. В Telegram — `/revoke` у @BotFather для токена бота.
