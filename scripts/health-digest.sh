#!/usr/bin/env bash
# Weekly health digest: the things that fail silently.
# Run by hermes-health.timer (root). Prints nothing to the user directly, it sends
# one Telegram message through notify.sh, which does not depend on the gateway.
set -uo pipefail

AGENT_USER="hermes"
AGENT_HOME="/home/$AGENT_USER"
ENVF="/etc/hermes-backup.env"
lines=()
fail=0
warn=0

as_agent() { sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" XDG_RUNTIME_DIR="/run/user/$(id -u "$AGENT_USER")" \
             DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u "$AGENT_USER")/bus" bash -lc "$1"; }

add() { lines+=("$1"); }

# The real gateway footprint. systemd's MemoryCurrent is cgroup memory.current, which
# also counts reclaimable file cache: it read 1.4 GB while the process itself was using
# ~600 MB. RssAnon from /proc is the part that can actually grow and leak.
gateway_anon_mb() {
  local pid
  pid="$(as_agent 'systemctl --user show hermes-gateway -p MainPID --value' 2>/dev/null)"
  case "${pid:-}" in ''|*[!0-9]*) return 1 ;; esac
  [ "$pid" -gt 0 ] || return 1
  awk '/^RssAnon:/ { printf "%d", $2/1024 }' "/proc/$pid/status" 2>/dev/null
}

# --- doctor.sh: failures and warnings only
DOC="$(bash /opt/hermes-vps/scripts/doctor.sh 2>&1)"
DOC_RC=$?
# A doctor that did not run prints no FAIL either: only its verdict line proves it finished.
case "$DOC_RC:$(printf '%s\n' "$DOC" | tail -n 1)" in
  0:'All clear '*|1:*' check(s) FAILED.') DOC_RAN=1 ;;
  *) DOC_RAN=0; add "doctor: non eseguito (codice $DOC_RC)"; fail=$((fail+1)) ;;
esac
FAILS="$(printf '%s\n' "$DOC" | grep -E '^\s+(FAIL|WARN)' || true)"
if [ -n "$FAILS" ]; then
  add "doctor:"
  while IFS= read -r l; do add "  $l"; done <<< "$FAILS"
  fail=$((fail + $(printf '%s\n' "$FAILS" | grep -c 'FAIL' || true)))
  warn=$((warn + $(printf '%s\n' "$FAILS" | grep -c 'WARN' || true)))
elif [ "$DOC_RAN" -eq 1 ]; then
  add "doctor: tutto ok"
fi

# --- cron: jobs that are late, failing, or unable to deliver
# Use the exit code. Grepping the text for "issue" matched the healthy line
# "✓ Cron doctor found no issues" and reported a problem every week.
CRON="$(as_agent 'hermes cron doctor' 2>&1)"
CRON_RC=$?
if [ "$CRON_RC" -eq 127 ]; then
  add "cron: hermes non eseguibile"
  fail=$((fail+1))
elif [ "$CRON_RC" -ne 0 ]; then
  add "cron: ci sono problemi"
  CRON_LINES="$(printf '%s\n' "$CRON" | grep -E '^ +- ' | head -6 || true)"
  [ -n "$CRON_LINES" ] || CRON_LINES="$(printf '%s\n' "$CRON" | head -3)"
  while IFS= read -r l; do add "  ${l:0:130}"; done <<< "$CRON_LINES"
  fail=$((fail+1))
else
  add "cron: nessun problema"
fi

# --- backup: age of the newest snapshot, next scheduled run, next check of all the data
if [ -r "$ENVF" ] && command -v restic >/dev/null 2>&1; then
  AGE="$(set -a; . "$ENVF"; set +a; HOME=/root restic snapshots --no-lock --latest 1 --json 2>/dev/null | python3 -c '
import sys, json, datetime
try: s = json.load(sys.stdin)
except Exception: raise SystemExit(0)
if not s: raise SystemExit(0)
t = datetime.datetime.fromisoformat(s[-1]["time"].replace("Z", "+00:00"))
print(int((datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() // 3600))
' 2>/dev/null)"
  case "${AGE:-}" in
    ''|*[!0-9]*) add "backup: non riesco a leggere l'ultimo snapshot"; fail=$((fail+1)) ;;
    *) if [ "$AGE" -le 36 ]; then add "backup: ultimo snapshot ${AGE}h fa"
       else add "backup: ultimo snapshot ${AGE}h fa, troppo vecchio"; fail=$((fail+1)); fi ;;
  esac
  next_run() { systemctl list-timers "$1" --no-pager 2>/dev/null | sed -n '2p' | awk '{print $1, $2, $3}'; }
  NEXT="$(next_run hermes-backup.timer)"
  [ -n "$NEXT" ] && add "backup: prossimo giro $NEXT"
  NEXT="$(next_run hermes-backup-check.timer)"
  [ -n "$NEXT" ] && add "backup: prossima lettura completa $NEXT"
else
  add "backup: configurazione non leggibile"; warn=$((warn+1))
fi

# --- host: disk, memory, gateway
DISK="$(df -P / | awk 'NR==2 {gsub("%","",$5); print $5}')"
AVAIL="$(df -h / | awk 'NR==2 {print $4}')"
add "disco: ${DISK}% usato, ${AVAIL} liberi"
[ "${DISK:-0}" -ge 85 ] && fail=$((fail+1)) && add "  ^ oltre la soglia"

MEM="$(free -m | awk '/^Mem:/ {print $7}')"
add "memoria: ${MEM} MB disponibili"
[ "${MEM:-9999}" -le 250 ] && warn=$((warn+1)) && add "  ^ poca memoria libera"

RSS="$(gateway_anon_mb)"
case "$RSS" in
  ''|*[!0-9]*) add "gateway: non leggibile"; warn=$((warn+1)) ;;
  *) add "gateway: ${RSS} MB" ; [ "$RSS" -ge 700 ] && warn=$((warn+1)) && add "  ^ sopra i 700 MB" ;;
esac
UP="$(as_agent 'systemctl --user show hermes-gateway -p ActiveState --value' 2>/dev/null)"
[ "$UP" = "active" ] || { add "gateway: non attivo ($UP)"; fail=$((fail+1)); }

# --- google: a 7-day refresh token dies silently, so report its age
TOK="$AGENT_HOME/.hermes/google_token.json"
if [ -f "$TOK" ]; then
  AGE_D=$(( ( $(date +%s) - $(stat -c %Y "$TOK") ) / 86400 ))
  if as_agent 'hermes-python ~/.hermes/skills/productivity/google-workspace/scripts/setup.py --check' >/dev/null 2>&1; then
    add "google: token valido (aggiornato ${AGE_D}g fa)"
  else
    add "google: token non valido, riautorizza (setup.py --auth-url)"; fail=$((fail+1))
  fi
  [ "$AGE_D" -ge 5 ] && warn=$((warn+1)) && add "  ^ se l'app OAuth è in Testing scade al settimo giorno"
fi

# --- message
HEAD="Salute Hermes: $([ "$fail" -gt 0 ] && echo "$fail problemi" || echo "ok")"
[ "$warn" -gt 0 ] && HEAD="$HEAD, $warn avvisi"
printf '%s\n\n%s\n' "$HEAD" "$(printf '%s\n' "${lines[@]}")" | /usr/local/sbin/hermes-notify
