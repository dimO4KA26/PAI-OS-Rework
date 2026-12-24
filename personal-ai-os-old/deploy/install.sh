#!/usr/bin/env bash
# Personal AI OS - one-shot server installer for Ubuntu 22.04 / 24.04 on Oracle Cloud.
#
# Usage (as root, from /opt/personal-ai-os):
#   sudo bash deploy/install.sh <domain> [email]
# Examples:
#   sudo bash deploy/install.sh 152-67-12-34.sslip.io
#   sudo bash deploy/install.sh 152-67-12-34.sslip.io me@example.com
#
# The domain must already resolve to this server (sslip.io resolves automatically).
set -euo pipefail

APP_DIR="/opt/personal-ai-os"
APP_USER="ubuntu"
DOMAIN="${1:-}"
EMAIL="${2:-}"

if [[ $EUID -ne 0 ]]; then
  echo "ERROR: run as root: sudo bash deploy/install.sh <domain> [email]" >&2
  exit 1
fi

if [[ ! -f "$APP_DIR/.env" ]]; then
  echo "ERROR: $APP_DIR/.env not found. Upload your .env before installing (chmod 600)." >&2
  exit 1
fi

cd "$APP_DIR"

echo "==> Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
  ca-certificates curl gnupg rsync nginx certbot python3-certbot-nginx \
  build-essential software-properties-common iptables-persistent

# Python 3.12: default on 24.04, deadsnakes PPA on 22.04.
. /etc/os-release
if [[ "${VERSION_ID:-}" == "22.04" ]]; then
  add-apt-repository -y ppa:deadsnakes/ppa
  apt-get update -y
fi
apt-get install -y --no-install-recommends python3.12 python3.12-venv python3.12-dev

echo "==> Configuring swap for low-memory instances"
MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [[ "$MEM_MB" -lt 2048 ]] && ! swapon --show | grep -q .; then
  echo "RAM is ${MEM_MB} MB, creating a 2 GB swap file"
  if ! fallocate -l 2G /swapfile 2>/dev/null; then
    dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  fi
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> Creating virtualenv and installing Python dependencies"
python3.12 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/python" -m pip install --upgrade pip wheel
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

echo "==> Setting permissions"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 600 "$APP_DIR/.env"
mkdir -p "$APP_DIR/data/backups" "$APP_DIR/data/tmp"
chown -R "$APP_USER:$APP_USER" "$APP_DIR/data"

echo "==> Installing systemd unit"
install -m 644 "$APP_DIR/deploy/personal-ai-os.service" /etc/systemd/system/personal-ai-os.service
systemctl daemon-reload
systemctl enable personal-ai-os
systemctl restart personal-ai-os

echo "==> Opening HTTP/HTTPS ports in the OS firewall"
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 'Nginx Full' || true
fi
if command -v iptables >/dev/null 2>&1; then
  for port in 80 443; do
    iptables -C INPUT -p tcp --dport "$port" -j ACCEPT 2>/dev/null \
      || iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT || true
  done
  if command -v netfilter-persistent >/dev/null 2>&1; then
    netfilter-persistent save || true
  fi
fi

if [[ -n "$DOMAIN" ]]; then
  echo "==> Configuring nginx for $DOMAIN"
  sed "s/__DOMAIN__/$DOMAIN/g" "$APP_DIR/deploy/nginx-personal-ai-os.conf" \
    > /etc/nginx/sites-available/personal-ai-os
  ln -sf /etc/nginx/sites-available/personal-ai-os /etc/nginx/sites-enabled/personal-ai-os
  rm -f /etc/nginx/sites-enabled/default
  nginx -t
  systemctl reload nginx

  echo "==> Requesting Let's Encrypt certificate"
  if [[ -n "$EMAIL" ]]; then
    if ! certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos -m "$EMAIL" --redirect; then
      echo "WARNING: certbot failed. Check DNS and that ports 80/443 are open in the VCN." >&2
    fi
  else
    if ! certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos \
      --register-unsafely-without-email --redirect; then
      echo "WARNING: certbot failed. Check DNS and that ports 80/443 are open in the VCN." >&2
    fi
  fi
  systemctl reload nginx
else
  echo "WARNING: no domain passed, nginx was not configured. Re-run with a domain later."
fi

echo "==> Waiting for the service to become healthy"
for _ in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    HEALTHY=1
    break
  fi
  sleep 2
done

if [[ "${HEALTHY:-0}" == "1" ]]; then
  echo "==> OK: $(curl -fsS http://127.0.0.1:8000/health)"
else
  echo "WARNING: /health did not respond. Check: journalctl -u personal-ai-os -n 100 --no-pager" >&2
fi

echo
echo "Install complete."
echo "  Service: systemctl status personal-ai-os"
echo "  Logs:    journalctl -u personal-ai-os -f"
if [[ -n "$DOMAIN" ]]; then
  echo "  Public:  https://$DOMAIN/health"
fi
