"""A throwaway root for the ops scripts: the real script text, fake paths, stub commands.

The scripts use absolute paths on purpose (they run as root on one box), so the tests
rewrite those paths into a temp dir instead of adding test-only knobs to production code.
"""

from __future__ import annotations

import datetime
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Not preceded by a word character: "$DESTDIR/etc" is already somewhere else.
ABSOLUTE = re.compile(r'(?<![\w.}])/(etc|run|home|var|opt|tmp|proc|usr/local/s?bin)(?=[/"])')

# Runs the command as the current user. No login shell: the profile would reset PATH.
SUDO = """#!/bin/bash
while [ "${1#-}" != "$1" ]; do case "$1" in -iu|-u) shift 2 ;; *) shift ;; esac; done
args=(); for a in "$@"; do [ "$a" = -lc ] && a=-c; args+=("$a"); done
exec "${args[@]}"
"""

# Stand-in for the sqlite3 CLI, used only where the real one is not installed.
SQLITE3 = """#!/usr/bin/env python3
import sqlite3, sys
path, *commands = sys.argv[1:]
try:
    con = sqlite3.connect(path, timeout=0)
    for command in commands:
        if command.startswith(".timeout "):
            con.execute("PRAGMA busy_timeout=%d" % int(command.split()[1]))
        elif command.startswith(".backup "):
            with sqlite3.connect(command.split(None, 1)[1].strip("'")) as copy:
                con.backup(copy)
        else:
            for row in con.execute(command):
                print("|".join(map(str, row)))
except sqlite3.Error as exc:
    print("Error: %s" % exc, file=sys.stderr)
    raise SystemExit(1)
"""

# The start of every restic stub. It notes the call, refuses what no script may ask for, and is
# locked while the file dead-lock exists, as the real one after a `restic check` that was killed.
RESTIC = r"""#!/bin/bash
printf '%s\n' "$*" >> "$LOG/restic"
case "$* " in *"--remove-all "*|"forget "*|"prune "*|"backup "*"--no-lock "*|"check "*"--no-lock "*)
  echo "refused by the stub: $*" >&2; exit 99 ;;
esac
if [ "$1" = version ]; then echo "restic ${RESTIC_VERSION:-0.18.0} compiled with go1.24.4 on linux/arm64"; exit; fi
if [ "$1" = unlock ]; then
  [ "${UNLOCK_RC:-0}" != 0 ] || rm -f "$ROOT/dead-lock"
  exit "${UNLOCK_RC:-0}"
fi
case "$* " in *"--no-lock "*) ;; *)
  [ ! -e "$ROOT/dead-lock" ] || { echo "Fatal: repository is already locked" >&2; exit 11; } ;;
esac
"""

# Host figures. A test moves one of them through the environment; the other columns hold
# different values, so a script that reads the wrong one is noticed.
HOST = {
    "df": r"""#!/bin/bash
echo "Filesystem 1024-blocks Used Available Capacity Mounted"
echo "/dev/x 99 99 9G ${T_DISK:-10}% /"
""",
    "free": r"""#!/bin/bash
echo "Mem: 8000 7900 100 90 80 ${T_MEM:-4000}"
""",
    "restic": RESTIC + r"""echo "[{\"time\": \"${T_SNAPSHOT:-$(date -Is)}\"}]"
""",
}


def snapshot_aged(hours: int) -> dict[str, str]:
    """Environment for a newest snapshot taken this many whole hours ago."""
    age = datetime.timedelta(hours=hours, minutes=30)
    return {"T_SNAPSHOT": (datetime.datetime.now(datetime.timezone.utc) - age).isoformat()}


class Sandbox:
    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="hermes-test-"))
        for d in ("bin", "etc", "run", "tmp", "root", "log", "home/hermes/.hermes",
                  "home/hermes/.local/bin", "usr/local/bin", "usr/local/sbin",
                  "opt/hermes-vps/scripts", "var/log"):
            (self.root / d).mkdir(parents=True)
        self.hermes = self.root / "home/hermes/.hermes"
        self.env = {
            "PATH": f"{self.root}/bin:/usr/sbin:/usr/bin:/bin",
            "HOME": str(self.root / "root"),
            "LC_ALL": "C.UTF-8",
            "LOG": str(self.root / "log"),
            "ROOT": str(self.root),
        }
        self.write("proc/loadavg", "0.10 0.10 0.10 1/1 1\n")
        self.stub("sudo", SUDO)
        if not shutil.which("sqlite3"):
            self.stub("sqlite3", SQLITE3)
        # Every command that could leave the machine is a stub, whatever the test does.
        self.stub("curl", '#!/bin/bash\nprintf "%s\\n" "$*" >> "$LOG/curl"\nexit "${CURL_RC:-0}"\n')
        self.stub("hermes-notify", '#!/bin/bash\ncat >> "$LOG/notify"\n', "usr/local/sbin")

    def close(self) -> None:
        for parent, dirs, _ in os.walk(self.root):
            for d in dirs:  # a test may have locked one
                os.chmod(os.path.join(parent, d), 0o700)
        shutil.rmtree(self.root)

    def rewrite(self, text: str) -> str:
        return ABSOLUTE.sub(lambda m: f"{self.root}/{m.group(1)}", text)

    def write(self, rel: str, text: str, mode: int = 0o600) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return path

    def stub(self, name: str, text: str, where: str = "bin") -> Path:
        return self.write(f"{where}/{name}", text, 0o755)

    def host(self) -> None:
        for name, text in HOST.items():
            self.stub(name, text)

    def process(self, pid: int, anon_mb: int) -> None:
        """/proc/<pid>/status where every figure but RssAnon is far above any threshold."""
        rows = {"VmPeak": 9000, "VmSize": 9000, "VmHWM": 5000, "VmRSS": 5000,
                "RssAnon": anon_mb, "RssFile": 5000, "RssShmem": 5000}
        self.write(f"proc/{pid}/status", "Name:\tpython\n" + "".join(
            f"{key}:\t{mb * 1024} kB\n" for key, mb in rows.items()))

    def script(self, name: str) -> Path:
        """Copy scripts/<name> into the sandbox with its absolute paths rewritten."""
        text = (REPO / "scripts" / name).read_text(encoding="utf-8")
        return self.write(f"opt/hermes-vps/scripts/{name}", self.rewrite(text), 0o755)

    def run(self, *cmd, **env) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", *map(str, cmd)], env={**self.env, **env}, cwd=self.root,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def log(self, name: str) -> str:
        path = self.root / "log" / name
        return path.read_text(encoding="utf-8") if path.exists() else ""
