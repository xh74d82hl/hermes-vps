#!/usr/bin/env bash
# Every five minutes: is the gateway running, alive and connected to Telegram? One message when it has
# been out for two checks in a row, one when it has been back for two. In between, one more only if a
# gateway that was cut off or frozen also stops. It only looks: systemd restarts the gateway, not this.
set -uo pipefail
# Each fault of its own has its exit status, which alert-telegram.sh tells apart: 1 the agent cannot
# be asked, 3 the state cannot be written, 4 bad news not delivered, 5 all-clear not delivered.

AGENT_USER="hermes"
AGENT_HOME="/home/$AGENT_USER"
STATE="${STATE_DIRECTORY:-/var/lib/hermes-gateway-watch}"
NOW="$(date +%s)"

as_agent() { sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" XDG_RUNTIME_DIR="/run/user/$(id -u "$AGENT_USER")" \
             DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u "$AGENT_USER")/bus" bash -lc "$1"; }

# The agent owns the session and the file, so both are read as the agent, and root accepts
# nothing but the words below: a few kilobytes at most, and no stderr, which would end up in
# root's journal and in the alerts that quote it.
ANSWER="$(as_agent 'echo "unit=$(systemctl --user is-active hermes-gateway </dev/null)"; python3 -I - '"$NOW" 2>/dev/null <<'PY' | head -c 4096
import datetime, json, pathlib, sys
try:
    data = json.loads((pathlib.Path.home() / ".hermes/gateway_state.json").read_bytes())
    telegram = data["platforms"]["telegram"]
    now = datetime.datetime.fromtimestamp(int(sys.argv[1]), datetime.timezone.utc)
    age = now - datetime.datetime.fromisoformat(data["updated_at"])
    pids = {data.get("pid"), telegram.get("writer_pid")} - {None}
    if not telegram["state"] or not isinstance(telegram["state"], str):
        raise ValueError
    if age > datetime.timedelta(minutes=10):  # the living gateway stamps the file every minute
        seen = "frozen"
    elif telegram["state"] == "connected" and len(pids) < 2:
        seen = "connected"
    else:  # also "connected" left by an earlier process: the living one has not connected yet
        seen = "cut-off"
except Exception:  # missing, cut short, another shape
    seen = "unknown"
print("telegram=" + seen)
PY
)"
case $'\n'"$ANSWER"$'\n' in
  *$'\nunit=active\ntelegram=connected\n'*) seen=up ;;
  *$'\nunit=active\ntelegram=cut-off\n'*) seen=cut-off ;;
  *$'\nunit=active\ntelegram=frozen\n'*) seen=frozen ;;
  *$'\nunit=active\n'*) seen=unknown ;;
  *$'\nunit='*) seen=stopped ;;
  *) echo "cannot run commands as $AGENT_USER: the gateway was not checked" >&2; exit 1 ;;
esac
case "$seen" in up|cut-off|frozen) rm -f "$STATE/unreadable" ;; esac

# One line per outage: bad checks so far, time of the first, what the owner was told (0 nothing,
# 1 an outage, 2 that the service is stopped), time of the first good check, checks in a row that
# found the service stopped. No outage, no file. A line of any other shape starts over.
checks=0 since=0 told=0 end=0 stops=0
LINE="$(cat "$STATE/outage" 2>/dev/null)"
[[ ! "$LINE" =~ ^[0-9]+\ [0-9]+\ [012]\ [0-9]+\ [0-9]+$ ]] || read -r checks since told end stops <<< "$LINE"
# The clock was set back since then: no time in the future, no negative duration.
[ "$since" -le "$NOW" ] || since="$NOW"
[ "$end" -le "$NOW" ] || end="$NOW"

record() { # file, line
  { echo "$2" > "$STATE/$1.new"; } 2>/dev/null && mv -f "$STATE/$1.new" "$STATE/$1" && return
  echo "cannot write $STATE/$1 (gateway: $seen)" >&2
  exit 3
}
# Also run before every message: what cannot be recorded would be sent again at every check.
save() { record outage "$checks $since $told $end $stops"; }

# The message goes to the journal too when it is not delivered: the failure alert quotes it.
tell() {
  printf '%s\n' "$1" | /usr/local/sbin/hermes-notify && return
  echo "not delivered: $1" >&2
  [ "$end" -eq 0 ] && exit 4 || exit 5
}

at() {
  if [ "$(date -d "@$1" +%F)" = "$(date +%F)" ]; then date -d "@$1" +%H:%M; else date -d "@$1" '+%H:%M del %d/%m'; fi
}

lasted() {
  local min=$(($1 / 60))
  if [ "$min" -lt 60 ]; then echo "$min min"
  elif [ "$min" -lt 1440 ]; then echo "$((min / 60)) h $((min % 60)) min"
  else echo "$((min / 1440)) g $((min % 1440 / 60)) h"; fi
}

case "$seen" in stopped|cut-off|frozen)
  # Two in a row, not two in a week: the box may have been off since the first one.
  [ "$checks" -ne 1 ] || [ $((NOW - since)) -le 900 ] || checks=0
  [ "$checks" -gt 0 ] || since="$NOW"
  [ "$seen" = stopped ] && [ "$end" -eq 0 ] || stops=0
  [ "$seen" != stopped ] || stops=$((stops + 1))
  checks=$((checks + 1)) end=0
  save
  [ "$checks" -ge 2 ] || exit 0
  case "$told:$seen" in
    0:stopped) told=2
      tell "Gateway fermo dalle $(at "$since") circa: il servizio non è attivo. Ti avviso quando riparte." ;;
    0:cut-off) told=1
      tell "Gateway scollegato da Telegram dalle $(at "$since") circa: il servizio è attivo ma non riceve messaggi. Ti avviso quando si ricollega." ;;
    0:frozen) told=1
      tell "Gateway bloccato almeno dalle $(at "$since"): il servizio è attivo ma non dà segni di vita. Ti avviso quando riparte." ;;
    1:stopped)
      [ "$stops" -ge 2 ] || exit 0   # perhaps only a restart
      told=2
      tell "Gateway ora anche fermo: il servizio non è più attivo. Ti avviso quando riparte." ;;
    *) exit 0 ;;
  esac
  save
  exit 0
esac

connected="attivo e collegato a Telegram"
if [ "$seen" = unknown ]; then
  echo "gateway active, but gateway_state.json does not say whether Telegram is connected" >&2
  # Since when, for doctor.sh: this never becomes a message.
  [ -e "$STATE/unreadable" ] || record unreadable "$NOW"
  # Not proof that Telegram is back. After a stop the running unit is proof enough: waiting for a
  # file that may have changed shape would keep the outage open and the next one silent.
  if [ "$checks" -ge 2 ] && [ "$stops" -eq 0 ]; then exit 0; fi
  connected="attivo, ma non riesco a leggere se è collegato a Telegram"
fi
if [ "$checks" -ge 2 ]; then
  # Two good checks in a row, or an unstable link would send a pair of messages at every turn.
  if [ "$end" -eq 0 ]; then end="$NOW"; save; exit 0; fi
  save
  # Told or not: with the network down the first message could not leave, and this one says it all.
  tell "Gateway di nuovo $connected: è rimasto fuori circa $(lasted $((end - since))), dalle $(at "$since") alle $(at "$end")."
fi
rm -f "$STATE/outage"
