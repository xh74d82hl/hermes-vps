#!/usr/bin/env bash
# Send one Telegram alert when a systemd unit fails.
#
# Called by hermes-alert@<unit>.service, which is hooked to a unit via
#   OnFailure=hermes-alert@%n.service
# so %i here is the name of the unit that failed.
#
# Deliberately does not use `hermes send`: the gateway (or its Python env) may be
# exactly what is broken. This is curl + the Telegram Bot API, nothing else.
#
# Exit 1 = not delivered: systemd starts it again until it is. Exit 2 = no credentials: it does not.
set -uo pipefail

UNIT="${1:-unknown-unit}"
ENVF="${ALERT_ENV_FILE:-/etc/hermes-alert.env}"
STATE_DIR="/run"

log() { printf '%s\n' "$*" >&2; }

if [ ! -r "$ENVF" ]; then
  log "no $ENVF (copy alert.example.env, fill the bot token and chat id)"
  exit 2
fi
# shellcheck disable=SC1090
set -a; . "$ENVF"; set +a
if [ -z "${ALERT_BOT_TOKEN:-}" ] || [ -z "${ALERT_CHAT_ID:-}" ]; then
  log "$ENVF must define ALERT_BOT_TOKEN and ALERT_CHAT_ID"
  exit 2
fi

# One alert per unit per 5 minutes: a failing unit that systemd restarts in a loop
# must not become a message loop. The gateway watch starts every 5 minutes by itself, so that
# window would let every run of a lasting fault through: it gets six hours for each fault. systemd
# passes the exit status (from version 251; before that, all its faults share one window).
WINDOW=300 FAULT="$UNIT"
[ "$UNIT" != hermes-gateway-watch.service ] || { WINDOW=21600 FAULT="$UNIT${MONITOR_EXIT_STATUS:+.$MONITOR_EXIT_STATUS}"; }
STAMP="$STATE_DIR/hermes-alert.$(printf '%s' "$FAULT" | tr -c 'A-Za-z0-9_.-' '_')"
NOW="$(date +%s)"
# The first try leaves its stamp and its message here, and systemd removes them once there is no other
# try to make. By then the unit may have run again: its journal and exit status tell another story.
KEPT="${RUNTIME_DIRECTORY:+$RUNTIME_DIRECTORY/message}"
if [ -n "$KEPT" ] && [ -s "$KEPT" ]; then
  { IFS= read -r STAMP; MSG="$(cat)"; } < "$KEPT"
elif [ -f "$STAMP" ]; then
  LAST="$(cat "$STAMP" 2>/dev/null || echo 0)"
  case "$LAST" in ''|*[!0-9]*) LAST=0 ;; esac
  # A stamp in the future comes from a wrong clock: it would silence everything until then.
  if [ "$LAST" -le "$NOW" ] && [ $((NOW - LAST)) -lt "$WINDOW" ]; then
    log "suppressed: an alert for $UNIT was sent less than $((WINDOW / 60)) minutes ago"
    exit 0
  fi
fi

if [ -z "${MSG:-}" ]; then
  # The last lines of the journal are what make an alert actionable. The time, because it may leave late.
  TAIL="$(journalctl -u "$UNIT" -n 8 --no-pager -o cat 2>/dev/null | tail -8)"
  MSG="$(printf '🔴 %s failed on %s, %s\n\n%s' "$UNIT" "$(hostname)" "$(date '+%d/%m %H:%M')" "${TAIL:-no journal output}")"
  [ -z "$KEPT" ] || printf '%s\n%s\n' "$STAMP" "$MSG" > "$KEPT"
fi

if ! curl -fsS --max-time 20 --retry 3 --retry-all-errors \
  -X POST "https://api.telegram.org/bot${ALERT_BOT_TOKEN}/sendMessage" \
  --data-urlencode "chat_id=${ALERT_CHAT_ID}" \
  --data-urlencode "text=${MSG}" \
  --data-urlencode "disable_web_page_preview=true" >/dev/null; then
  log "telegram sendMessage failed"
  exit 1
fi
# Stamp only what was delivered: a failed send must not silence the next alert.
printf '%s\n' "$NOW" > "$STAMP" 2>/dev/null || true
log "alert sent for $UNIT"
