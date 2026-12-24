# shellcheck shell=bash
# Sourced by the installers that write below the agent's home; not a script to run.
#
# The agent controls every path there. With ~/.hermes/scripts replaced by a link to /etc/cron.d,
# root's chown, chmod and writes would land in the system. So root only opens our own files, and
# the agent's user creates, replaces and reads everything below its home: the kernel sets the
# limit, whatever changes in the meantime. no_links only adds a clear message.
#
# Uses HERE, AGENT_USER, AGENT_HOME and DESTDIR.
SKILLS=".hermes/skills/productivity"

# A render does write as root, so nobody else may reach into its tree.
if [ -n "${DESTDIR:=}" ]; then
  [ -d "$DESTDIR" ] || { mkdir -p "$DESTDIR"; chmod 700 "$DESTDIR"; }
  case "$(stat -c %a "$DESTDIR")" in
    *00) [ -O "$DESTDIR" ] && private=1 || private=0 ;;
    *) private=0 ;;
  esac
  [ "$private" = 1 ] || { echo "DESTDIR must be yours and private (chmod 700): $DESTDIR" >&2; exit 2; }
fi

as_agent() { sudo -u "$AGENT_USER" env HOME="$AGENT_HOME" "$@"; }

no_links() { # path below the agent's home: stop if it, or a directory above it, is a link
  local path="$DESTDIR$AGENT_HOME" part parts
  IFS=/ read -ra parts <<<"$1"
  for part in "${parts[@]}"; do
    path="$path/$part"
    [ -L "$path" ] || continue
    echo "stopped: $path is a link, and the files would land where it points." >&2
    echo "Look at it, then put a real directory in its place and run this again." >&2
    exit 1
  done
}

agent_dir() { # mode, directories below the agent's home
  local mode="$1" dir; shift
  for dir in "$@"; do
    no_links "$dir"
    if [ -n "$DESTDIR" ]; then
      install -d -o "$AGENT_USER" -g "$AGENT_USER" -m "$mode" "$DESTDIR$AGENT_HOME/$dir"
    else
      as_agent install -d -m "$mode" "$AGENT_HOME/$dir"
    fi
  done
}

agent_file() { # mode, our file, destination below the agent's home
  local dst="$DESTDIR$AGENT_HOME/$3"
  no_links "${3%/*}"
  if [ -n "$DESTDIR" ]; then
    mkdir -p "${dst%/*}"
    install -T -o "$AGENT_USER" -g "$AGENT_USER" -m "$1" "$2" "$dst"
    return
  fi
  # cat reads the stdin it inherits. /dev/stdin would be opened again, as the agent, and refused
  # for a file only root can read. mv -T replaces a link at the destination, whatever it points to.
  # shellcheck disable=SC2016
  as_agent sh -c '
    set -eu
    mkdir -p "${2%/*}"
    new="$(mktemp "$2.XXXXXX")"
    trap "rm -f \"\$new\"" EXIT
    cat > "$new"
    chmod "$1" "$new"
    mv -fT "$new" "$2"
  ' sh "$1" "$dst" < "$2"
}

agent_cat() { # installed file; </dev/null keeps it off the stdin of the calling loop
  if [ -n "$DESTDIR" ]; then cat -- "$1"; else as_agent cat -- "$1"; fi </dev/null
}

# Any git failure (no metadata, no trust in the clone's owner) counts as "not committed".
committed() { # path below skills/, installed file
  local blob versions
  blob="$(agent_cat "$2" | git -C "$HERE" hash-object --stdin 2>/dev/null)" || return 1
  # Captured, not piped: grep -q closing the pipe early would make git fail under pipefail.
  versions="$(git -C "$HERE" log --full-history -m --raw --no-abbrev --format= \
    -- "skills/$1" 2>/dev/null)" || return 1
  grep -qF " $blob " <<<"$versions"
}

# Hermes edits its own skills, so an installed file can hold work that exists nowhere else.
# Call this before the first write. It checks every file the repo has for each skill. A file may
# be replaced when its content is a version of that same file in the history of the checked-out
# branch, so an ordinary update goes through. FORCE=1 overwrites anyway.
guard_skills() { # skill...
  local skill files file src dst edited=0
  for skill in "$@"; do
    # Captured, so that a skill missing from the repo stops here instead of passing unchecked.
    files="$(find "$HERE/skills/$skill" -type f -not -path '*/__pycache__/*' -printf '%P\n')"
    while IFS= read -r file; do
      src="$HERE/skills/$skill/$file"; dst="$DESTDIR$AGENT_HOME/$SKILLS/$skill/$file"
      no_links "$(dirname "$SKILLS/$skill/$file")"
      [ -e "$dst" ] || [ -L "$dst" ] || continue
      # A link, a pipe or a device is no version of ours: do not even open it.
      if [ -f "$dst" ] && [ ! -L "$dst" ]; then
        agent_cat "$dst" | cmp -s "$src" - && continue
        committed "$skill/$file" "$dst" && continue
      fi
      edited=1
      echo "edited on the box: $dst" >&2
      echo "  see how: sudo -u $AGENT_USER cat $dst | diff -u $src -" >&2
    done <<<"$files"
  done
  [ "$edited" -eq 1 ] || return 0

  if [ "${FORCE:-}" = 1 ]; then
    echo "FORCE=1: overwriting" >&2
    return 0
  fi
  git -C "$HERE" rev-parse -q --verify HEAD >/dev/null 2>&1 \
    || echo "no usable git history in $HERE: any difference counts as an edit" >&2
  echo "Nothing installed. Bring the edit into the repo, or discard it: sudo env FORCE=1 <installer>" >&2
  exit 1
}
