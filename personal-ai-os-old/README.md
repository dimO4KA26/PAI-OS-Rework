# Personal AI OS

Персональная система управления знаниями, задачами, напоминаниями и планами с интерфейсом в Telegram, базой SQLite + FTS5 и обратимым журналом изменений (`action_log` + `/undo`).

## Архитектурные принципы

- **Один процесс:** `FastAPI` + `aiogram 3` (long polling) + асинхронный `scheduler`.
- **Отказоустойчивость без AI:** напоминания, задачи, поиск, редактирование и откат `/undo` работают на чистом Python + SQLite даже при недоступности облачного AI API. Входящие сообщения при сбое AI сохраняются в Inbox.
- **Безопасность (fail-closed):** доступ разрешён только одному числовому `OWNER_TELEGRAM_ID`. Все секреты передаются через переменные окружения (`.env`), никогда не хранятся в коде и маскируются в логах.
- **Обратимость:** каждое изменение записывается в `action_log` со снимками `before_json` / `after_json`.

## Быстрый старт (локально)

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
# Заполните BOT_TOKEN, OWNER_TELEGRAM_ID и параметры AI_* в .env

uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Запуск тестов:

```bash
pip install -e ".[dev]"
pytest
```

## Деплой на Oracle Cloud Always Free (Ubuntu 24.04 ARM64 / AMD64)

> Полная пошаговая инструкция: [`deploy/DEPLOY-ORACLE.md`](deploy/DEPLOY-ORACLE.md).
> Быстрый деплой одной командой с Windows: `deploy\deploy-from-windows.ps1` (см. раздел 4 инструкции).

Приложение занимает минимум RAM (< 150 MB), поэтому одинаково стабильно работает как на `VM.Standard.A1.Flex` (Ampere ARM64), так и на `VM.Standard.E2.1.Micro` (1 GB RAM).

1. Подключитесь к VM по SSH и установите Python 3.12+:
   ```bash
   sudo apt update && sudo apt install -y python3.12 python3.12-venv git
   ```
2. Клонируйте/скопируйте проект в `/opt/personal-ai-os`:
   ```bash
   sudo mkdir -p /opt/personal-ai-os && sudo chown $USER:$USER /opt/personal-ai-os
   cd /opt/personal-ai-os
   python3.12 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -r requirements.txt
   ```
3. Создайте `.env` на основе `.env.example` с правами `chmod 600 .env`:
   ```bash
   cp .env.example .env
   chmod 600 .env
   nano .env
   ```
4. Установите `systemd`-сервис из `deploy/personal-ai-os.service`:
   ```bash
   sudo cp deploy/personal-ai-os.service /etc/systemd/system/personal-ai-os.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now personal-ai-os
   sudo systemctl status personal-ai-os
   ```
5. Проверка здоровья: `curl http://127.0.0.1:8000/health`.
   (Для будущего Telegram Mini App на этапе 7 перед `127.0.0.1:8000` достаточно поставить Caddy с автоматическим HTTPS.)
