#!/usr/bin/env bash
# Read-only health check for the box. Run as root:  sudo ./scripts/doctor.sh
# Changes nothing; prints OK / WARN / FAIL per check and exits non-zero if anything FAILs.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
. "$HERE/vars.env"
AGENT_USER="${AGENT_USER:-hermes}"
AGENT_HOME="/home/$AGENT_USER"
AGENT_UID="$(id -u "$AGENT_USER" 2>/dev/null || echo 0)"
FAIL=0

ok()   { printf '  OK    %s\n' "$*"; }
warn() { printf '  WARN  %s\n' "$*"; }
bad()  { printf '  FAIL  %s\n' "$*"; FAIL=$((FAIL+1)); }
head_() { printf '\n%s\n' "$*"; }
job() { # name of a timer and its service, installer
  systemctl is-enabled "$1.timer" >/dev/null 2>&1 \
    && ok "$1.timer enabled" || warn "$1.timer not enabled (run scripts/$2)"
  last_run "$1"
}
last_run() { # name of a service. Two sources: systemd forgets at a reboot, and a full disk keeps no file
  local file="/var/lib/hermes-last-run/$1" result="" days=""
  if [ -e "$file" ]; then   # written by its ExecStopPost; none before the first run
    result="$(awk 'NR == 1 { print $1 }' "$file")"
    days="$(days_since "$file" 2)" || result=""
    case "$result" in
      success) ;;
      resources|protocol|timeout|exit-code|signal|core-dump|watchdog|start-limit-hit|oom-kill|exec-condition)
        bad "last $1 run failed ($result, $days day(s) ago)"; return ;;
      *) warn "cannot tell how the last $1 run ended ($file)" ;;
    esac
  fi
  systemctl is-failed --quiet "$1.service" 2>/dev/null && bad "last $1 run failed"
}
days_since() { # file, field with a past time in seconds: whole days since then; fails when there is none
  local since now
  now="$(date +%s)"
  since="$(awk -v field="$2" 'NR == 1 { print $field }' "$1" 2>/dev/null)"
  case "$since" in ''|*[!0-9]*) return 1 ;; esac
  [ "$since" -le "$now" ] && echo $(( (now - since) / 86400 ))
}

as_agent() { sudo -iu "$AGENT_USER" env HOME="$AGENT_HOME" XDG_RUNTIME_DIR="/run/user/$AGENT_UID" PATH="$AGENT_HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" bash -lc "$*"; }

head_ "System"
printf '  %s | %s | load %s\n' "$(hostname)" "$(. /etc/os-release && echo "$PRETTY_NAME")" "$(cut -d' ' -f1-3 /proc/loadavg)"
free -h | sed -n '1,2p' | sed 's/^/  /'
df -h / | tail -1 | sed 's/^/  /'
[ -n "$(swapon --show 2>/dev/null)" ] && ok "swap active" || bad "no swap"
if [ -e /run/reboot-required ]; then
  # Birth, not mtime: every new kernel package rewrites the file and would restart the count.
  REBOOT_SINCE="$(stat -c %W /run/reboot-required 2>/dev/null || true)"
  case "$REBOOT_SINCE" in ''|0|*[!0-9]*) REBOOT_SINCE="$(stat -c %Y /run/reboot-required)" ;; esac
  warn "reboot required for $(( ( $(date +%s) - REBOOT_SINCE ) / 86400 )) day(s) (running kernel $(uname -r))"
else
  ok "no reboot pending"
fi

head_ "SSH hardening"
# Ask sshd, not the drop-in: the first value it reads wins, so a file can say "no" and lose.
SSHD_CONF="$(sshd -T 2>/dev/null || true)"
sshd_off() { # keyword, label
  local value
  value="$(awk -v k="$1" '$1 == k { print $2; exit }' <<< "$SSHD_CONF")"
  case "$value" in
    no) ok "$2 disabled" ;;
    '') bad "$2: cannot read the effective setting (sshd -T)" ;;
    *) bad "$2 not disabled (effective value: $value)" ;;
  esac
}
sshd_off passwordauthentication "password auth"
sshd_off permitrootlogin "root login"
sshd_off kbdinteractiveauthentication "keyboard-interactive auth"

head_ "Firewall"
if command -v ufw >/dev/null 2>&1; then
  UFW_STATUS="$(ufw status 2>/dev/null || true)"
  case "$UFW_STATUS" in *'Status: active'*)
    ok "ufw active"; ufw status numbered | grep -E 'ALLOW' | sed 's/^/        /'
  ;;
  *) bad "ufw inactive" ;;
  esac
else
  warn "ufw not installed"
fi

head_ "fail2ban"
F2B_LOG=/var/log/fail2ban.log
if ! command -v fail2ban-client >/dev/null 2>&1; then
  warn "fail2ban not installed"
elif ! systemctl is-active --quiet fail2ban 2>/dev/null; then
  bad "fail2ban installed but not active"
else
  ok "fail2ban active"
  # Active is not enough: with a missing tool every ban fails and the service stays up.
  # Count since the last start, so a repaired box goes green; unknown start = whole log.
  F2B_TS="$(systemctl show fail2ban -p ActiveEnterTimestamp --value --timestamp=unix 2>/dev/null || true)"
  case "$F2B_TS" in
    @[0-9]*) F2B_SINCE="$(date -d "$F2B_TS" '+%F %T')" ;;
    *) F2B_SINCE="" ;;
  esac
  # Rotation moves this run's lines away, so read the rotated files too; zcat -f takes plain
  # and compressed ones. Timestamps sort as text. Prints: failed bans, lines from this run.
  F2B_COUNT="$(zcat -fq -- "$F2B_LOG"* 2>/dev/null | LC_ALL=C awk -v since="$F2B_SINCE" '
    /^[0-9]/ && ($1 " " $2) >= since { seen++; if (index($0, "Failed to execute ban")) bad++ }
    END { print bad+0, seen+0 }'; exit "${PIPESTATUS[0]}")"
  F2B_READ=$?
  if [ "${F2B_COUNT% *}" -gt 0 ]; then
    bad "${F2B_COUNT% *} ban(s) failed since fail2ban started (see $F2B_LOG*, fix, restart fail2ban)"
  elif [ "$F2B_READ" -ne 0 ] || [ ! -r "$F2B_LOG" ] || [ "${F2B_COUNT#* }" -eq 0 ]; then
    # Not one line since the start means the log is not where we look: that proves nothing.
    warn "cannot read this run's log ($F2B_LOG*): fail2ban may be banning nobody"
  else
    ok "no failed bans since fail2ban started"
  fi
fi

head_ "Users"
id "$AGENT_USER" >/dev/null 2>&1 && ok "agent user $AGENT_USER exists" || bad "agent user $AGENT_USER missing"
AGENT_GROUPS="$(id -nG "$AGENT_USER" 2>/dev/null || true)"
case " $AGENT_GROUPS " in *' sudo '*|*' docker '*)
  bad "$AGENT_USER is in sudo/docker group (should not be)" ;;
  *) ok "$AGENT_USER has no sudo/docker" ;;
esac
[ "$(loginctl show-user "$AGENT_USER" -p Linger --value 2>/dev/null)" = yes ] \
  && ok "linger enabled (user services survive reboot)" || warn "linger disabled"

head_ "Hermes gateway"
if [ "$(as_agent 'systemctl --user is-active hermes-gateway' 2>/dev/null)" = active ]; then
  ok "hermes-gateway active"
  as_agent 'systemctl --user show hermes-gateway -p ActiveEnterTimestamp --value'
else
  bad "hermes-gateway not active"
fi
as_agent 'hermes config check 2>&1 | grep -E "Config version" ' | sed 's/^/  /'
job hermes-gateway-watch install-ops.sh
# The watch tells an outage once, and never that it cannot read the file: say here what lasts.
WATCH="/var/lib/hermes-gateway-watch"
DAYS="$(days_since "$WATCH/outage" 2)" && [ "$DAYS" -ge 1 ] \
  && warn "gateway stopped or cut off from Telegram for $DAYS day(s)"
DAYS="$(days_since "$WATCH/unreadable" 1)" && [ "$DAYS" -ge 1 ] \
  && warn "gateway_state.json unreadable for $DAYS day(s): the gateway watch cannot see Telegram"

head_ "Other scheduled jobs"
job hermes-guard install-ops.sh
job hermes-health install-ops.sh
last_run hermes-bank-sync   # optional, so no word about its timer

head_ "Failure alerts"
UNSENT="$(systemctl list-units --all --plain --no-legend 'hermes-alert@*' 2>/dev/null \
  | awk '$3 == "activating" || $3 == "failed" { print $3, $1 }')"
[ -n "$UNSENT" ] || ok "no alert waiting to leave"
while read -r state unit; do
  about="${unit#hermes-alert@}"; about="${about%.service}"
  case "$state" in
    activating) warn "alert about $about not delivered yet, systemd keeps trying" ;;
    failed) warn "alert about $about never delivered (see: journalctl -u $unit)" ;;
  esac
done <<< "$UNSENT"

head_ "Secrets permissions"
mapfile -d '' -t BANK_FILES < <(find "$AGENT_HOME/.hermes/enablebanking" -type f -print0 2>/dev/null)
for f in "$AGENT_HOME/.hermes/.env" "$AGENT_HOME/.hermes/auth.json" \
         "$AGENT_HOME/.hermes/google_token.json" "$AGENT_HOME/.hermes/google_client_secret.json" \
         "$AGENT_HOME/.hermes/finance/finance.db" "${BANK_FILES[@]}" \
         /etc/hermes-backup.env /etc/hermes-alert.env; do
  [ -e "$f" ] || continue
  mode="$(stat -c '%a' "$f")"
  case "$mode" in
    600|400) ok "$(basename "$f") $mode" ;;
    *) bad "$(basename "$f") is $mode (should be 600)" ;;
  esac
done

head_ "Voice"
command -v ffmpeg >/dev/null 2>&1 && ok "ffmpeg $(ffmpeg -version | head -1 | awk '{print $3}')" || warn "ffmpeg missing (voice bubbles need it)"
# Version order: the glob puts 3.14.10 before 3.14.9.
PY="$(for p in "$AGENT_HOME"/.hermes/tools/python-*/bin/python3; do [ -x "$p" ] && echo "$p"; done | sort -V | tail -n 1)"
if [ -n "$PY" ] && sudo -u "$AGENT_USER" "$PY" -c 'import edge_tts' >/dev/null 2>&1; then
  ok "edge-tts importable in the gateway interpreter"
else
  warn "edge-tts not importable (run scripts/install-voice.sh)"
fi
as_agent 'grep -q "^GROQ_API_KEY=." ~/.hermes/.env 2>/dev/null' && ok "GROQ_API_KEY set" || warn "GROQ_API_KEY not set (voice input off)"
as_agent 'grep -qE "^voice:|auto_tts:" ~/.hermes/config.yaml 2>/dev/null' \
  && ok "voice block present" || warn "no voice block in config.yaml"

head_ "Google"
if [ -e "$AGENT_HOME/.hermes/google_token.json" ]; then
  S="$AGENT_HOME/.hermes/skills/productivity/google-workspace/scripts/setup.py"
  if [ -f "$S" ] && as_agent "$AGENT_HOME/.local/bin/hermes-python $S --check" >/dev/null 2>&1; then
    ok "google auth valid (--check)"
  else
    warn "google token present but --check failed (re-authorize: setup.py --auth-url)"
  fi
else
  warn "google not configured (optional)"
fi

head_ "Telegram / cron"
as_agent 'hermes pairing list 2>/dev/null | sed -n "/Approved/,/^$/p"' | sed 's/^/  /'
JOBS="$(as_agent 'hermes cron list 2>/dev/null | grep -c "\[active\]"')"
[ "${JOBS:-0}" -ge 1 ] && ok "$JOBS active cron job(s)" || warn "no active cron jobs"

head_ "Reminders"
if [ -x /usr/local/bin/hermes-remind ]; then
  ok "hermes-remind installed"
  REM_PENDING="$(as_agent 'hermes-remind list 2>/dev/null | grep -c "\[pending"' 2>/dev/null || true)"
  case "$REM_PENDING" in ''|*[!0-9]*) REM_PENDING=0 ;; esac
  ok "$REM_PENDING pending reminder(s)"
  as_agent 'test -f ~/.hermes/skills/productivity/reminders/SKILL.md' 2>/dev/null \
    && ok "reminders skill installed" || warn "reminders skill missing (scripts/install-reminders.sh)"
  REM_UNSCHED="$(as_agent 'hermes-remind list --all 2>/dev/null | grep -c "\[unscheduled"' 2>/dev/null || true)"
  case "$REM_UNSCHED" in ''|*[!0-9]*) REM_UNSCHED=0 ;; esac
  [ "$REM_UNSCHED" -eq 0 ] && ok "no unscheduled reminders" \
    || bad "$REM_UNSCHED reminder(s) without a cron job (run: hermes-remind reconcile)"
  # "pending" only says what the database believes: check the clock and the cron jobs too.
  # Counts only, never texts: these lines end up in the weekly Telegram digest.
  REM_COUNTS="$(as_agent 'python3 -I -' 2>/dev/null <<'PY'
import datetime, json, pathlib, sqlite3

home = pathlib.Path.home() / ".hermes"
try:
    data = json.loads((home / "cron/jobs.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    data = []  # no readable jobs: every pending reminder is without one
jobs = data.get("jobs", []) if isinstance(data, dict) else data
names = {job.get("name") for job in jobs if isinstance(job, dict)}
limit = datetime.datetime.now().astimezone() - datetime.timedelta(minutes=15)
late = orphan = 0
if (home / "reminders.db").exists():
    con = sqlite3.connect((home / "reminders.db").as_uri() + "?mode=ro", uri=True)
    for rid, at in con.execute("SELECT id, at FROM reminders WHERE status = 'pending'"):
        late += datetime.datetime.fromisoformat(at).astimezone() < limit
        orphan += f"remind:{rid}" not in names
print(late, orphan)
PY
)"
  case "$REM_COUNTS" in
    [0-9]*' '[0-9]*)
      [ "${REM_COUNTS% *}" -eq 0 ] && ok "no overdue reminders" \
        || bad "${REM_COUNTS% *} pending reminder(s) overdue by more than 15 minutes (check: hermes cron doctor)"
      [ "${REM_COUNTS#* }" -eq 0 ] && ok "every pending reminder has a cron job" \
        || bad "${REM_COUNTS#* } pending reminder(s) without a cron job (run: hermes-remind reconcile)" ;;
    *) bad "cannot read the reminders database" ;;
  esac
else
  warn "hermes-remind not installed (run scripts/install-reminders.sh)"
fi

head_ "Backups"
TIMERS="$(systemctl list-timers --all 2>/dev/null || true)"
case "$TIMERS" in *hermes-backup.timer*)  # with .timer: hermes-backup-check is another job
  ok "hermes-backup.timer installed"
  systemctl is-enabled hermes-backup.timer >/dev/null 2>&1 && ok "timer enabled" || warn "timer not enabled"
  [ -f /etc/hermes-backup.env ] && [ "$(stat -c '%a' /etc/hermes-backup.env)" = 600 ] \
    && ok "/etc/hermes-backup.env 600" || warn "/etc/hermes-backup.env missing or not 600"
  grep -q '^HEARTBEAT_URL=.' /etc/hermes-backup.env 2>/dev/null \
    && ok "external heartbeat configured" \
    || warn "no HEARTBEAT_URL (a dead VPS cannot alert you — see SETUP.md 8)"
  last_run hermes-backup
  # A timer can be healthy while every upload fails: require a recent, readable snapshot.
  if [ -f /etc/hermes-backup.env ] && command -v restic >/dev/null 2>&1; then
    AGE_H="$(
      set -a; . /etc/hermes-backup.env; set +a
      HOME=/root restic snapshots --no-lock --latest 1 --json 2>/dev/null | python3 -c '
import sys, json, datetime
try:
    snaps = json.load(sys.stdin)
except Exception:
    raise SystemExit(0)
if not snaps:
    raise SystemExit(0)
t = datetime.datetime.fromisoformat(snaps[-1]["time"].replace("Z", "+00:00"))
print(int((datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() // 3600))
' 2>/dev/null
    )"
    case "$AGE_H" in
      ''|*[!0-9]*) bad "cannot read snapshots from the repository (credentials? network?)" ;;
      *) if [ "$AGE_H" -le 36 ]; then ok "latest snapshot ${AGE_H}h old"
         else bad "latest snapshot ${AGE_H}h old (expected under 36h)"; fi ;;
    esac
  fi
  job hermes-backup-check install-ops.sh
  if ! DAYS="$(days_since /var/lib/hermes-backup-check/last-good 1)"; then
    warn "whole repository never verified (run: systemctl start hermes-backup-check.service)"
  elif [ "$DAYS" -ge 35 ]; then warn "whole repository last verified $DAYS day(s) ago (expected every month)"
  else ok "whole repository verified $DAYS day(s) ago"; fi
  job hermes-drill install-ops.sh
;;
  *) warn "no backup timer (run scripts/setup-backup.sh)" ;;
esac

printf '\n'
[ "$FAIL" -eq 0 ] && echo "All clear ($FAIL failures)." || echo "$FAIL check(s) FAILED."
exit $(( FAIL > 0 ))
