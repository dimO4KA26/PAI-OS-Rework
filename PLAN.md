\# PLAN.md — Personal AI OS v2



Правило: выполняем строго по одному пункту за раз в отдельной ветке `feat/...` от `main`.

После проверки владельцем — мерж в `main`, обновление `VERSION`, тег и галочка `\[x]`.



\## Этап 0 — Инициализация и каркас (`chore/init`)

\- \[x] Создать чистую структуру папок (`backend/`, `frontend/`, `agents/windows/`, `infra/`, `docs/`), `VERSION` (`0.1.0`), `.env.example` (все роли AI, `TIMEZONE=Europe/Chisinau`, `VIDEO\_CONCURRENCY=1`, `TMDB\_API\_KEY`, `WEBHOOK\_SECRET`, `OWNER\_TELEGRAM\_ID`).

\- \[x] Сделать `git init`, первый безопасный коммит в `main`.

\- \[x] Проверка: `git status` чистый, в коммите нет секретов.



\## Этап 1 — Ядро Backend и чистая БД (`feat/backend-core`)

\- \[x] Настроить FastAPI + SQLAlchemy 2 async + SQLite (WAL) + UTC-aware `DateTime` + `session\_scope()` + Alembic `0001\_initial` (все таблицы: `users`, `devices`, `entries` + FTS, `tasks` с `due\_source`, `reminders`, `habits`, `habit\_checkins`, `habit\_notes`, `exercises`, `workout\_sessions`, `screen\_time\_reports`, `captures`, `daily\_summaries`, `weekly\_reviews`, `product\_offers`, `action\_log`, `preferences`, `settings`, `pending\_states`).

\- \[x] Единый `deps.py` (`require\_owner\_tg`, `require\_device`, `require\_owner\_or\_device`), `GET /api/health` (отдаёт `APP\_VERSION` и SHA), маскировка секретов в логах, SSRF-утилита `core/net.py`.

\- \[x] Тесты: auth fail-closed, `devices` (регистрация 2+ устройств), `health`, базовые репозитории и исправленный FTS.



\## Этап 2 — Ролевой ИИ-роутер и воркеры (`feat/ai-and-workers`)

\- \[x] Реализовать ролевой AI-роутер (`text`, `audio`, `vision`, `search`) с Gemini Flash + Groq Whisper + OpenAI-compatible fallback (поддерживает OpenRouter и опциональный OmniRoute URL), retry/backoff и логированием сработавшего провайдера.

\- \[x] Атомарные `capture\_worker` (`source != 'video'`) и `video\_worker` (`source == 'video'`, `VIDEO\_CONCURRENCY=1`, `asyncio.to\_thread`), запуск обоих в `lifespan`, scheduler 60 сек.

\- \[x] Тесты: переключение на fallback при 429, атомарный захват задач, SSRF отказ при `url=None`.



\## Этап 3 — Задачи, «Чем заняться», привычки и «Сегодня» (`feat/tasks-habits-today`)

\- \[x] API задач: `active` (`created\_at DESC`), `someday` («Чем заняться», `due\_at IS NULL`), `done`, `overdue` (перенос дедлайна), авто-дедлайн от ИИ (`due\_source`), отмена старых напоминаний при пересоздании.

\- \[x] API привычек: CRUD, check-ins, calendar heatmap, `habit\_notes` на реальном FK `habits.id`.

\- \[x] API `GET /api/v1/today/summary` + `POST /refresh` (кэшируемая ИИ-выжимка дня).

\- \[x] Тесты на фильтрацию в `Europe/Chisinau`, сортировку `created\_at DESC` и heatmap.



\## Этап 4 — Screen Time и Windows 11 агент (`feat/screentime`)

\- \[x] API `/api/v1/screen-time/reports` (приём чистого iPhone JSON + Windows, сохранение `reported\_total\_seconds`, `computed\_apps\_total\_seconds`, `discrepancy\_seconds`; правильный порядок роутов до `/{report\_id}`; `<= end\_date`).

\- \[x] Единый `agents/windows/` скрипт с отправкой того же формата и Bearer device token + офлайн-очередь.

\- \[x] `docs/IPHONE\_SHORTCUT.md` с точной настройкой отправки чистого JSON-словаря.

\- \[x] Тесты на реальном примере JSON (`4091` vs сумма `apps`), `/combined` и `/summary/today`.



\## Этап 5 — «База»: видео + TikTok-слайды, фильмы TMDB, товары Молдова (`feat/base-modules`)

\- \[x] Видео-пайплайн (TikTok/IG/YT): метаданные + транскрибация (облако) + комментарии (best-effort) + TikTok-слайдшоу через облачный Vision; `VIDEO\_FRAME\_SCAN\_ENABLED=false` по умолчанию.

\- \[x] Фильмы: `want` / `watched` + оценка `1–10` + заметка + TMDB-клиент (постер/год/рейтинг/описание) с аккуратным fallback.

\- \[x] Товары: фото/ссылка/цена/статус + поиск топ-5 площадок по Молдове и гигантов (строго без выдуманных цен, с датой проверки и флагом `verified`).

\- \[x] `POST /api/v1/captures/upload` (multipart фото и голос).

\- \[x] Тесты на парсинг ответов TMDB/товаров и защиту от выдуманных цен.



\## Этап 6 — Тренировки и ИИ-тренер (`feat/workouts`)

\- \[x] CRUD `exercises` (`weight\_mode`, `muscle\_group`, `movement\_pattern`) + `workout\_sessions` (`rir`, `sleep\_hours`, `sleep\_quality`, `notes`).

\- \[x] Детерминированный модуль `core/workouts.py` (рабочие подходы по группам, тоннаж/объём, `pull:push`, дельты к 2–3 прошлым сессиям).

\- \[x] Интеграция точного 4-пунктового промпта ИИ-тренера из `AGENTS.md`.

\- \[x] Тесты расчётов объёма, прогрессии и `pull:push`.



\## Этап 7 — Telegram-бот и еженедельный обзор (`feat/bot`)

\- \[x] `aiogram 3` бот: `/webhook` с `WEBHOOK\_SECRET`, роутинг текста/ссылок/фото/голоса, HTML-экранирование, persistent буфер альбомов и уточнений в БД.

\- \[x] `/device\_add`, `/review` + еженедельная рассылка в бот по расписанию (без UI в Mini App).

\- \[x] Тесты обработки вебхука и генерации обзора.



\## Этап 8 — Frontend Mini App (React 19 + TS + Tailwind v4) (`feat/frontend`)

\- \[x] Каркас + единый `getInitDataRaw()` + рабочая кнопка «Повторить» при ошибках + версия из `VERSION` / `/api/health`.

\- \[x] `Сегодня` (задачи, 2 графика рядом, привычки, кэшируемая ИИ-выжимка, версия).

\- \[x] `План` (4 подвкладки: Активные, Чем заняться, Выполненные, Просроченные с переносом даты).

\- \[x] `База` (Недавние + FTS, Видео, Фильмы с постерами, Товары с топ-5 Молдова).

\- \[x] `Прогресс` (Тренировки с RIR/сном/ИИ-тренером + защита черновика при «Назад», Привычки + заметки, Мини-календарь heatmap, Screen Time).

\- \[x] `+` CaptureSheet (реальные Текст / Ссылка / Фото / Голос через `MediaRecorder`).

\- \[x] `Прогресс`: создание привычек и тренировок прямо в Mini App (формы под `POST /habits`, `/workouts/exercises`, `/workouts/sessions`; черновик тренировки не теряется при закрытии шторки).

\- \[x] Проверки: `tsc --noEmit` и `vite build` без ошибок, нет заглушек и `prompt()`.



\## Этап 9 — Деплой на Oracle `VM.Standard.E2.1.Micro` (`feat/deploy`)

\- \[x] `infra/`: `setup\_ubuntu.sh` (2 ГБ swap, Python venv, Caddy HTTPS), `egress-rules.sh` (nftables-блок исходящих соединений backend), `Caddyfile` (лимит 32 МБ на `/api/v1/captures/upload`, запрет `/docs` в production), systemd-юниты (+ healthcheck на `/api/health`), `backup.sh`/`restore.sh` (SQLite `.backup()`, раздельная ротация `\*.db` и `\*.json`), `deploy.sh` (frontend собирается локально и копируется на VM).

\- \[x] `docs/AI\_KEYS\_SETUP.md`: пошаговая инструкция получения бесплатных ключей Google AI Studio, Groq, OpenRouter и TMDB; `docs/PRODUCTION_CHECKLIST.md`; `README.md` (архитектура, локальный запуск, деплой, бэкапы, агенты).

\- \[x] Финальная smoke-проверка на сервере и тег `v1.0.0` (живой smoke на Oracle VM пройден 2026-12-25).
\> Этап 9 закрывается после реального live smoke-теста на Oracle VM (см. `docs/PRODUCTION_CHECKLIST.md`).

