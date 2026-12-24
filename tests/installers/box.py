"""A throwaway box for the installer tests: a copy of the repo and stubbed system commands.

PATH holds only the stubs and the harmless tools listed below, so a command nobody
thought about fails as "not found" instead of reaching the machine running the tests.
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
AGENT = "agentx"  # no such user, so a path that escapes the sandbox cannot be written
HOME = f"/home/{AGENT}"
SKILLS = f"{HOME}/.hermes/skills/productivity"
UNITS = "/etc/systemd/system"
TIMERS = [f"hermes-{t}.timer" for t in ("backup", "bank-sync", "health", "guard", "drill", "gateway-watch", "backup-check")]
ALL_INSTALLERS = ["bootstrap", "harden-ssh", "setup-backup", "install-alerts", "install-ops", "install-reminders",
                  "install-finance", "install-google"]

TOOLS = """awk basename bash cat chmod cmp cp cut date diff dirname env false find git grep head
ls mkdir mktemp mv readlink realpath rm sed sh sha256sum sort tail tee touch tr true uniq wc""".split()

LOG = 'printf "%s\\n" "${0##*/} $*" >> "$BOX/calls"\n'
SILENT = """adduser apt-get chown dpkg-reconfigure fallocate journalctl loginctl mkswap passwd
pdftotext restic sysctl timedatectl ufw usermod""".split()
STUBS = {
    "id": 'if [ "$*" = "-u" ]; then echo "${BOX_UID:-0}"; else echo 1001; fi\n',
    # An ordinary user cannot chown: note the owner, install without it.
    "install": """args=(); owner="${BOX_AS:+@AGENT@}"; owner="${owner:-root}"
while [ $# -gt 0 ]; do
  case "$1" in -o) owner="$2"; shift 2 ;; -g) shift 2 ;; *) args+=("$1"); shift ;; esac
done
for a in "${args[@]}"; do printf '%s %s\\n' "$owner" "$a" >> "$BOX/owners"; done
exec @INSTALL@ "${args[@]}"
""",
    # Answers with the owner the installers asked for: here every file belongs to whoever runs the tests.
    "stat": """path="${@: -1}"
owner="$(awk -v p="$path" 'substr($0, index($0, " ") + 1) == p { o = $1 } END { print o }' "$BOX/owners" 2>/dev/null)"
owner="${owner:-root}"; group="$owner"
[ "$path" != "${BOX_FOREIGN:-}" ] || { owner=nobody; group=nogroup; }
args=(); for a in "$@"; do a="${a//%U/$owner}"; args+=("${a//%G/$group}"); done
exec @STAT@ "${args[@]}"
""",
    "systemctl": LOG + """if [ "$1" = is-enabled ]; then
  state="$(cat "$BOX/timers/$2" 2>/dev/null || echo not-found)"
  echo "$state"; [ "$state" = enabled ]
fi
""",
    # Runs the file tools of the installers, and anything else only if asked. BOX_AS tells the
    # callee that root did not start it.
    "sudo": LOG + """pwd > "$BOX/sudo_cwd"
while :; do case "$1" in -n|-H) shift ;; -u) shift 2 ;; *) break ;; esac; done
i=0; [ "$1" != env ] || i=1
cmd=("$@"); while [[ "${cmd[i]}" == *=* ]]; do i=$((i + 1)); done
case "${cmd[i]}" in
  sh|install|cat|mktemp|rm|stat) ;;
  *) [ -z "${BOX_SUDO_FAILS:-}" ] || exit 1
     [ -n "${BOX_SUDO_EXEC:-}" ] || exit 0 ;;
esac
BOX_AS=agent exec "$@"
""",
    "curl": LOG + """while [ $# -gt 0 ]; do [ "$1" != -o ] || echo "exit 0" > "$2"; shift; done
""",
    "ffmpeg": 'printf "%s\\n" "ffmpeg as ${BOX_AS:-root}: $*" >> "$BOX/calls"\n'
              'case "${@: -1}" in *.ogg) echo ogg > "${@: -1}" ;; *) echo "ffmpeg version 0" ;; esac\n',
    "swapon": LOG + '[ "$*" != --show ] || echo "$BOX/root/swapfile"\n',
}


def real(tool):
    """The GNU tool, as on the Debian box. Ubuntu keeps it as gnu<tool>: its default `install -T` is
    another program, and refuses to replace a link to a directory."""
    return shutil.which(f"gnu{tool}") or shutil.which(tool)


class Box:
    def __init__(self, test):
        if os.geteuid() == 0:  # file permissions are the last line of the sandbox
            test.skipTest("run the installer tests as an ordinary user")
        test.addCleanup(os.umask, os.umask(0o022))  # root's on the box: the installed modes depend on it
        tmp = tempfile.TemporaryDirectory(prefix="hermes-box-")
        test.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.clone, self.root = self.dir / "clone", self.dir / "root"
        self.bin, self.tmp, self.timers = self.dir / "bin", self.dir / "tmp", self.dir / "timers"
        for d in (self.root, self.bin, self.tmp, self.timers):
            d.mkdir()
        self.root.chmod(0o700)  # it doubles as DESTDIR, which must be private
        shutil.copytree(REPO, self.clone, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests"))
        (self.clone / "vars.env").write_text(
            f'ADMIN_USER=adminx\nADMIN_SSH_PUBKEY="ssh-ed25519 AAAAnew adminx"\nAGENT_USER={AGENT}\n')
        # setup-backup.sh insists on its credentials file: give it one inside the box.
        (self.dir / "backup-credentials").touch()
        self.rewrite("scripts/setup-backup.sh", {"/etc/hermes-backup.env": f"{self.dir}/backup-credentials"})
        for tool in TOOLS:
            (self.bin / tool).symlink_to(real(tool))
        for name, body in {**{s: LOG for s in SILENT}, **STUBS}.items():
            for tool in ("install", "stat"):
                body = body.replace(f"@{tool.upper()}@", real(tool))
            self.script(self.bin / name, body.replace("@AGENT@", AGENT))

    @staticmethod
    def script(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!{shutil.which('bash')}\n{body}")
        path.chmod(0o755)

    def rewrite(self, rel, pairs):
        path = self.clone / rel
        text = path.read_text()
        for old, new in pairs.items():
            text = text.replace(old, new)
        path.write_text(text)

    def jail(self, rel):
        """Point a script's absolute paths at the fake root, to exercise it without DESTDIR."""
        self.rewrite(rel, {p: f"{self.root}{p}" for p in ("/etc/", "/home/", "/usr/local/", "/swapfile")})

    def env(self, **extra):
        return {"PATH": str(self.bin), "HOME": str(self.dir), "TMPDIR": str(self.tmp), "LC_ALL": "C",
                "BOX": str(self.dir), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
                **extra}

    def run(self, rel, *args, cwd=None, stdin=subprocess.DEVNULL, **env):
        return subprocess.run(["bash", str(self.clone / rel), *args], env=self.env(**env), text=True,
                              cwd=cwd or self.dir, stdin=stdin, capture_output=True, timeout=60)

    def render(self, installer, **env):
        script = "bootstrap.sh" if installer == "bootstrap" else f"scripts/{installer}.sh"
        return self.run(script, **{"DESTDIR": str(self.root), **env})

    def install_all(self):
        """The fake root as a freshly installed box: every file in place, every timer enabled."""
        for installer in ALL_INSTALLERS:
            done = self.render(installer)
            assert done.returncode == 0, f"{installer}: {done.stderr}"
        for timer in TIMERS:
            (self.timers / timer).write_text("enabled\n")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       cwd=self.clone, env=self.env(), check=True, capture_output=True)

    def commit(self, message="snapshot"):
        if not (self.clone / ".git").exists():
            self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def at(self, path):
        return self.root / path.lstrip("/")

    def calls(self, *prefixes):
        log = self.dir / "calls"
        lines = log.read_text().splitlines() if log.exists() else []
        return [l for l in lines if not prefixes or l.startswith(prefixes)]

    def owners(self):
        lines = (self.dir / "owners").read_text().splitlines()
        return {path: owner for owner, path in (l.split(" ", 1) for l in lines)}

    def files(self, tree=None):
        """{path: (mode, digest or link target)} for every file below the tree."""
        tree = tree or self.root
        found = {}
        for base, _, names in os.walk(tree):
            for path in (Path(base) / n for n in names):
                body = os.readlink(path) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest()
                found["/" + str(path.relative_to(tree))] = (path.lstat().st_mode & 0o7777, body)
        return found
