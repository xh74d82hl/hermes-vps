#!/usr/bin/env bash
# Refuse to erase a skill edited on the box: Hermes edits its own skills, so an installed
# SKILL.md can hold work that exists nowhere else.
#
#   install-skill-guard.sh <installed skills dir> <skill>...   exit 1 if one holds a local edit
#
# install-finance.sh and install-reminders.sh call it before their first write. A file may be
# replaced when its content is a version of that same skill in the history of the checked-out
# branch, so an ordinary update goes through.
# FORCE=1 overwrites anyway.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="$1"; shift

# Any git failure (no metadata, no trust in the clone's owner) counts as "not committed".
committed() { # skill, installed file
  local blob versions
  blob="$(git -C "$HERE" hash-object --no-filters -- "$2" 2>/dev/null)" || return 1
  # Captured, not piped: grep -q closing the pipe early would make git fail under pipefail.
  versions="$(git -C "$HERE" log --full-history -m --raw --no-abbrev --format= \
    -- "skills/$1/SKILL.md" 2>/dev/null)" || return 1
  grep -qF " $blob " <<<"$versions"
}

edited=0
for skill in "$@"; do
  src="$HERE/skills/$skill/SKILL.md"; dst="$DIR/$skill/SKILL.md"
  [ -e "$dst" ] || [ -L "$dst" ] || continue
  cmp -s "$src" "$dst" && continue
  committed "$skill" "$dst" && continue
  edited=1
  echo "edited on the box: $dst" >&2
  echo "  see how: sudo diff -u $src $dst" >&2
done
[ "$edited" -eq 1 ] || exit 0

if [ "${FORCE:-}" = 1 ]; then
  echo "FORCE=1: overwriting" >&2
  exit 0
fi
git -C "$HERE" rev-parse -q --verify HEAD >/dev/null 2>&1 \
  || echo "no usable git history in $HERE: any difference counts as an edit" >&2
echo "Nothing installed. Bring the edit into the repo, or discard it: sudo env FORCE=1 <installer>" >&2
exit 1
