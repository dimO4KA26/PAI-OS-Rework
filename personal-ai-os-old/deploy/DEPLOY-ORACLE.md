# Deploy Personal AI OS to Oracle Cloud (Always Free)

Пошаговая инструкция для Ubuntu 22.04/24.04 на Oracle Cloud. Всё, что нужно от тебя — создать VM и сообщить её публичный IP. Дальше деплой занимает ~5 минут.

---

## 0. Что понадобится

- Аккаунт Oracle Cloud (Always Free).
- Публичный IPv4 у VM.
- SSH-ключ (`.key` / `.pem`), скачанный при создании VM.
- Домен для HTTPS. Мы используем **sslip.io** — он не требует регистрации: IP `152.67.12.34` автоматически доступен как `152-67-12-34.sslip.io`.

---

## 1. Создание VM

1. Войди в [cloud.oracle.com](https://cloud.oracle.com) → **Create a VM instance**.
2. **Name**: `personal-ai-os`.
3. **Image**: Canonical Ubuntu **24.04** (если нет — 22.04, скрипт её тоже поддерживает).
4. **Shape**:
   - Сначала попробуй Ampere ARM `VM.Standard.A1.Flex` с **1 OCPU / 6 GB** — иногда проходит, когда 2/12 недоступно.
   - Если ARM недоступен во всех AD — выбери **`VM.Standard.E2.1.Micro`** (AMD x86, 1 GB RAM). Этого хватит: бот потребляет ~150 МБ, а `install.sh` сам создаст 2 ГБ swap.
5. **Networking**: создай новую VCN или выбери существующую, **Assign a public IPv4 address: Yes**.
6. **SSH keys**: сгенерируй пару и скачай приватный ключ, либо вставь свой публичный ключ.
7. **Boot volume**: 50–100 GB (в пределах 200 GB free).
8. Create. Дождись статуса **Running**, скопируй **Public IP address**.

> Регион аккаунта изменить нельзя. Если ARM capacity недоступна — это нормально, см. раздел ниже.

### Если Ampere ARM недоступен («Out of capacity»)

Это ограничение Oracle, а не ошибка настроек. Варианты по возрастанию сложности:

1. **Уменьшить запрос**: 1 OCPU / 6 GB вместо 2/12 — иногда capacity есть только на маленький shape.
2. **Взять AMD micro** — `VM.Standard.E2.1.Micro`, x86_64, 1 GB RAM. Входит в Always Free (до 2 инстансов), для этого проекта более чем достаточно. **Рекомендуемый вариант сейчас.**
3. **Обновить аккаунт до Pay As You Go.** Always Free-ресурсы остаются бесплатными, но capacity для ARM обычно появляется. Требует карту; главное — не создавать платные ресурсы.
4. **Подождать и повторять.** Ёмкость освобождается волнами; можно пробовать раз в несколько часов или поздно ночью.
5. **Другой регион** — только через новый аккаунт, home region существующего не меняется.

Для AMD micro выбирай тот же образ **Ubuntu 24.04** (архитектура x86_64 подставится автоматически). На 1 ГБ RAM установка идёт медленнее, но скрипт создаёт swap и всё укладывается в лимиты.


---

## 2. Открыть порты 80 и 443 в Oracle

Oracle блокирует порты на уровне VCN, независимо от firewall внутри Ubuntu.

**Networking → Virtual Cloud Networks → твоя VCN → Security Lists → Default Security List → Add Ingress Rules**:

| Stateless | Source | IP Protocol | Destination Port Range |
|-----------|--------|-------------|------------------------|
| No | `0.0.0.0/0` | TCP | `80` |
| No | `0.0.0.0/0` | TCP | `443` |

Порт `22` обычно уже открыт. Если добавлял IPv6 — продублируй правила для `::/0`.

Внутренний firewall Ubuntu скрипт `install.sh` настроит сам (`iptables` + `netfilter-persistent`).

---

## 3. Проверить SSH с Windows

```powershell
ssh -i "C:\Users\you\Downloads\ssh-key-2026-12-18.key" ubuntu@<PUBLIC_IP>
```

Если PowerShell ругается на права ключа:

```powershell
icacls "C:\Users\you\Downloads\ssh-key-2026-12-18.key" /inheritance:r
icacls "C:\Users\you\Downloads\ssh-key-2026-12-18.key" /grant:r "$($env:USERNAME):(R)"
```

---

## 4. Собрать и загрузить проект

> **Быстрый вариант.** Если VM уже создана и порты 80/443 открыты в VCN, весь шаг 4 и 5 выполняется одной командой:
>
> ```powershell
> powershell -ExecutionPolicy Bypass -File deploy\deploy-from-windows.ps1 `
>   -ServerIp "<PUBLIC_IP>" `
>   -KeyPath "C:\path\to\ssh-key.key" `
>   -Email "you@example.com"
> ```
>
> Скрипт сам соберёт архив, загрузит его вместе с `.env`, распакует, запустит `install.sh` и проверит HTTPS. Домен по умолчанию — `IP-с-дефисами.sslip.io`. Ниже — ручной вариант.

На Windows, в папке проекта:

```powershell
powershell -ExecutionPolicy Bypass -File deploy\make-archive.ps1
```

Скрипт создаст `deploy\personal-ai-os-deploy.tar.gz` **без** `.venv`, `data`, `.env` и кэшей.

Загрузи архив и `.env` (секреты передаются по SSH, не коммитятся):

```powershell
$IP = "<PUBLIC_IP>"
$KEY = "C:\path\to\ssh-key.key"

ssh -i $KEY ubuntu@$IP "sudo mkdir -p /opt/personal-ai-os && sudo chown ubuntu:ubuntu /opt/personal-ai-os"
scp -i $KEY "deploy\personal-ai-os-deploy.tar.gz" ubuntu@${IP}:/tmp/personal-ai-os-deploy.tar.gz
scp -i $KEY ".env" ubuntu@${IP}:/tmp/personal-ai-os.env
```

Распакуй на сервере:

```powershell
ssh -i $KEY ubuntu@$IP "cd /opt/personal-ai-os && tar -xzf /tmp/personal-ai-os-deploy.tar.gz && mv /tmp/personal-ai-os.env .env && chmod 600 .env && ls -la"
```

> В `.env` на сервере можно оставить те же значения, что локально. `DATABASE_PATH`, `BACKUP_DIR`, `TEMP_ASSET_DIR` — относительные, создадутся автоматически.

---

## 5. Установка

Домен: замени точки IP на дефисы и добавь `.sslip.io`.

```powershell
$IP = "152.67.12.34"
$DOMAIN = "152-67-12-34.sslip.io"
$EMAIL = "you@example.com"   # можно пустым, но лучше указать

ssh -i $KEY ubuntu@$IP "hostname -I; getent hosts $DOMAIN"
ssh -i $KEY ubuntu@$IP "cd /opt/personal-ai-os && sudo bash deploy/install.sh $DOMAIN '$EMAIL'"
```

Что делает `install.sh`:

1. Ставит Python 3.12 (на 22.04 — через deadsnakes), venv, nginx, certbot.
2. Создаёт `.venv` и ставит зависимости.
3. Настраивает права (`ubuntu:ubuntu`, `.env` → `600`).
4. Устанавливает и запускает `personal-ai-os.service`.
5. Открывает 80/443 в `iptables`/`ufw`.
6. Настраивает nginx на твой домен.
7. Выпускает Let's Encrypt сертификат и включает HTTPS-редирект.
8. Ждёт `/health` и печатает результат.

Ожидаемый финал:

```
==> OK: {"status":"ok","database":"connected","scheduler":"running","service":"personal-ai-os","version":"0.1.0"}
Install complete.
  Public:  https://152-67-12-34.sslip.io/health
```

---

## 6. Проверка

```powershell
# снаружи
curl.exe https://152-67-12-34.sslip.io/health

# на сервере
ssh -i $KEY ubuntu@$IP "systemctl status personal-ai-os --no-pager"
ssh -i $KEY ubuntu@$IP "journalctl -u personal-ai-os -n 50 --no-pager"
```

В Telegram бот должен ответить на `/start`, `/tasks`, а напоминания продолжат работать без твоего ПК.

---

## 7. Обновление кода

```powershell
powershell -ExecutionPolicy Bypass -File deploy\make-archive.ps1
scp -i $KEY "deploy\personal-ai-os-deploy.tar.gz" ubuntu@${IP}:/tmp/
ssh -i $KEY ubuntu@$IP @"
cd /opt/personal-ai-os &&
tar -xzf /tmp/personal-ai-os-deploy.tar.gz &&
.venv/bin/pip install -r requirements.txt &&
sudo systemctl restart personal-ai-os &&
sleep 3 && curl -fsS http://127.0.0.1:8000/health
"@
```

`data/` и `.env` при распаковке не затрагиваются.

---

## 8. Бэкапы

Приложение само делает SQLite-бэкап каждые 6 часов в `data/backups` и хранит 10 последних. Скачать:

```powershell
ssh -i $KEY ubuntu@$IP "ls -lt /opt/personal-ai-os/data/backups | head"
scp -i $KEY ubuntu@$IP:/opt/personal-ai-os/data/backups/<file>.db .\backup.db
```

Дополнительно можно включить **Boot Volume Backups** в консоли Oracle (Storage → Block Volumes → Boot Volume → Backups).

---

## 9. Диагностика

| Симптом | Что проверить |
|---|---|
| `502 Bad Gateway` | `systemctl status personal-ai-os`, `journalctl -u personal-ai-os -n 100` |
| Сертификат не выпускается | DNS: `getent hosts <domain>`; порт 80 открыт в VCN **и** в iptables |
| Бот молчит | `journalctl -u personal-ai-os -f`; проверить `BOT_TOKEN` в `/opt/personal-ai-os/.env` |
| `Address already in use` | `sudo ss -ltnp \| grep 8000`; остановить лишний процесс |
| Нет напоминаний | `/health` → `scheduler: running`; `date -u` на сервере; строки `Reminder loop error` в логах |
| Долгий ответ AI | `AI_TIMEOUT_SECONDS` в `.env`, проверить `curl` до `AI_BASE_URL` |

---

## 10. Полезные команды

```bash
sudo systemctl restart personal-ai-os
sudo systemctl status personal-ai-os
journalctl -u personal-ai-os -f
sudo nginx -t && sudo systemctl reload nginx
sudo certbot renew --dry-run
```
