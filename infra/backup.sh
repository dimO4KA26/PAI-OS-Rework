#!/usr/bin/env bash
# Безопасный бэкап SQLite (WAL) через встроенный .backup(), проверка целостности
# и раздельная ротация *.db и *.json. Запускается из pai-os-backup.timer.
set -euo pipefail

DB_PATH="${DB_PATH:-/opt/pai-os/data/pai-os.db}"
BACKUP_DIR="${BACKUP_DIR:-/opt/pai-os/backups}"
JSON_SOURCES="${JSON_SOURCES:-/opt/pai-os/data}"
KEEP_DB="${KEEP_DB:-14}"
KEEP_JSON="${KEEP_JSON:-30}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
TMP_DIR="$(mktemp -d "$BACKUP_DIR/.tmp.XXXXXX")"

cleanup() { rm -rf "$TMP_DIR"; }
trap cleanup EXIT

log() { printf '[backup] %s\n' "$*"; }
die() { printf '[backup] %s\n' "$*" >&2; exit 1; }

[ -f "$DB_PATH" ] || die "БД не найдена: $DB_PATH"
[ "$KEEP_DB" -gt 0 ] || die "KEEP_DB должен быть > 0"
[ "$KEEP_JSON" -gt 0 ] || die "KEEP_JSON должен быть > 0"
command -v sqlite3 >/dev/null 2>&1 || die "sqlite3 не установлен"
mkdir -p "$BACKUP_DIR"

DB_BACKUP="$TMP_DIR/pai-os-$STAMP.db"
log "Снимаю бэкап через .backup(): $DB_PATH -> $DB_BACKUP"
sqlite3 "$DB_PATH" ".backup '$DB_BACKUP'"

[ -s "$DB_BACKUP" ] || die "Бэкап пустой"
header="$(head -c 15 "$DB_BACKUP")"
[ "$header" = "SQLite format 3" ] || die "Бэкап не похож на SQLite: $header"

log "Проверяю целостность бэкапа..."
INTEGRITY="$(sqlite3 "$DB_BACKUP" 'PRAGMA integrity_check;')"
[ "$INTEGRITY" = "ok" ] || die "integrity_check провалился: $INTEGRITY"

mv "$DB_BACKUP" "$BACKUP_DIR/pai-os-$STAMP.db"
log "Бэкап БД готов: pai-os-$STAMP.db"

# JSON-файлы (офлайн-очереди, состояния) — отдельный набор и отдельная ротация.
shopt -s nullglob
JSON_FILES=("$JSON_SOURCES"/*.json)
if [ "${#JSON_FILES[@]}" -gt 0 ]; then
  for src in "${JSON_FILES[@]}"; do
    base="$(basename "$src")"
    cp "$src" "$BACKUP_DIR/${base%.json}-$STAMP.json"
  done
  log "Скопировано JSON-файлов: ${#JSON_FILES[@]}"
else
  log "JSON-файлов в $JSON_SOURCES нет — пропускаю."
fi

rotate() {
  local pattern="$1" keep="$2" label="$3"
  local files=()
  mapfile -t files < <(
    find "$BACKUP_DIR" -maxdepth 1 -type f -name "$pattern" -printf '%T@ %p\n' \
      | sort -rn | tail -n "+$((keep + 1))" | cut -d' ' -f2-
  )
  local file
  for file in "${files[@]}"; do
    [ -n "$file" ] || continue
    rm -f "$file"
    log "ротация: удалён $label $(basename "$file")"
  done
}

log "Ротация: храним $KEEP_DB *.db и $KEEP_JSON *.json"
rotate '*.db' "$KEEP_DB" 'db'
rotate '*.json' "$KEEP_JSON" 'json'
log "Готово."
