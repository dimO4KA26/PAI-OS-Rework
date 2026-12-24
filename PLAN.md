\# PLAN.md — Personal AI OS v2



Правило: выполняем строго по одному пункту за раз в отдельной ветке `feat/...` от `main`.

После проверки владельцем — мерж в `main`, обновление `VERSION`, тег и галочка `\[x]`.



\## Этап 0 — Инициализация и каркас (`chore/init`)

\- \[x] Создать чистую структуру папок (`backend/`, `frontend/`, `agents/windows/`, `infra/`, `docs/`), `VERSION` (`0.1.0`), `.env.example` (все роли AI, `TIMEZONE=Europe/Chisinau`, `VIDEO\_CONCURRENCY=1`, `TMDB\_API\_KEY`, `WEBHOOK\_SECRET`, `OWNER\_TELEGRAM\_ID`).

\- \[x] Сделать `git init`, первый безопасный коммит в `main`.

\- \[x] Проверка: `git status` чистый, в коммите нет секретов.



\## Этап 1 — Ядро Backend и чистая БД (`feat/backend-core`)

\- \[ ] Настроить FastAPI + SQLAlchemy 2 async + SQLite (WAL) + UTC-aware `DateTime` + `session\_scope()` + Alembic `0001\_initial` (все таблицы: `users`, `devices`, `entries` + FTS, `tasks` с `due\_source`, `reminders`, `habits`, `habit\_checkins`, `habit\_notes`, `exercises`, `workout\_sessions`, `screen\_time\_reports`, `captures`, `daily\_summaries`, `weekly\_reviews`, `product\_offers`, `action\_log`, `preferences`, `settings`, `pending\_states`).

\- \[ ] Единый `deps.py` (`require\_owner\_tg`, `require\_device`, `require\_owner\_or\_device`), `GET /api/health` (отдаёт `APP\_VERSION` и SHA), маскировка секретов в логах, SSRF-утилита `core/net.py`.

\- \[ ] Тесты: auth fail-closed, `devices` (регистрация 2+ устройств), `health`, базовые репозитории и исправленный FTS.



\## Этап 2 — Ролевой ИИ-роутер и воркеры (`feat/ai-and-workers`)

\- \[ ] Реализовать ролевой AI-роутер (`text`, `audio`, `vision`, `search`) с Gemini Flash + Groq Whisper + OpenAI-compatible fallback (поддерживает OpenRouter и опциональный OmniRoute URL), retry/backoff и логированием сработавшего провайдера.

\- \[ ] Атомарные `capture\_worker` (`source != 'video'`) и `video\_worker` (`source == 'video'`, `VIDEO\_CONCURRENCY=1`, `asyncio.to\_thread`), запуск обоих в `lifespan`, scheduler 60 сек.

\- \[ ] Тесты: переключение на fallback при 429, атомарный захват задач, SSRF отказ при `url=None`.



\## Этап 3 — Задачи, «Чем заняться», привычки и «Сегодня» (`feat/tasks-habits-today`)

\- \[ ] API задач: `active` (`created\_at DESC`), `someday` («Чем заняться», `due\_at IS NULL`), `done`, `overdue` (перенос дедлайна), авто-дедлайн от ИИ (`due\_source`), отмена старых напоминаний при пересоздании.

\- \[ ] API привычек: CRUD, check-ins, calendar heatmap, `habit\_notes` на реальном FK `habits.id`.

\- \[ ] API `GET /api/v1/today/summary` + `POST /refresh` (кэшируемая ИИ-выжимка дня).

\- \[ ] Тесты на фильтрацию в `Europe/Chisinau`, сортировку `created\_at DESC` и heatmap.



\## Этап 4 — Screen Time и Windows 11 агент (`feat/screentime`)

\- \[ ] API `/api/v1/screen-time/reports` (приём чистого iPhone JSON + Windows, сохранение `reported\_total\_seconds`, `computed\_apps\_total\_seconds`, `discrepancy\_seconds`; правильный порядок роутов до `/{report\_id}`; `<= end\_date`).

\- \[ ] Единый `agents/windows/` скрипт с отправкой того же формата и Bearer device token + офлайн-очередь.

\- \[ ] `docs/IPHONE\_SHORTCUT.md` с точной настройкой отправки чистого JSON-словаря.

\- \[ ] Тесты на реальном примере JSON (`4091` vs сумма `apps`), `/combined` и `/summary/today`.



\## Этап 5 — «База»: видео + TikTok-слайды, фильмы TMDB, товары Молдова (`feat/base-modules`)

\- \[ ] Видео-пайплайн (TikTok/IG/YT): метаданные + транскрибация (облако) + комментарии (best-effort) + TikTok-слайдшоу через облачный Vision; `VIDEO\_FRAME\_SCAN\_ENABLED=false` по умолчанию.

\- \[ ] Фильмы: `want` / `watched` + оценка `1–10` + заметка + TMDB-клиент (постер/год/рейтинг/описание) с аккуратным fallback.

\- \[ ] Товары: фото/ссылка/цена/статус + поиск топ-5 площадок по Молдове и гигантов (строго без выдуманных цен, с датой проверки и флагом `verified`).

\- \[ ] `POST /api/v1/captures/upload` (multipart фото и голос).

\- \[ ] Тесты на парсинг ответов TMDB/товаров и защиту от выдуманных цен.



\## Этап 6 — Тренировки и ИИ-тренер (`feat/workouts`)

\- \[ ] CRUD `exercises` (`weight\_mode`, `muscle\_group`, `movement\_pattern`) + `workout\_sessions` (`rir`, `sleep\_hours`, `sleep\_quality`, `notes`).

\- \[ ] Детерминированный модуль `core/workouts.py` (рабочие подходы по группам, тоннаж/объём, `pull:push`, дельты к 2–3 прошлым сессиям).

\- \[ ] Интеграция точного 4-пунктового промпта ИИ-тренера из `AGENTS.md`.

\- \[ ] Тесты расчётов объёма, прогрессии и `pull:push`.



\## Этап 7 — Telegram-бот и еженедельный обзор (`feat/bot`)

\- \[ ] `aiogram 3` бот: `/webhook` с `WEBHOOK\_SECRET`, роутинг текста/ссылок/фото/голоса, HTML-экранирование, persistent буфер альбомов и уточнений в БД.

\- \[ ] `/device\_add`, `/review` + еженедельная рассылка в бот по расписанию (без UI в Mini App).

\- \[ ] Тесты обработки вебхука и генерации обзора.



\## Этап 8 — Frontend Mini App (React 19 + TS + Tailwind v4) (`feat/frontend`)

\- \[ ] Каркас + единый `getInitDataRaw()` + рабочая кнопка «Повторить» при ошибках + версия из `VERSION` / `/api/health`.

\- \[ ] `Сегодня` (задачи, 2 графика рядом, привычки, кэшируемая ИИ-выжимка, версия).

\- \[ ] `План` (4 подвкладки: Активные, Чем заняться, Выполненные, Просроченные с переносом даты).

\- \[ ] `База` (Недавние + FTS, Видео, Фильмы с постерами, Товары с топ-5 Молдова).

\- \[ ] `Прогресс` (Тренировки с RIR/сном/ИИ-тренером + защита черновика при «Назад», Привычки + заметки, Мини-календарь heatmap, Screen Time).

\- \[ ] `+` CaptureSheet (реальные Текст / Ссылка / Фото / Голос через `MediaRecorder`).

\- \[ ] Проверки: `tsc --noEmit` и `vite build` без ошибок, нет заглушек и `prompt()`.



\## Этап 9 — Деплой на Oracle `VM.Standard.E2.1.Micro` (`feat/deploy`)

\- \[ ] `infra/`: `setup\_ubuntu.sh` (2 ГБ swap, Python venv, Caddy/Nginx HTTPS), `systemd` unit, скрипт деплоя (собирает `frontend/dist` локально и копирует на VM), безопасный SQLite `.backup()` с раздельной ротацией `\*.db` и `\*.json`.

\- \[ ] `docs/AI\_KEYS\_SETUP.md`: пошаговая инструкция получения бесплатных ключей Google AI Studio, Groq и TMDB.

\- \[ ] Финальная smoke-проверка на сервере и тег `v1.0.0`.

