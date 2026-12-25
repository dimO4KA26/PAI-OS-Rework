#!/usr/bin/env bash
# Этап 9: первичная настройка Oracle Cloud VM.Standard.E2.1.Micro (Ubuntu 24.04, 1 ГБ RAM).
# Запускать из root:  sudo bash infra/setup_ubuntu.sh
#
# Скрипт идемпотентен: повторный запуск безопасен. Сборка frontend здесь НЕ нужна —
# на VM попадает только готовый frontend/dist (см. infra/deploy.sh).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_USER="${PAI_USER:-pai}"
APP_DIR="${PAI_APP_DIR:-/opt/pai-os}"
DATA_DIR="$APP_DIR/data"
BACKUP_DIR="$APP_DIR/backups"
LOG_DIR="/var/log/pai-os"
ENV_DIR="/etc/pai-os"
ENV_FILE="$ENV_DIR/backend.env"
CADDY_ENV="$ENV_DIR/caddy.env"
SWAP_SIZE_MB="${PAI_SWAP_MB:-2048}"

log() { printf '\033[1;32m[setup]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[setup]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[setup]\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Запустите скрипт от root: sudo bash infra/setup_ubuntu.sh"

if [ "$( . /etc/os-release; printf '%s' "$VERSION_ID" )" != "24.04" ]; then
  warn "Проверено на Ubuntu 24.04; у вас $VERSION_ID — состав пакетов может отличаться."
fi

log "Обновляем пакеты и ставим базовые зависимости..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
  python3 python3.12-venv python3.12-dev \
  git curl ca-certificates gnupg gpg sqlite3 ffmpeg rsync nftables ufw

log "Создаём swap ${SWAP_SIZE_MB} МБ (обязательно для инстанса с 1 ГБ RAM)..."
if [ -e /swapfile ] || swapon --show --noheadings | grep -q .; then
  log "Swap уже есть — пропускаем создание."
else
  fallocate -l "${SWAP_SIZE_MB}M" /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || printf '/swapfile none swap sw 0 0\n' >> /etc/fstab
fi
printf 'vm.swappiness=10\n' > /etc/sysctl.d/99-pai-os.conf
sysctl -q -p /etc/sysctl.d/99-pai-os.conf

log "Создаём системного пользователя $APP_USER..."
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
fi

log "Создаём каталоги и права..."
mkdir -p "$APP_DIR/backend" "$APP_DIR/infra" "$DATA_DIR" "$BACKUP_DIR" "$LOG_DIR" \
  /var/www/pai-os/frontend "$ENV_DIR"
# venv создаём заранее с владельцем APP_USER, чтобы первый
# `sudo -u pai python3 -m venv` в deploy.sh не упал с PermissionError.
install -d -o "$APP_USER" -g "$APP_USER" "$APP_DIR/venv"
chown -R "$APP_USER:$APP_USER" "$DATA_DIR" "$BACKUP_DIR" "$LOG_DIR"
chmod 750 "$DATA_DIR" "$BACKUP_DIR"

log "Ставим Caddy (автоматический HTTPS)..."
if ! command -v caddy >/dev/null 2>&1; then
  apt-get install -y debian-keyring debian-archive-keyring apt-transport-https
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
    | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
    > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y
  apt-get install -y caddy
fi

log "Домен и email для HTTPS..."
DOMAIN="${PAI_DOMAIN:-}"
EMAIL="${PAI_ACME_EMAIL:-}"
if [ -z "$DOMAIN" ]; then
  read -rp 'Домен вида pai.example.com (A-запись уже указывает на этот IP): ' DOMAIN
fi
if [ -z "$EMAIL" ]; then
  read -rp "Email для Let's Encrypt (уведомления об истечении сертификата): " EMAIL
fi
[ -n "$DOMAIN" ] || die "PAI_DOMAIN не задан."
[ -n "$EMAIL" ] || die "PAI_ACME_EMAIL не задан."

umask 077
printf 'PAI_DOMAIN=%s\nPAI_ACME_EMAIL=%s\n' "$DOMAIN" "$EMAIL" > "$CADDY_ENV"
chmod 600 "$CADDY_ENV"

log "Устанавливаем Caddyfile и drop-in с переменными окружения..."
install -m 0644 "$SCRIPT_DIR/Caddyfile" /etc/caddy/Caddyfile
mkdir -p /etc/systemd/system/caddy.service.d
cat > /etc/systemd/system/caddy.service.d/10-pai-os.conf <<EOF
[Service]
EnvironmentFile=$CADDY_ENV
EOF
systemctl daemon-reload
if ! PAI_DOMAIN="$DOMAIN" PAI_ACME_EMAIL="$EMAIL" caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1; then
  die "Caddyfile не прошёл проверку: caddy validate --config /etc/caddy/Caddyfile"
fi
log "Включаем и перезапускаем Caddy (подхватываем drop-in с переменными)..."
systemctl enable caddy >/dev/null
systemctl restart caddy
systemctl is-active --quiet caddy || die "Caddy не активен после restart"

log "Настраиваем UFW (22, 80, 443)..."
ufw allow 22/tcp >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null

log "Устанавливаем systemd-юниты и скрипты..."
install -m 0644 "$SCRIPT_DIR/pai-os-backend.service" /etc/systemd/system/pai-os-backend.service
install -m 0644 "$SCRIPT_DIR/pai-os-healthcheck.service" /etc/systemd/system/pai-os-healthcheck.service
install -m 0644 "$SCRIPT_DIR/pai-os-healthcheck.timer" /etc/systemd/system/pai-os-healthcheck.timer
install -m 0644 "$SCRIPT_DIR/pai-os-backup.service" /etc/systemd/system/pai-os-backup.service
install -m 0644 "$SCRIPT_DIR/pai-os-backup.timer" /etc/systemd/system/pai-os-backup.timer
install -m 0644 "$SCRIPT_DIR/pai-os-egress.service" /etc/systemd/system/pai-os-egress.service
for _script in healthcheck.sh backup.sh restore.sh egress-rules.sh; do
  if [ "$(readlink -f "$SCRIPT_DIR/$_script")" = "$(readlink -f "$APP_DIR/infra/$_script")" ]; then
    chmod 0755 "$APP_DIR/infra/$_script"
  else
    install -m 0755 "$SCRIPT_DIR/$_script" "$APP_DIR/infra/$_script"
  fi
done
systemctl daemon-reload
systemctl enable pai-os-backend.service >/dev/null
systemctl enable pai-os-healthcheck.timer >/dev/null
# healthcheck запускаем --now только в deploy.sh, когда backend.env уже заполнен.
systemctl enable --now pai-os-backup.timer >/dev/null
systemctl enable pai-os-egress.service >/dev/null

log "Ставим egress-фильтр (nftables) для пользователя $APP_USER..."
PAI_USER="$APP_USER" bash "$APP_DIR/infra/egress-rules.sh"

log "Готово. Следующие шаги:"
cat <<EOF
  1) Заполните секреты:   sudoedit $ENV_FILE   (см. docs/AI_KEYS_SETUP.md)
     chmod 600 $ENV_FILE
     Скопировать шаблон:  sudo install -m 600 $REPO_ROOT/.env.example $ENV_FILE
  2) Соберите frontend на машине разработчика и задеплойте:
     DEPLOY_HOST=ubuntu@<IP> DEPLOY_USER=ubuntu infra/deploy.sh
  3) Проверьте:          curl -fsS https://$DOMAIN/api/health
  4) Проверьте egress:   sudo bash $APP_DIR/infra/egress-rules.sh --verify
  5) Бэкап:             sudo systemctl list-timers | grep pai-os
EOF
