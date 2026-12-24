#!/usr/bin/env bash
# Speak a text file and print MEDIA:<path> for the cron delivery.
#
# The caller (voice-brief job) hands over a text that was already rewritten for
# listening. This script is the second safety net: it strips what never works spoken
# (URLs, markdown, bullets, emoji), turns amounts and times into words, and truncates
# at a sentence boundary so a bad day cannot produce a four-minute monologue.
set -uo pipefail
umask 077   # the audio speaks mail and calendar: nobody else on the box may read it

IN="${1:-}"
[ -f "$IN" ] || { echo "brief-speak: no text file at '$IN'" >&2; exit 1; }
[ -s "$IN" ] || exit 0

# A stale text file is the one failure that sounds like success: the audio is fresh,
# the words are weeks old. Refuse it loudly so the job fails instead of lying.
TODAY="$(TZ=Europe/Rome date +%F)"
SRC_DAY="$(TZ=Europe/Rome date -r "$IN" +%F 2>/dev/null || echo missing)"
if [ "$SRC_DAY" != "$TODAY" ]; then
  echo "brief-speak: $IN is dated $SRC_DAY, not today ($TODAY) — refusing a stale brief" >&2
  exit 1
fi

HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
VOICE="${BRIEF_VOICE:-it-IT-ElsaNeural}"
MAX_CHARS="${BRIEF_MAX_CHARS:-1600}"
STAMP="$(date +%F-%H%M)"
OUT="/tmp/hermes-brief-$STAMP-$$.ogg"   # two runs in one minute must not share the audio
WORK="$(mktemp -d)" || exit 1
trap 'rm -rf "$WORK"' EXIT
MP3="$WORK/brief.mp3"

TEXT="$(python3 - "$IN" "$MAX_CHARS" <<'PY'
import re, sys

raw = open(sys.argv[1], encoding="utf-8", errors="replace").read()
limit = int(sys.argv[2])

t = raw
t = re.sub(r"https?://\S+|www\.\S+", " ", t)          # links are useless out loud
t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)        # markdown links -> label
t = re.sub(r"^[#>\-\*\u2022]+\s*", "", t, flags=re.M)  # headings and bullets
t = re.sub(r"[*_`~]+", "", t)
t = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", t)  # emoji
t = re.sub(r"MEDIA:\S+", " ", t)
t = re.sub(r"\s*\n\s*", ". ", t)                      # newlines become pauses
t = re.sub(r"\.(\s*\.)+", ".", t)
t = re.sub(r"\s{2,}", " ", t).strip()

# amounts and clock times read badly as symbols
NUM = r"(\d{1,3}(?:\.\d{3})+|\d+)(?:[.,](\d{2}))?"

def euro(m):
    whole, cents = m.group(1) or m.group(3), m.group(2) or m.group(4)
    said = whole.replace(".", "") + " euro"
    return said + (f" e {int(cents)} centesimi" if int(cents or 0) else "")

# Italian style, sign on either side; a number in any other shape is left as written.
t = re.sub(rf"€\s*{NUM}(?![.,]?\d)|(?<![\d.,:]){NUM}\s*€", euro, t)
t = re.sub(r"\b(\d{2}):(\d{2})\b", lambda m: f"{int(m.group(1))} e {m.group(2)}", t)

if len(t) > limit:
    cut = t.rfind(".", 0, limit)
    t = t[: cut + 1] if cut > limit // 2 else t[:limit].rsplit(" ", 1)[0] + "."
    t += " Il resto nella versione scritta."

print(t)
PY
)"

[ -n "${TEXT//[[:space:]]/}" ] || exit 0

# Newest first, and only one that has the package: an update can leave it behind.
PY_BIN=""
while IFS= read -r candidate; do
  timeout -k 5 20 "$candidate" -c 'import edge_tts' </dev/null >/dev/null 2>&1 || continue
  PY_BIN="$candidate"
  break
done < <(printf '%s\n' "$HERMES_HOME"/tools/python-*/bin/python3 | sort -rV)
if [ -z "$PY_BIN" ]; then
  echo "brief-speak: no python in $HERMES_HOME/tools can import edge_tts — run scripts/install-voice.sh" >&2
  exit 1
fi

run() { # name, command...: at most a minute, or a voice service that hangs would hold the job
  local name="$1" rc; shift
  timeout -k 5 60 "$@" </dev/null >/dev/null 2>"$WORK/err"; rc=$?
  case "$rc" in
    0) return ;;
    124|137) echo "brief-speak: $name gave no answer in 60 s" >&2 ;;
    *) echo "brief-speak: $name failed: $(tail -n 1 "$WORK/err")" >&2 ;;
  esac
  exit 1
}

# --file, not --text: a process argument is visible to every user on the box.
printf '%s\n' "$TEXT" > "$WORK/text.txt"
run edge-tts "$PY_BIN" -m edge_tts --voice "$VOICE" --file "$WORK/text.txt" --write-media "$MP3"
run ffmpeg ffmpeg -y -loglevel error -i "$MP3" -c:a libopus -b:a 48k "$OUT"
[ -s "$OUT" ] || { echo "brief-speak: ffmpeg made no audio" >&2; exit 1; }
# Consume the scratch text: tomorrow's run cannot silently re-speak today's words.
case "$IN" in /tmp/brief-voice*) rm -f "$IN" ;; esac
printf 'MEDIA:%s\n' "$OUT"
