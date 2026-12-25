# PAI-OS-Rework — Personal AI OS v2

Персональная «ОС» в Telegram Mini App: задачи и привычки, Screen Time с iPhone
и Windows 11, база видео/фильмов/товаров, тренировки с ИИ-тренером, еженедельный
обзор и ИИ-сводка дня. Один владелец, один бот, один Mini App.

## Архитектура

```
backend/    FastAPI + SQLAlchemy 2 (async) + Alembic + aiogram 3 + SQLite (WAL).
            Воркеры: capture_worker, video_worker (VIDEO_CONCURRENCY=1), scheduler (60 с).
frontend/   React 19 + TypeScript + Vite + Tailwind v4 + TanStack Query.
            Собирается локально или в CI; на сервер попадает готовый dist/.
agents/     Единый агент Screen Time для Windows 11 (чистый Python, без зависимостей).
infra/      systemd-юниты, Caddy (автоматический HTTPS), egress-фильтр (nftables),
            backup.sh/restore.sh, deploy.sh.
docs/       Инструкции: AI-ключи, деплой, iPhone Shortcut, Windows-агент.
```

- Версия приложения — только из файла `VERSION` (отдаётся в `GET /api/health`,
  вшивается в frontend при сборке). `frontend/package.json` синхронизирован (есть тест).
- БД — чистая SQLite в режиме WAL, все даты UTC-aware, локальный пояс по умолчанию
  `Europe/Chisinau`.
- Авторизация: Mini App — строгий HMAC `initData` Telegram; устройства — Bearer-токен
  (в БД только SHA-256 хэш); вебхук — общий `WEBHOOK_SECRET`.
- ИИ — только бесплатные тиры: Gemini Flash (текст/зрение/поиск), Groq Whisper
  (аудио), опционально OpenRouter free как fallback.

## Локальный запуск

### Backend

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e "backend[dev]"
cp .env.example .env          # заполнить секреты, см. docs/AI_KEYS_SETUP.md
cd backend
alembic upgrade head
uvicorn app.main:app --reload # только для разработки
```

OpenAPI: http://127.0.0.1:8000/docs (в `APP_ENV=production` отключён).

### Frontend

```bash
cd frontend
npm ci
npm run dev                   # http://127.0.0.1:5173, /api проксируется на 127.0.0.1:8000
npm run build                 # продакшн-сборка в frontend/dist
npm run check                 # typecheck + lint + tests + build
```

### Переменные окружения

`.env.example` — полный шаблон без секретов. Без ключей приложение поднимается,
но ИИ-функции и бот недоступны (fail-closed). Пошаговое получение бесплатных
ключей — в [docs/AI_KEYS_SETUP.md](docs/AI_KEYS_SETUP.md).

## Развёртывание на Oracle Cloud (1 ГБ RAM)

Целевой инстанс: Always Free `VM.Standard.E2.1.Micro` (Ubuntu 24.04, 1 ГБ RAM).
Фронтенд на VM **не собирается** — только готовый `frontend/dist`.

1. Создайте VM, в security list откройте 22, 80, 443. Заведите DNS A-запись
   вида `pai.example.com` на публичный IP.
2. На VM поставьте git и склонируйте репозиторий в `/opt/pai-os`.
3. Выполните первичную настройку (swap 2 ГБ, Python venv, Caddy, egress-фильтр,
   systemd-юниты):

   ```bash
   sudo PAI_DOMAIN=pai.example.com PAI_ACME_EMAIL=you@example.com \
     bash /opt/pai-os/infra/setup_ubuntu.sh
   ```

4. Заполните секреты (chmod 600):

   ```bash
   sudo install -m 600 /opt/pai-os/.env.example /etc/pai-os/backend.env
   sudoedit /etc/pai-os/backend.env
   ```

5. На машине разработчика запустите деплой (frontend собирается здесь):

   ```bash
   DEPLOY_HOST=ubuntu@<IP> DEPLOY_USER=ubuntu infra/deploy.sh
   ```

6. Проверьте:

   ```bash
   curl -fsS https://pai.example.com/api/health
   ```

На VM работают: backend как systemd-служба `pai-os-backend` (пользователь `pai`,
`MemoryMax=512M`, без `--reload`, healthcheck на `/api/health` раз в минуту),
Caddy (HTTPS + отдача `frontend/dist` + проксирование `/api` и `/webhook`),
egress-фильтр для процесса backend. Подробности — в
[docs/PRODUCTION_CHECKLIST.md](docs/PRODUCTION_CHECKLIST.md).

## Бэкапы и восстановление

- `infra/backup.sh` — снимок через `.backup()` (безопасно для живого WAL),
  `PRAGMA integrity_check`, раздельная ротация `*.db` (14) и `*.json` (30).
  Запускается таймером ежедневно в 03:00.
- `infra/restore.sh <файл.db> [--restart]` — проверяет целостность бэкапа,
  отодвигает текущую БД и восстанавливает из копии.

```bash
sudo -u pai /opt/pai-os/infra/backup.sh
sudo bash /opt/pai-os/infra/restore.sh --restart /opt/pai-os/backups/pai-os-....db
```

## Настройка агентов (Screen Time)

Токен устройства выдаётся один раз: бот → `/device_add <название> [platform]`,
отзыв — `/device_revoke <id>`. В БД хранится только SHA-256 хэш токена.

- Windows 11: [docs/WINDOWS_AGENT.md](docs/WINDOWS_AGENT.md)
  (`.env` с `API_BASE_URL=https://pai.example.com` и `DEVICE_TOKEN`).
- iPhone Shortcut: [docs/IPHONE_SHORTCUT.md](docs/IPHONE_SHORTCUT.md)
  (HTTPS + `Authorization: Bearer <DEVICE_TOKEN>`).

Оба агента отправляют чистый JSON в `POST /api/v1/screen-time/reports`.

## iPhone Shortcut: заметки, голос и фото

Тот же Bearer-токен устройства работает и для «быстрых заметок»: текст и ссылки
уходят в очередь как обычный capture, голосовые и фото — через multipart-загрузку.
Их разбирает воркер: голос — Whisper (Groq), фото — ИИ-зрение, дальше обычная
ИИ-классификация в задачи/привычки/базу.

Действия в Shortcuts: **Get Contents of URL** (Method `POST`), заголовок
`Authorization: Bearer <DEVICE_TOKEN>`.

- **Текст или ссылка** — `POST /api/v1/captures`, body **JSON**:

  ```json
  {"source": "auto", "text": "купить хлеб завтра https://example.com/article"}
  ```

  `source: "auto"` сам определяет, что это: текст, ссылка или видео
  (TikTok / Instagram / YouTube). Ответ — `201` с `status: "pending"`.

- **Голос** — `POST /api/v1/captures/upload`, body **Form** (multipart):

  ```
  kind   = voice
  file   = <запись>          (например Запись.m4a; принимаются audio/mp4,
                              audio/x-m4a, audio/m4a, audio/aac и .m4a без
                              Content-Type; лимит 15 МБ)
  caption= необязательная подпись
  ```

- **Фото** — тот же эндпоинт: `kind=photo`, `file=<фото>` (`image/jpeg`,
  `image/png`, `image/webp`, `image/gif`, `image/heic`, `image/heif`;
  лимит 8 МБ), `caption` по желанию.

Проверка из терминала:

```bash
curl -fsS -X POST https://pai.example.com/api/v1/captures \
  -H "Authorization: Bearer $DEVICE_TOKEN" -H "Content-Type: application/json" \
  -d '{"source":"auto","text":"купить хлеб"}'

curl -fsS -X POST https://pai.example.com/api/v1/captures/upload \
  -H "Authorization: Bearer $DEVICE_TOKEN" \
  -F kind=voice -F "file=@Запись.m4a" -F "caption=позвонить в сервис"
```

Отозванный токен (`/device_revoke <id>`) и запрос без авторизации получают `401`.

## Безопасность

- Fail-closed авторизация, HMAC-проверка `initData`, секрет вебхука,
  SSRF-валидация всех внешних URL, маскировка секретов в логах.
- Egress-фильтр для backend (yt-dlp не может выйти в приватные/metadata-сети):

  ```bash
  sudo bash /opt/pai-os/infra/egress-rules.sh --verify
  ```

- В production `/docs`, `/redoc`, `/openapi.json` отдают 404.

## Чеклист первого запуска

[docs/PRODUCTION_CHECKLIST.md](docs/PRODUCTION_CHECKLIST.md) — короткий список
проверок и live smoke-тест (вебхук, Mini App, ИИ-сводка, Screen Time, отзыв
устройства, запрет `/docs`, egress-блок).
