#!/usr/bin/env bash
# Проверка /api/health backend; при неудаче — перезапуск службы.
# Используется systemd-таймером pai-os-healthcheck.timer (раз в минуту).
set -uo pipefail

URL="${HEALTH_URL:-http://127.0.0.1:8000/api/health}"
SERVICE="${SERVICE:-pai-os-backend}"

code="$(curl -fsS -o /dev/null -w '%{http_code}' --max-time 5 "$URL" 2>/dev/null || true)"
if [ "$code" = "200" ]; then
  echo "[health] ok ($code)"
  exit 0
fi

echo "[health] backend не отвечает ($URL, код: ${code:-нет ответа}) — перезапускаю $SERVICE"
systemctl restart "$SERVICE"
exit 1
