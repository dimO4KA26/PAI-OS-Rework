#!/usr/bin/env bash
# Восстановление SQLite из бэкапа, снятого backup.sh (.backup + integrity_check).
#
# Использование:
#   sudo bash restore.sh /opt/pai-os/backups/pai-os-20261225-030000.db
#   sudo bash restore.sh --restart /opt/pai-os/backups/pai-os-...db
#
# Без --restart скрипт ничего не останавливает: если служба backend запущена,
# скрипт откажется перезаписывать БД (восстановление поверх живой WAL-базы
# может дать расхождение). Проверку можно обойти через SKIP_SERVICE_CHECK=1.
set -euo pipefail

DB_PATH="${DB_PATH:-/opt/pai-os/data/pai-os.db}"
SERVICE="${SERVICE:-pai-os-backend}"
CHOWN_USER="${PAI_USER:-pai}"
BACKUP=""
RESTART=0

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --restart) RESTART=1 ;;
    -h|--help) usage; exit 0 ;;
    -* ) echo "Неизвестный флаг: $1" >&2; usage; exit 2 ;;
    *)
      if [ -z "$BACKUP" ]; then BACKUP="$1"; else echo "Лишний аргумент: $1" >&2; exit 2; fi
      ;;
  esac
  shift
done

[ -n "$BACKUP" ] || { echo "Укажите файл бэкапа." >&2; usage; exit 2; }
[ -f "$BACKUP" ] || { echo "Файл не найден: $BACKUP" >&2; exit 1; }
command -v sqlite3 >/dev/null 2>&1 || { echo "sqlite3 не установлен" >&2; exit 1; }

# Fail-closed: не перезаписываем БД под работающей службой.
if [ "$RESTART" -eq 0 ] && [ "${SKIP_SERVICE_CHECK:-0}" != "1" ] \
  && command -v systemctl >/dev/null 2>&1; then
  if systemctl is-active --quiet "$SERVICE"; then
    echo "[restore] $SERVICE сейчас работает — перезапись БД опасна." >&2
    echo "  Остановите службу: sudo systemctl stop $SERVICE" >&2
    echo "  Или передайте --restart (скрипт сам остановит и запустит службу)." >&2
    exit 1
  fi
fi

echo "[restore] Проверяю целостность бэкапа $BACKUP"
INTEGRITY="$(sqlite3 "$BACKUP" 'PRAGMA integrity_check;')"
[ "$INTEGRITY" = "ok" ] || { echo "Бэкап повреждён: $INTEGRITY" >&2; exit 1; }

if [ "$RESTART" -eq 1 ]; then
  echo "[restore] Останавливаю $SERVICE"
  systemctl stop "$SERVICE"
fi

if [ -e "$DB_PATH" ]; then
  STAMP="$(date -u +%Y%m%d-%H%M%S)"
  echo "[restore] Отодвигаю текущую БД: $DB_PATH -> $DB_PATH.pre-restore-$STAMP"
  mv "$DB_PATH" "$DB_PATH.pre-restore-$STAMP"
  rm -f "$DB_PATH-wal" "$DB_PATH-shm"
fi

echo "[restore] Копирую бэкап в $DB_PATH"
cp "$BACKUP" "$DB_PATH"
chown "$CHOWN_USER:$CHOWN_USER" "$DB_PATH"
chmod 640 "$DB_PATH"

INTEGRITY="$(sqlite3 "$DB_PATH" 'PRAGMA integrity_check;')"
[ "$INTEGRITY" = "ok" ] || { echo "Восстановленная БД повреждена: $INTEGRITY" >&2; exit 1; }

if [ "$RESTART" -eq 1 ]; then
  echo "[restore] Запускаю $SERVICE"
  systemctl start "$SERVICE"
fi

echo "[restore] Готово."
