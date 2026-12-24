#!/usr/bin/env bash
# Compare what is installed on this box with what this repository would install.
#
#   sudo ./scripts/verify-deploy.sh          human-readable report, exit 1 on drift
#   sudo ./scripts/verify-deploy.sh --quiet  only the drift lines and the verdict
#
# Every installer renders its files into one throwaway DESTDIR, and each rendered file is
# compared with the installed one: content, mode, owner. A file added to an installer is
# therefore covered without touching this script. It also reports drop-ins nobody rendered
# and timers that are not enabled. It only reads the system.
#
# Why it exists: a file edited directly on the box drifts from the repo and
# nothing notices. Re-running the installer is the fix, not editing the installed copy.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
QUIET=0
for arg in "$@"; do
  case "$arg" in
    --quiet) QUIET=1 ;;
    -h|--help) sed -n '2,/^set /{/^#/s/^# \{0,1\}//p}' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
ROOT="${VERIFY_ROOT:-}"   # the tests compare against a fake root
[ -z "$ROOT" ] || echo "comparing with $ROOT, not with this system"
umask 022                 # setup-backup.sh copies units with cp, so their mode depends on it

drift=0
ok()  { [ "$QUIET" -eq 1 ] || printf '%-72s ok\n' "$1"; }
bad() { printf '%-72s DRIFT: %s\n' "$1" "$2"; drift=1; }
say() { [ "$QUIET" -eq 1 ] || printf '%s\n' "$*"; }

check() { # rendered file, installed path
  local want have why="" installed="$ROOT$2"
  if [ ! -f "$installed" ]; then
    bad "$2" missing
    return
  fi
  cmp -s "$1" "$installed" || why="content"
  want="$(stat -c '%a %U:%G' "$1")"
  have="$(stat -c '%a %U:%G' "$installed")"
  [ "$want" = "$have" ] || why="${why:+$why, }$have instead of $want"
  if [ -z "$why" ]; then
    ok "$2"
    return
  fi
  bad "$2" "$why"
  case "$why" in content*) hint "$1" "$installed" "$2" ;; esac
}

hint() { # rendered file, installed file, installed path
  [ "$QUIET" -eq 0 ] || return 0
  case "$3" in
    # Agent files can hold personal data and this report gets pasted: a count, never the text.
    /home/*) echo "    $(diff "$1" "$2" | grep -c '^[<>]') lines differ" ;;
    *) diff -u --label repo --label installed "$1" "$2" | sed -n '1,20p' | sed 's/^/    /' || true ;;
  esac
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
for installer in setup-backup install-alerts install-ops install-reminders install-finance install-google; do
  # A partial render would hide files from the comparison, so it can never end in "no drift".
  DESTDIR="$TMP" bash "$HERE/scripts/$installer.sh" >/dev/null || bad "$installer.sh" "cannot render"
done

say "== files =="
while IFS= read -r -d '' file; do
  check "$file" "${file#"$TMP"}"
done < <(find "$TMP" -type f -print0 | sort -z)

say "== drop-ins =="
for file in "$ROOT"/etc/systemd/system/hermes-*.{service,timer}.d/*.conf; do
  [ -e "$file" ] || [ -L "$file" ] || continue
  [ -f "$TMP${file#"$ROOT"}" ] || bad "${file#"$ROOT"}" "unexpected drop-in"
done

say "== timers =="
for file in "$TMP"/etc/systemd/system/*.timer; do
  timer="${file##*/}"
  state="$(systemctl is-enabled "$timer" 2>/dev/null || true)"
  if [ "$state" = enabled ]; then ok "$timer"; else bad "$timer" "${state:-unknown} instead of enabled"; fi
done

if [ "$drift" -eq 0 ]; then
  echo "no drift"
else
  echo "drift detected — re-run the matching scripts/install-*.sh (or setup-backup.sh)" >&2
fi
exit "$drift"
