#!/usr/bin/env bash
# Сетевой egress-фильтр для процесса backend (внутри него работает yt-dlp).
#
# Блокирует ИСХОДЯЩИЕ соединения пользователя backend к приватным, loopback,
# link-local, metadata- и иным непубличным адресам:
#   0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16,
#   172.16.0.0/12, 192.168.0.0/16, ::1, fc00::/7, fe80::/10,
#   плюс IPv4-mapped IPv6 (::ffff:0.0.0.0/104, ::ffff:10.0.0.0/104,
#   ::ffff:100.64.0.0/106, ::ffff:127.0.0.0/104, ::ffff:169.254.0.0/112,
#   ::ffff:172.16.0.0/108, ::ffff:192.168.0.0/112).
#
# Два осознанных исключения (оба — до drop-правил):
#   1) ct state established,related accept — ответные пакеты на уже
#      установленные соединения. Без этого правила backend не смог бы
#      отвечать Caddy/root на 127.0.0.1:8000, и сайт лёг бы.
#   2) DNS systemd-resolved (127.0.0.53 и ::1) — без него backend не сможет
#      резолвить имена внешних API (Gemini, Groq, Telegram).
#
# Правила применяются только к UID пользователя backend, поэтому входящий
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
    # Ответы на уже установленные соединения (backend -> Caddy/root на
    # 127.0.0.1). Стоит ДО всех drop-правил, иначе цикл отбросит ответы.
    meta skuid ${UID_NUM} ct state established,related accept
    # DNS systemd-resolved — иначе не резолвятся имена внешних API.
    meta skuid ${UID_NUM} udp dport 53 ip daddr 127.0.0.53 accept
    meta skuid ${UID_NUM} tcp dport 53 ip daddr 127.0.0.53 accept
    meta skuid ${UID_NUM} udp dport 53 ip6 daddr ::1 accept
    meta skuid ${UID_NUM} tcp dport 53 ip6 daddr ::1 accept
    # Запрет приватных / loopback / link-local / metadata / непубличных.
    meta skuid ${UID_NUM} ip daddr 0.0.0.0/8 drop
    meta skuid ${UID_NUM} ip daddr 10.0.0.0/8 drop
    meta skuid ${UID_NUM} ip daddr 100.64.0.0/10 drop
    meta skuid ${UID_NUM} ip daddr 172.16.0.0/12 drop
    meta skuid ${UID_NUM} ip daddr 192.168.0.0/16 drop
    meta skuid ${UID_NUM} ip daddr 169.254.0.0/16 drop
    meta skuid ${UID_NUM} ip daddr 127.0.0.0/8 drop
    meta skuid ${UID_NUM} ip6 daddr ::1 drop
    meta skuid ${UID_NUM} ip6 daddr fc00::/7 drop
    meta skuid ${UID_NUM} ip6 daddr fe80::/10 drop
    # IPv4-mapped IPv6 — те же диапазоны, что и выше.
    meta skuid ${UID_NUM} ip6 daddr ::ffff:0.0.0.0/104 drop
    meta skuid ${UID_NUM} ip6 daddr ::ffff:10.0.0.0/104 drop
    meta skuid ${UID_NUM} ip6 daddr ::ffff:100.64.0.0/106 drop
    meta skuid ${UID_NUM} ip6 daddr ::ffff:127.0.0.0/104 drop
    meta skuid ${UID_NUM} ip6 daddr ::ffff:169.254.0.0/112 drop
    meta skuid ${UID_NUM} ip6 daddr ::ffff:172.16.0.0/108 drop
    meta skuid ${UID_NUM} ip6 daddr ::ffff:192.168.0.0/112 drop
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

  log "Входящий запрос root/caddy -> 127.0.0.1:8000 (ожидаем ответ backend):"
  root_code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/api/health 2>/dev/null)" && root_rc=0 || root_rc=$?
  if [ "$root_rc" -eq 0 ] && [ "$root_code" = "200" ]; then
    log "  ok: backend ответил (HTTP 200)"
  elif [ "$root_rc" -eq 7 ]; then
    log "  warn: backend не запущен (connection refused) — проверьте после старта"
  else
    log "  ПЛОХО: ответ от 127.0.0.1:8000 не дошёл (curl rc=$root_rc, код ${root_code:-—}) — возможно, сломано правило established"
    status=1
  fi

  log "Блокировка новых исходящих соединений от $PAI_USER (ожидаем ошибку или таймаут):"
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
