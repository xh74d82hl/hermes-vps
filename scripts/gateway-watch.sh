#!/usr/bin/env bash
# Every five minutes: is the gateway running, alive and connected to Telegram? One message when it has
# been out for two checks in a row, one when it is back, nothing in between. It only looks:
# systemd restarts the gateway, not this.
set -uo pipefail

AGENT_USER="hermes"
AGENT_HOME="/home/$AGENT_USER"
STATE="${STATE_DIRECTORY:-/var/lib/hermes-gateway-watch}/outage"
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

# One line per outage: bad checks so far, time of the first, was the owner told, time of the
# first good check while its message is still to be sent, last cause seen. No outage, no file.
checks=0 since=0 told=0 end=0 cause=stopped
if [ -e "$STATE" ]; then
  LINE="$(cat "$STATE")"
  if [[ "$LINE" =~ ^[0-9]+\ [0-9]+\ [01]\ [0-9]+\ (stopped|cut-off|frozen)$ ]]; then
    read -r checks since told end cause <<< "$LINE"
  else
    echo "$STATE is damaged: starting over" >&2
  fi
fi

# Also run before every message: what cannot be recorded would be sent again at every check.
save() {
  { echo "$checks $since $told $end $cause" > "$STATE.new"; } 2>/dev/null && mv -f "$STATE.new" "$STATE" && return
  echo "cannot write $STATE (gateway: $seen)" >&2
  exit 1
}

# The message goes to the journal too when it is not delivered: the failure alert quotes it.
tell() {
  printf '%s\n' "$1" | /usr/local/sbin/hermes-notify && return
  echo "not delivered: $1" >&2
  exit 1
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
  checks=$((checks + 1)) end=0 cause="$seen"
  save
  [ "$checks" -ge 2 ] && [ "$told" -eq 0 ] || exit 0
  case "$seen" in
    stopped) tell "Gateway fermo dalle $(at "$since") circa: il servizio non è attivo. Ti avviso quando riparte." ;;
    cut-off) tell "Gateway scollegato da Telegram dalle $(at "$since") circa: il servizio è attivo ma non riceve messaggi. Ti avviso quando si ricollega." ;;
    frozen) tell "Gateway bloccato almeno dalle $(at "$since"): il servizio è attivo ma non dà segni di vita. Ti avviso quando riparte." ;;
  esac
  told=1
  save
  exit 0
esac

connected="attivo e collegato a Telegram"
if [ "$seen" = unknown ]; then
  echo "gateway active, but gateway_state.json does not say whether Telegram is connected" >&2
  # Not proof that Telegram is back. After a stop the running unit is proof enough: waiting for a
  # file that may have changed shape would keep the outage open and the next one silent.
  if [ "$checks" -ge 2 ] && [ "$cause" != stopped ]; then exit 0; fi
  connected="attivo, ma non riesco a leggere se è collegato a Telegram"
fi
[ "$checks" -gt 0 ] || [ -e "$STATE" ] || exit 0
if [ "$checks" -ge 2 ]; then
  # Told or not: with the network down the first message could not leave, and this one says it all.
  [ "$end" -gt 0 ] || end="$NOW"
  save
  tell "Gateway di nuovo $connected: è rimasto fuori circa $(lasted $((end - since))), dalle $(at "$since") alle $(at "$end")."
fi
rm -f "$STATE"
