#!/usr/bin/env bash
# Сетевой egress-фильтр для процесса backend (внутри него работает yt-dlp).
#
# Блокирует ИСХОДЯЩИЕ соединения пользователя backend к приватным, loopback,
# link-local и metadata-адресам:
#   10.0.0.0/8, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16,
#   ::1, fc00::/7, fe80::/10
#
# Исключение — DNS systemd-resolved (127.0.0.53 и ::1): без него backend не
# сможет резолвить имена внешних API (Gemini, Groq, Telegram). Это
# осознанное и единственное послабление loopback-блока.
#
# Правила применяются только к UID пользователя backend, поэтому локальный
# проброс Caddy (root) -> 127.0.0.1:8000 продолжает работать.
#
# Использование:
#   sudo bash egress-rules.sh            # применить правила
#   sudo bash egress-rules.sh --verify   # проверить на сервере
set -euo pipefail

PAI_USER="${PAI_USER:-pai}"
RULES_FILE="${PAI_RULES_FILE:-/etc/nftables.d/pai-egress.nft}"
MODE="${1:-apply}"

log() { printf '[egress] %s\n' "$*"; }
die() { printf '[egress] %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Только root: sudo bash egress-rules.sh"
command -v nft >/dev/null 2>&1 || die "nftables не найден: apt-get install -y nftables"
id "$PAI_USER" >/dev/null 2>&1 || die "Пользователь $PAI_USER не найден"
UID_NUM="$(id -u "$PAI_USER")"

rules() {
  cat <<EOF
table inet pai_egress {
  chain output {
    type filter hook output priority 0; policy accept;
    # DNS systemd-resolved — иначе не резолвятся имена внешних API.
    meta skuid ${UID_NUM} udp dport 53 ip daddr 127.0.0.53 accept
    meta skuid ${UID_NUM} tcp dport 53 ip daddr 127.0.0.53 accept
    meta skuid ${UID_NUM} udp dport 53 ip6 daddr ::1 accept
    meta skuid ${UID_NUM} tcp dport 53 ip6 daddr ::1 accept
    # Запрет приватных / loopback / link-local / metadata адресов.
    meta skuid ${UID_NUM} ip daddr 10.0.0.0/8 drop
    meta skuid ${UID_NUM} ip daddr 172.16.0.0/12 drop
    meta skuid ${UID_NUM} ip daddr 192.168.0.0/16 drop
    meta skuid ${UID_NUM} ip daddr 169.254.0.0/16 drop
    meta skuid ${UID_NUM} ip daddr 127.0.0.0/8 drop
    meta skuid ${UID_NUM} ip6 daddr ::1 drop
    meta skuid ${UID_NUM} ip6 daddr fc00::/7 drop
    meta skuid ${UID_NUM} ip6 daddr fe80::/10 drop
  }
}
EOF
}

apply_rules() {
  mkdir -p "$(dirname "$RULES_FILE")"
  rules > "$RULES_FILE"
  nft delete table inet pai_egress 2>/dev/null || true
  nft -f "$RULES_FILE"
  log "Правила установлены в $RULES_FILE (пользователь $PAI_USER, uid $UID_NUM)."
  nft list table inet pai_egress
}

verify_rules() {
  nft list table inet pai_egress
  echo
  status=0
  log "Блокировка приватных/metadata/loopback (ожидаем ошибку или таймаут):"
  for target in \
    http://169.254.169.254/latest/meta-data/ \
    http://10.0.0.1/ \
    http://172.16.0.1/ \
    http://192.168.1.1/ \
    http://127.0.0.1:8000/api/health
  do
    if runuser -u "$PAI_USER" -- curl -sS --max-time 5 -o /dev/null "$target" 2>/dev/null; then
      log "  ПЛОХО: $target доступен — правило не работает!"
      status=1
    else
      log "  ok: $target заблокирован"
    fi
  done
  log "DNS (ожидаем успех):"
  if runuser -u "$PAI_USER" -- getent hosts generativelanguage.googleapis.com >/dev/null 2>&1; then
    log "  ok: имена резолвятся"
  else
    log "  ПЛОХО: DNS не работает — проверьте исключение 127.0.0.53/::1"
    status=1
  fi
  log "Публичный egress (ожидаем HTTP-ответ):"
  code="$(runuser -u "$PAI_USER" -- curl -sS --max-time 8 -o /dev/null -w '%{http_code}' https://generativelanguage.googleapis.com 2>/dev/null || true)"
  if [ -n "$code" ] && [ "$code" != "000" ]; then
    log "  ok: публичный egress работает (HTTP $code)"
  else
    log "  ПЛОХО: публичный egress заблокирован"
    status=1
  fi
  exit "$status"
}

case "$MODE" in
  apply) apply_rules ;;
  --verify) verify_rules ;;
  *) die "Неизвестный режим: $MODE (apply|--verify)" ;;
esac
