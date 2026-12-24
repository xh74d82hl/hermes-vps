#!/usr/bin/env bash
# Voice output for Hermes: ffmpeg (mp3 -> ogg/opus for Telegram voice bubbles) + edge-tts
# installed into the interpreter THE GATEWAY actually runs.
#
# Run as root:  sudo ./scripts/install-voice.sh
# Speech input (Groq / local whisper) needs no system package: see SETUP.md §6.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
. "$HERE/vars.env"
AGENT_USER="${AGENT_USER:?}"
AGENT_HOME="/home/$AGENT_USER"
DESTDIR=""   # it installs nothing of ours, so there is nothing to render
. "$HERE/scripts/install-agent-files.sh"
# Neutral cwd: uv discovers pyproject.toml / uv.toml by walking up from the current directory, and
# as the agent user it cannot read the admin's home (this cost us a "Permission denied: uv.toml").
cd /

log() { printf '\n==> %s\n' "$*"; }
# Newest executable among the paths. sort -V because as text 3.14.10 comes before 3.14.9.
newest() {
  printf '%s\n' "$@" | sort -V | while IFS= read -r p; do [ ! -x "$p" ] || echo "$p"; done | tail -n 1
}

log "ffmpeg"
if command -v ffmpeg >/dev/null 2>&1; then
  echo "already installed: $(ffmpeg -version | head -1)"
else
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y --no-install-recommends ffmpeg
  ffmpeg -version | head -1
fi

log "Locating the gateway interpreter"
PY="$(newest "$AGENT_HOME"/.hermes/tools/python-*/bin/python3)"
if [ -z "$PY" ]; then
  echo "no gateway interpreter found under $AGENT_HOME/.hermes/tools/python-*/bin/python3" >&2
  echo "install Hermes first (scripts/install-hermes.sh)" >&2
  exit 1
fi
echo "using: $PY"
# As the agent: these binaries are its own, so root must never run them.
as_agent "$PY" --version

log "Installing edge-tts into that interpreter"
UV="$(newest "$AGENT_HOME"/.hermes/tools/uv-*/uv)"
if [ -n "$UV" ]; then
  as_agent "$UV" pip install --python "$PY" edge-tts
else
  as_agent "$PY" -m pip install --user edge-tts
fi

log "Verify"
as_agent "$PY" -c "import edge_tts; print('edge_tts OK', edge_tts.__file__)"

log "Smoke test (Italian, no network model needed)"
# The agent's own temp dir: root neither creates, writes nor deletes anything in it.
TMP="$(as_agent mktemp -d)"
trap 'as_agent rm -rf "$TMP"' EXIT
as_agent "$PY" -m edge_tts --voice it-IT-ElsaNeural \
  --text "Ciao, il test vocale funziona." --write-media "$TMP/a.mp3" >/dev/null
as_agent ffmpeg -y -loglevel error -i "$TMP/a.mp3" -c:a libopus -b:a 48k "$TMP/a.ogg"
echo "OK: $(as_agent stat -c %s "$TMP/a.ogg") bytes of Ogg/Opus"

cat <<EOF

Next:
 1. Add the stt / tts / voice blocks to ~$AGENT_USER/.hermes/config.yaml
    (see examples/config.snippets.yaml), then: hermes config check
 2. hermes tools enable stt tts --platform telegram
 3. hermes gateway restart
 4. Send the bot a voice note. Default behaviour: transcribed, answered in text.
 5. Voice on demand / for scheduled jobs:
      $PY -m edge_tts --voice it-IT-ElsaNeural --text "..." --write-media /tmp/a.mp3
      ffmpeg -y -loglevel error -i /tmp/a.mp3 -c:a libopus -b:a 48k /tmp/a.ogg
      hermes send -t telegram:<CHAT_ID> "MEDIA:/tmp/a.ogg"
EOF
