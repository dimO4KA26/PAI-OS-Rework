# PRODUCTION_CHECKLIST — первый запуск и live smoke

Чеклист для Oracle `VM.Standard.E2.1.Micro` (Ubuntu 24.04, 1 ГБ RAM).
Домен ниже — `pai.example.com`, замените на свой.

## 0. Перед стартом

- [ ] VM создана, в security list открыты 22, 80, 443.
- [ ] A-запись `pai.example.com` указывает на публичный IP.
- [ ] На VM выполнен `sudo PAI_DOMAIN=... PAI_ACME_EMAIL=... bash /opt/pai-os/infra/setup_ubuntu.sh`.
- [ ] `/etc/pai-os/backend.env` заполнен (см. [AI_KEYS_SETUP.md](AI_KEYS_SETUP.md)), права `600`.
- [ ] С машины разработчика выполнен `DEPLOY_HOST=ubuntu@<IP> DEPLOY_USER=ubuntu infra/deploy.sh`.

## 1. Первый запуск

```bash
free -m                                   # Swap ≈ 2048 MB
systemctl status pai-os-backend           # active (running)
systemctl list-timers | grep pai-os       # healthcheck и backup таймеры активны
curl -fsS https://pai.example.com/api/health
curl -s -o /dev/null -w '%{http_code}\n' https://pai.example.com/docs   # 404
journalctl -u pai-os-backend -n 50        # без трейсов и секретов
```

- [ ] `free -m`: `Swap` примерно 2048 MB.
- [ ] `pai-os-backend` активен, потребление памяти не подходит к 512 МБ.
- [ ] `/api/health` отдаёт `{"status":"ok","version":"1.0.0",...}`.
- [ ] `/docs`, `/redoc`, `/openapi.json` — 404 (в production запрещены).

## 2. Live smoke-тест

### 2.1 Вебхук Telegram

- [ ] Напишите боту `/help` — приходит ответ.
- [ ] В `journalctl -u pai-os-backend` нет ошибок регистрации вебхука.

### 2.2 Mini App

- [ ] Откройте Mini App через кнопку меню бота.
- [ ] Вкладка «Сегодня» загрузилась; внизу видна версия `v1.0.0 · <sha>`.

### 2.3 ИИ-сводка

- [ ] На «Сегодня» нажмите «Обновить» у выжимки — появляется текст сводки.
- [ ] Если ключ не заведён — честкое сообщение об ошибке, а не выдуманный текст.

### 2.4 Screen Time

- [ ] Windows: `python agents/windows/screen_time_agent.py --dry-run`, затем `--once`
      (в консоли `synced: ...s, queue=0`).
- [ ] iPhone: запустите Shortcut — сервер отвечает 201.
- [ ] Mini App → «Прогресс» → Screen Time: снимок за сегодня появился.

### 2.5 Отзыв устройства

```bash
# 1) В боте: /device_add iPhone          -> токен показан один раз
# 2) Проверка токена:
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://pai.example.com/api/v1/screen-time/reports \
  -H "Authorization: Bearer $DEVICE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"collected_at":"2026-12-25T10:00:00+02:00","date":"2026-12-25","total_screen_time_seconds":600,"apps":[{"name":"Telegram","duration_seconds":600}]}'
# 3) В боте: /device_revoke <id>
# 4) Повторить curl — должно быть 401
```

- [ ] До отзыва — 201, после отзыва — 401.

### 2.6 Egress-блок (yt-dlp не должен достать приватные/metadata-сети)

```bash
sudo nft list table inet pai_egress
sudo bash /opt/pai-os/infra/egress-rules.sh --verify
```

Ручная проверка (всё запускается от пользователя `pai`, под которым работает backend):

```bash
sudo -u pai curl -sS --max-time 5 http://169.254.169.254/latest/meta-data/   # должны быть заблокированы
sudo -u pai curl -sS --max-time 5 http://10.0.0.1/                           # заблокировано
sudo -u pai curl -sS --max-time 5 http://127.0.0.1:8000/api/health          # loopback заблокирован
sudo -u pai getent hosts generativelanguage.googleapis.com                 # DNS работает
sudo -u pai curl -sS --max-time 8 -o /dev/null -w '%{http_code}\n' \
  https://generativelanguage.googleapis.com                                # публичный egress работает
```

- [ ] Первые три команды — ошибка/таймаут; DNS и публичный HTTPS — работают.

### 2.7 Бэкап и восстановление

```bash
sudo -u pai /opt/pai-os/infra/backup.sh
sudo ls -lh /opt/pai-os/backups
sudo sqlite3 /opt/pai-os/backups/pai-os-*.db 'PRAGMA integrity_check;'      # ok

# Восстановление на отдельный файл (живую БД не трогаем):
DB_PATH=/tmp/restore-test.db sudo bash /opt/pai-os/infra/restore.sh \
  /opt/pai-os/backups/pai-os-*.db
sudo sqlite3 /tmp/restore-test.db 'PRAGMA integrity_check;'                # ok
```

- [ ] Бэкап создан, `integrity_check` — `ok`, ротация оставила не более 14 `*.db`.

## 3. Если что-то не так

| Симптом | Куда смотреть |
| --- | --- |
| 502 от Caddy | `systemctl status pai-os-backend`, `journalctl -u pai-os-backend -n 100` |
| Backend падает по памяти | `systemctl status pai-os-backend` (MemoryMax), `free -m`, добавьте swap |
| Нет HTTPS | проверьте A-запись и `journalctl -u caddy -n 50` |
| Бот не отвечает | `TELEGRAM_BOT_TOKEN`, `PUBLIC_BASE_URL`, `WEBHOOK_SECRET` в `backend.env` |
| ИИ-сводка пустая | ключи Gemini/Groq в `backend.env`, `journalctl -u pai-os-backend` |
| Screen Time не доезжает | токен устройства, `API_BASE_URL` агента, `curl` из п. 2.5 |
| yt-dlp всё же достал приватный IP | `sudo nft list table inet pai_egress`, `egress-rules.sh --verify` |
