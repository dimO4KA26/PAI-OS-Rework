#!/usr/bin/env bash
# Деплой на Oracle VM (Этап 9).
#
# ВАЖНО: frontend собирается ТОЛЬКО на машине разработчика. На VM копируется
# готовый frontend/dist — ни node_modules, ни `npm run build` на микроинстансе
# с 1 ГБ RAM не запускается.
#
# Требования на машине разработчика: bash, node 22+, npm, rsync, ssh.
# Требования на VM: Ubuntu 24.04, пользователь с беспарольным sudo, порты 22/80/443.
# Перед деплоем на VM должен быть выполнен infra/setup_ubuntu.sh и заполнен
# /etc/pai-os/backend.env.
#
# Запуск:
#   DEPLOY_HOST=ubuntu@203.0.113.10 DEPLOY_USER=ubuntu infra/deploy.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEPLOY_HOST="${DEPLOY_HOST:?задайте DEPLOY_HOST=user@vm-ip}"
DEPLOY_USER="${DEPLOY_USER:-ubuntu}"
DEPLOY_SSH_OPTS="${DEPLOY_SSH_OPTS:-}"
REMOTE_APP="${REMOTE_APP:-/opt/pai-os}"
REMOTE_DIST="${REMOTE_DIST:-/var/www/pai-os/frontend}"
SERVICE="${SERVICE:-pai-os-backend}"

log() { printf '\033[1;32m[deploy]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[deploy]\033[0m %s\n' "$*" >&2; exit 1; }

ssh_run() { ssh $DEPLOY_SSH_OPTS "$DEPLOY_HOST" "$@"; }

command -v node >/dev/null 2>&1 || die "node не найден (нужен 22+)"
command -v npm >/dev/null 2>&1 || die "npm не найден"
command -v rsync >/dev/null 2>&1 || die "rsync не найден локально"
[ -f "$REPO_ROOT/VERSION" ] || die "VERSION не найден"

log "Собираю frontend локально (на VM сборки не будет)..."
cd "$REPO_ROOT/frontend"
npm ci
npm run build
[ -f dist/index.html ] || die "frontend/dist/index.html не появился"

log "Готовлю каталоги на $DEPLOY_HOST..."
ssh_run "sudo -n mkdir -p '$REMOTE_APP/backend' '$REMOTE_DIST' '$REMOTE_APP/data' '$REMOTE_APP/backups' \
  && sudo -n chown -R '$DEPLOY_USER:$DEPLOY_USER' '$REMOTE_APP/backend' '$REMOTE_DIST' \
  && sudo -n chown -R pai:pai '$REMOTE_APP/data' '$REMOTE_APP/backups'"

log "Копирую backend (без data/, .env, tests/, __pycache__)..."
rsync -az --delete \
  --exclude '__pycache__/' --exclude '*.pyc' --exclude '.venv/' \
  --exclude 'data/' --exclude '.env' --exclude 'tests/' \
  "$REPO_ROOT/backend/" "$DEPLOY_HOST:$REMOTE_APP/backend/"

# VERSION — единственный источник версии; backend читает его из /opt/pai-os/VERSION.
rsync -az "$REPO_ROOT/VERSION" "$DEPLOY_HOST:$REMOTE_APP/VERSION"

log "Копирую frontend/dist..."
rsync -az --delete "$REPO_ROOT/frontend/dist/" "$DEPLOY_HOST:$REMOTE_DIST/"

log "Применяю на сервере: venv, зависимости, миграции, перезапуск..."
ssh_run 'sudo -n bash -s' "$REMOTE_APP" "$REMOTE_DIST" "$SERVICE" "$DEPLOY_USER" <<'REMOTE'
set -euo pipefail
REMOTE_APP="$1"; REMOTE_DIST="$2"; SERVICE="$3"; DEPLOY_USER="$4"

install -d -o pai -g pai "$REMOTE_APP/data" "$REMOTE_APP/backups" "$REMOTE_DIST" "$REMOTE_APP/venv"
chown -R "$DEPLOY_USER:$DEPLOY_USER" "$REMOTE_APP/backend"
chmod -R a+rX "$REMOTE_DIST"

cd "$REMOTE_APP/backend"
if [ ! -x "$REMOTE_APP/venv/bin/python" ]; then
  sudo -u pai python3 -m venv "$REMOTE_APP/venv"
fi
sudo -u pai "$REMOTE_APP/venv/bin/pip" install --upgrade pip
sudo -u pai "$REMOTE_APP/venv/bin/pip" install -r requirements.txt
sudo -u pai env DATABASE_URL="sqlite+aiosqlite:////$REMOTE_APP/data/pai-os.db" \
  BACKUP_DIR="$REMOTE_APP/backups" \
  "$REMOTE_APP/venv/bin/alembic" -c alembic.ini upgrade head

systemctl restart "$SERVICE"
# Автозапуск и таймеры: backend — всегда, healthcheck/backup --now после первого
# успешного старта (healthcheck не должен спамить рестартами до заполнения backend.env).
systemctl enable "$SERVICE"
systemctl enable --now pai-os-healthcheck.timer pai-os-backup.timer
for _ in $(seq 1 15); do
  if curl -fsS http://127.0.0.1:8000/api/health; then
    exit 0
  fi
  sleep 2
done
echo "backend не поднялся за 30 с, смотрите: sudo journalctl -u $SERVICE -n 100" >&2
exit 1
REMOTE

log "Готово. Проверьте публичный адрес:"
log "  curl -fsS https://<домен>/api/health"
