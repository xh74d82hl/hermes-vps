"""hermes-remind against a temp HERMES_HOME, a fake `hermes` and a fake google_api.py."""

import importlib.util
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "hermes-remind.py"

# Flags are files in the sandbox, so a test can switch a failure on and off between calls.
FAKE_HERMES = '''#!@PY@ -B
import json, sqlite3, subprocess, sys, time, uuid
from pathlib import Path
base = Path(__file__).resolve().parents[1]
home = base / "home"
jobs_file = home / "cron" / "jobs.json"
args = sys.argv[1:]

def load():
    return json.loads(jobs_file.read_text())["jobs"]

def save(jobs):
    jobs_file.write_text(json.dumps({"jobs": jobs}))

def db_state():
    """Can another process write right now, and what do the rows say?"""
    conn = sqlite3.connect(home / "reminders.db", timeout=0)
    rows = dict(conn.execute("SELECT id, status FROM reminders").fetchall())
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.rollback()
        return False, rows
    except sqlite3.OperationalError:
        return True, rows

locked, rows = db_state()
with (base / "hermes.log").open("a") as log:
    log.write(json.dumps({"args": args, "locked": locked, "rows": rows,
                          "names": [j["name"] for j in load()]}) + "\\n")

if args[:2] == ["cron", "create"]:
    name = args[args.index("--name") + 1]
    fail = base / "FAIL_CREATE"
    if fail.exists() and fail.read_text() in ("", name):
        sys.exit("gateway: boom")
    while (base / "HANG_CREATE").exists():
        time.sleep(0.02)
    save(load() + [{"id": uuid.uuid4().hex[:8], "name": name, "next_run_at": args[2]}])
    during = base / "FIRE_DURING_CREATE"
    if during.exists():  # the clock beats us: the job rings before `cron create` returns
        rung = subprocess.run([sys.executable, during.read_text(), "fire", name.split(":")[1]],
                              capture_output=True, text=True)
        (base / "rung").write_text(rung.stdout + rung.stderr)
elif args[:2] == ["cron", "remove"]:
    if (base / "FAIL_REMOVE").exists():
        sys.exit("remove: boom")
    hits = [j for j in load() if args[2] in (j["id"], j["name"])]
    if len(hits) != 1:
        sys.exit("not found or ambiguous")
    save([j for j in load() if j is not hits[0] and j["id"] != hits[0]["id"]])
'''

FAKE_GOOGLE = '''
import json, sys, time
from pathlib import Path
base = Path(__file__).resolve().parents[5]

class HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HttpError {status}")
        self.resp = type("Resp", (), {"status": status})()

class Call:
    def __init__(self, path, kwargs):
        self.path, self.kwargs = path, kwargs
    def execute(self):
        with (base / "google.calls").open("a") as log:
            log.write(self.path + "\\n")
        while (base / "GOOGLE_HANG").exists():
            time.sleep(0.02)
        if (base / "GOOGLE_FAIL").exists():
            raise RuntimeError("invalid_grant: Token has been expired or revoked")
        if (base / "GOOGLE_EXIT").exists():
            print("Token is invalid. Re-run setup.")
            sys.exit(1)
        if (base / "GOOGLE_GONE").exists():
            raise HttpError(410)
        with (base / "google.log").open("a") as log:
            log.write(json.dumps([self.path, self.kwargs]) + "\\n")
        return {"id": self.path.split(".")[0] + "-1"}

class Resource:
    def __init__(self, name):
        self.name = name
    def __getattr__(self, method):
        return lambda **kwargs: Call(f"{self.name}.{method}", kwargs)

class Service:
    def events(self):
        return Resource("events")
    def tasks(self):
        return Resource("tasks")

def build_service(api, version):
    return Service()

def _tasks_service():
    return Service()

def _rfc3339_due(day):
    return day + "T00:00:00.000Z"
'''

# Stands in for the gateway's python: `-c` is the import probe, `-m edge_tts` the synthesis.
FAKE_PYTHON = '''#!/bin/bash
echo "@NAME@ $*" >> "@BASE@/voice.calls"
if [ "$1" = -c ]; then [ ! -e "@BASE@/HANG-@NAME@" ] || exec sleep 9; exit @PROBE@; fi
[ ! -e "@BASE@/HANG-edge" ] || exec sleep 9
while [ $# -gt 0 ]; do
  case "$1" in
    --file) cp "$2" "@BASE@/spoken"; stat -c %a "$2" > "@BASE@/text-mode" ;;
    --write-media) echo mp3 > "$2" ;;
  esac
  shift
done
[ ! -e "@BASE@/TTS_FAIL" ]
'''
FAKE_FFMPEG = '#!/bin/bash\n[ ! -e "@BASE@/HANG-ffmpeg" ] || exec sleep 9\nfor last; do :; done\necho ogg > "$last"\n'

# The table exactly as the previous version created it: the live database is this one.
OLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id          TEXT PRIMARY KEY,
    text        TEXT NOT NULL,
    at          TEXT NOT NULL,
    mirror      TEXT NOT NULL DEFAULT 'calendar',
    voice       INTEGER NOT NULL DEFAULT 0,
    event_id    TEXT,
    task_id     TEXT,
    job_id      TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  TEXT NOT NULL,
    fired_at    TEXT,
    note        TEXT
);
"""

ID = re.compile(r"r-[0-9a-z]{4}")
ERROR_LINE = "Errore: il promemoria non è programmato"


def local(**delta):
    return datetime.now().astimezone() + timedelta(**delta)


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home"
        (self.home / "cron").mkdir(parents=True)
        (self.home / "cron" / "jobs.json").write_text('{"jobs": []}')
        google = self.home / "skills/productivity/google-workspace/scripts/google_api.py"
        google.parent.mkdir(parents=True)
        google.write_text(FAKE_GOOGLE)
        self.hermes = self.base / "bin" / "hermes"
        self.hermes.parent.mkdir()
        self.hermes.write_text(FAKE_HERMES.replace("@PY@", sys.executable))
        self.hermes.chmod(0o755)
        self.env = dict(os.environ, HERMES_HOME=str(self.home), HOME=str(self.base),
                        PATH=f"{self.hermes.parent}:/usr/bin:/bin",
                        PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("HERMES_REMIND_DELIVER", None)

    def run_cli(self, *args, script=SCRIPT):
        return subprocess.run([sys.executable, str(script), *args],
                              capture_output=True, text=True, env=self.env)

    def ok(self, *args):
        proc = self.run_cli(*args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def kill_when(self, reached, *args):
        """Run the CLI and SIGKILL it with its children as soon as `reached()` holds."""
        proc = subprocess.Popen([sys.executable, str(SCRIPT), *args], env=self.env, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while not reached():
                self.assertIsNone(proc.poll(), "finished before the kill")
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()

    def flag(self, name, content=""):
        (self.base / name).write_text(content)

    def unflag(self, name):
        (self.base / name).unlink()

    def sql(self, query, *params):
        conn = sqlite3.connect(self.home / "reminders.db")
        conn.row_factory = sqlite3.Row
        conn.executescript(OLD_SCHEMA)
        rows = conn.execute(query, params).fetchall()
        conn.commit()
        conn.close()
        return rows

    def add(self, rid, text, at, status="pending", **extra):
        """A row as the previous version wrote it."""
        cols = {"id": rid, "text": text, "at": at.isoformat(), "mirror": "none", "status": status,
                "created_at": local(days=-1).isoformat(), **extra}
        self.sql(f"INSERT INTO reminders ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                 *cols.values())

    def row(self, rid):
        return self.sql("SELECT * FROM reminders WHERE id=?", rid)[0]

    def jobs(self):
        return json.loads((self.home / "cron" / "jobs.json").read_text())["jobs"]

    def add_job(self, rid, at):
        jobs = self.jobs() + [{"id": f"old-{rid}", "name": f"remind:{rid}", "next_run_at": at.isoformat()}]
        (self.home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs}))

    def log(self, name):
        path = self.base / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def google(self):
        return self.log("google.log")


class Snooze(Sandbox):
    def test_moves_the_job_and_prints_one_line(self):
        self.ok("new", "--text", "chiamare alfa", "--at", "in 2h", "--mirror", "none", "--id", "r-aaaa")
        out = self.ok("snooze", "alfa", "3h")
        self.assertRegex(out, r"^posticipato a .+ \d\d:\d\d: chiamare alfa\n$")
        self.assertEqual([j["name"] for j in self.jobs()], ["remind:r-aaaa"])
        row = self.row("r-aaaa")
        self.assertEqual((row["status"], row["at"]), ("pending", self.jobs()[0]["next_run_at"]))
        self.assertEqual(row["job_id"], self.jobs()[0]["id"])

    def test_failed_create_leaves_an_unscheduled_row(self):
        self.ok("new", "--text", "chiamare alfa", "--at", "in 2h", "--mirror", "none", "--id", "r-aaaa")
        self.flag("FAIL_CREATE")
        proc = self.run_cli("snooze", "alfa", "3h")
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.startswith(ERROR_LINE), proc.stdout)
        self.assertNotIn("posticipato", proc.stdout)
        self.assertNotIn("boom", proc.stdout + proc.stderr)
        self.assertNotRegex(proc.stdout + proc.stderr, ID)
        row = self.row("r-aaaa")
        self.assertEqual(row["status"], "unscheduled")
        self.assertIn("boom", row["note"])
        self.assertGreater(datetime.fromisoformat(row["at"]), local(hours=2, minutes=50))

    def test_never_pending_without_a_job_even_if_killed_midway(self):
        self.ok("new", "--text", "chiamare alfa", "--at", "in 2h", "--mirror", "none", "--id", "r-aaaa")
        self.ok("snooze", "alfa", "3h")
        for call in self.log("hermes.log")[1:]:
            has_job = "remind:r-aaaa" in call["names"]
            self.assertTrue(has_job or call["rows"]["r-aaaa"] == "unscheduled", call)

    def test_never_two_jobs_with_one_name(self):
        self.ok("new", "--text", "chiamare alfa", "--at", "in 2h", "--mirror", "none", "--id", "r-aaaa")
        self.flag("FAIL_REMOVE")
        proc = self.run_cli("snooze", "alfa", "3h")
        # The old job would ring first and eat the new time: say it failed, do not pile up.
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(self.jobs()), 1)
        self.assertEqual(self.row("r-aaaa")["status"], "unscheduled")

    def test_retry_by_word_after_a_failure(self):
        self.ok("new", "--text", "chiamare alfa", "--at", "in 2h", "--mirror", "none", "--id", "r-aaaa")
        self.flag("FAIL_CREATE")
        self.run_cli("snooze", "alfa", "3h")
        self.unflag("FAIL_CREATE")
        self.ok("snooze", "alfa", "3h")
        self.assertEqual(self.row("r-aaaa")["status"], "pending")
        self.assertIsNone(self.row("r-aaaa")["note"])
        self.assertEqual(len(self.jobs()), 1)


class Fire(Sandbox):
    def test_pending_prints_time_and_text(self):
        self.add("r-aaaa", "chiamare alfa", local())
        self.assertRegex(self.ok("fire", "r-aaaa"), r"^Promemoria \d\d:\d\d — chiamare alfa\n$")
        self.assertEqual(self.row("r-aaaa")["status"], "fired")
        self.assertEqual(self.ok("fire", "r-aaaa"), "")

    def test_leftover_job_does_not_ring_before_the_new_time(self):
        self.add("r-aaaa", "chiamare alfa", local(hours=1), "unscheduled")
        self.assertEqual(self.ok("fire", "r-aaaa"), "")
        self.assertEqual(self.row("r-aaaa")["status"], "unscheduled")

    def test_unscheduled_but_due_still_rings(self):
        self.add("r-aaaa", "chiamare alfa", local(minutes=-1), "unscheduled")
        self.assertIn("chiamare alfa", self.ok("fire", "r-aaaa"))
        self.assertEqual(self.row("r-aaaa")["status"], "fired")

    def test_label_is_local_whatever_offset_was_stored(self):
        at = local(minutes=-1)
        other = timezone(at.utcoffset() + timedelta(hours=1))
        self.add("r-aaaa", "chiamare alfa", at.astimezone(other))
        self.add("r-bbbb", "pagare beta", at.astimezone(other))
        self.assertTrue(self.ok("fire", "r-aaaa").startswith(f"Promemoria {at:%H:%M} — "))
        self.assertIn(f"r-bbbb  {at:%Y-%m-%dT%H:%M}  pagare beta  [pending, none]", self.ok("list"))

    def test_missing_audio_is_a_clean_line(self):
        self.add("r-aaaa", "chiamare alfa", local(), voice=1)
        proc = self.run_cli("fire", "r-aaaa")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.splitlines()[1:], ["(audio non disponibile)"])
        self.assertIn("edge-tts", proc.stderr)


class Voice(Sandbox):
    def setUp(self):
        super().setUp()
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()
        self.env["TMPDIR"] = str(self.scratch)
        self.executable(self.base / "bin" / "ffmpeg", FAKE_FFMPEG)
        # The path is fixed in /tmp, where Hermes reads it: an id of our own keeps runs apart.
        self.rid = f"r-test-{os.getpid()}"
        self.ogg = Path(f"/tmp/hermes-remind-{self.rid}.ogg")
        self.addCleanup(self.ogg.unlink, missing_ok=True)
        self.add(self.rid, "chiamare il dentista", local(), voice=1)

    def executable(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.replace("@BASE@", str(self.base)))
        path.chmod(0o755)

    def interpreter(self, version, probe="0"):
        self.executable(self.home / "tools" / f"python-{version}" / "bin" / "python3",
                        FAKE_PYTHON.replace("@NAME@", version).replace("@PROBE@", probe))

    def test_text_and_audio_stay_private(self):
        self.interpreter("3.14.9+1")
        self.ogg.write_text("the previous ring, made by the old version")
        self.ogg.chmod(0o664)
        out = self.ok("fire", self.rid).splitlines()
        self.assertEqual(out[1:], [f"MEDIA:{self.ogg}"])
        self.assertEqual(self.ogg.read_text(), "ogg\n")
        self.assertEqual(self.ogg.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.base / "spoken").read_text(), "chiamare il dentista")
        self.assertEqual((self.base / "text-mode").read_text().strip(), "600")
        self.assertNotIn("dentista", (self.base / "voice.calls").read_text())  # argv is world-readable
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_newest_interpreter_that_works_wins(self):
        self.interpreter("3.14.9+1")
        self.interpreter("3.14.10+1")
        self.interpreter("3.15.0+1", probe="1")
        self.interpreter("3.16.0+1")
        (self.home / "tools" / "python-3.16.0+1" / "bin" / "python3").chmod(0o644)  # half an update
        self.assertIn("MEDIA:", self.ok("fire", self.rid))
        self.assertTrue((self.base / "voice.calls").read_text().splitlines()[-1].startswith("3.14.10+1 -m edge_tts"))

    def impatient(self):
        """The real script with its time limits, in seconds, cut to one."""
        text, cut = re.subn(r"(?m)^(PROBE|VOICE)_SECONDS = (?:20|60)$", r"\1_SECONDS = 1", SCRIPT.read_text())
        self.assertEqual(cut, 2)
        copy = self.base / "hermes-remind.py"
        copy.write_text(text)
        return copy

    def test_a_voice_that_hangs_does_not_hold_the_reminder(self):
        self.interpreter("3.14.9+1")
        script = self.impatient()
        for what in ("edge", "ffmpeg", "3.14.9+1"):
            with self.subTest(what):
                self.sql("UPDATE reminders SET status='pending'")
                self.flag(f"HANG-{what}")
                began = time.monotonic()
                proc = self.run_cli("fire", self.rid, script=script)
                self.assertLess(time.monotonic() - began, 7)
                self.assertEqual(proc.returncode, 0)
                self.assertRegex(proc.stdout, r"— chiamare il dentista\n\(audio non disponibile\)\n$")
                self.assertNotIn("dentista", proc.stderr)
                self.assertNotEqual(proc.stderr, "")
                self.assertEqual(list(self.scratch.iterdir()), [])
                self.unflag(f"HANG-{what}")

    def test_an_interpreter_that_hangs_is_skipped(self):
        self.interpreter("3.14.9+1")
        self.interpreter("3.15.0+1")
        self.flag("HANG-3.15.0+1")
        self.assertIn("MEDIA:", self.run_cli("fire", self.rid, script=self.impatient()).stdout)

    def test_failed_synthesis_keeps_the_text_and_cleans_up(self):
        self.interpreter("3.14.9+1")
        (self.base / "TTS_FAIL").touch()
        proc = self.run_cli("fire", self.rid)
        self.assertEqual(proc.returncode, 0)
        self.assertRegex(proc.stdout, r"— chiamare il dentista\n\(audio non disponibile\)\n$")
        self.assertNotIn("dentista", proc.stderr)
        self.assertFalse(self.ogg.exists())
        self.assertEqual(list(self.scratch.iterdir()), [])


class New(Sandbox):
    def test_failed_create_exits_1_with_the_same_output(self):
        self.flag("FAIL_CREATE")
        proc = self.run_cli("new", "--text", "delta", "--at", "in 1h", "--mirror", "none", "--id", "r-aaaa")
        self.assertEqual(proc.returncode, 1)
        lines = proc.stdout.splitlines()
        self.assertRegex(lines[0], r"^\S+.* \d\d:\d\d — delta$")
        self.assertEqual(lines[1], ERROR_LINE + " (rilancia con --json per il dettaglio)")
        self.assertEqual(self.row("r-aaaa")["status"], "unscheduled")

    def test_failed_create_exits_1_in_json_too(self):
        self.flag("FAIL_CREATE")
        proc = self.run_cli("new", "--text", "delta", "--at", "in 1h", "--mirror", "none", "--json")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("boom", json.loads(proc.stdout)["error"])

    def test_killed_while_cron_runs_is_repaired_by_reconcile(self):
        self.sql("SELECT 1")
        self.flag("HANG_CREATE")
        self.kill_when(lambda: self.log("hermes.log"),
                       "new", "--text", "delta", "--at", "in 2h", "--id", "r-aaaa")
        self.unflag("HANG_CREATE")
        self.assertEqual((self.row("r-aaaa")["status"], self.jobs()), ("unscheduled", []))
        # No copy was made either: Google never shows a reminder that has no alarm yet.
        self.assertFalse((self.base / "google.calls").exists())
        self.assertIn("1 promemoria sistemati", self.ok("reconcile"))
        self.assertEqual(self.row("r-aaaa")["status"], "pending")
        self.assertEqual(len(self.jobs()), 1)

    def test_killed_while_google_hangs_still_rings(self):
        self.flag("GOOGLE_HANG")
        self.kill_when((self.base / "google.calls").exists,
                       "new", "--text", "delta", "--at", "in 2h", "--id", "r-aaaa")
        self.unflag("GOOGLE_HANG")
        self.assertEqual(self.row("r-aaaa")["status"], "pending")
        self.assertEqual([j["name"] for j in self.jobs()], ["remind:r-aaaa"])
        self.assertIn("0 promemoria sistemati", self.ok("reconcile"))

    def test_a_short_reminder_that_rings_during_cron_create_rings_once(self):
        self.flag("FIRE_DURING_CREATE", str(SCRIPT))
        self.ok("new", "--text", "togliere la pasta", "--at", "in 1m", "--mirror", "none", "--id", "r-aaaa")
        self.assertRegex((self.base / "rung").read_text(), r"^Promemoria \d\d:\d\d — togliere la pasta\n$")
        self.assertEqual(self.row("r-aaaa")["status"], "fired")
        self.assertEqual(self.ok("fire", "r-aaaa"), "")

    def test_both_failures_do_not_promise_a_ring(self):
        self.flag("FAIL_CREATE")
        self.flag("GOOGLE_FAIL")
        lines = self.run_cli("new", "--text", "delta", "--at", "in 1h").stdout.splitlines()
        self.assertEqual(lines[1], "Attenzione: copia Google Calendar non creata (login Google scaduto).")
        self.assertTrue(lines[2].startswith(ERROR_LINE))

    def test_missing_hermes_is_reported_not_raised(self):
        self.hermes.unlink()
        proc = self.run_cli("new", "--text", "delta", "--at", "in 1h", "--mirror", "none", "--id", "r-aaaa")
        self.assertEqual(proc.returncode, 1)
        self.assertIn(ERROR_LINE, proc.stdout)
        self.assertEqual(self.row("r-aaaa")["status"], "unscheduled")

    def test_database_is_free_while_cron_runs(self):
        self.ok("new", "--text", "uno", "--at", "in 1h", "--id", "r-aaaa")
        self.ok("new", "--text", "due", "--at", "in 1h", "--mirror", "task", "--id", "r-bbbb")
        self.ok("snooze", "uno", "2h")
        self.add("r-cccc", "tre", local(hours=1), "unscheduled")
        self.add("r-dddd", "quattro", local(hours=1), "unscheduled")
        self.ok("reconcile")
        self.assertEqual([c["args"] for c in self.log("hermes.log") if c["locked"]], [])

    def test_waits_30s_for_a_busy_database(self):
        spec = importlib.util.spec_from_file_location("hermes_remind", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.HERMES_HOME, mod.DB_PATH = self.home, self.home / "reminders.db"
        conn = mod.db()
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 30000)

    def test_dead_google_login_never_blocks_the_reminder(self):
        for n, flag in enumerate(("GOOGLE_FAIL", "GOOGLE_EXIT")):  # google_api.py may sys.exit()
            with self.subTest(flag):
                self.flag(flag)
                out = self.ok("new", "--text", "delta", "--at", "in 1h", "--id", f"r-aaa{n}")
                self.assertEqual(out.splitlines()[1:], [
                    "Attenzione: copia Google Calendar non creata (login Google scaduto). "
                    "Il promemoria suona comunque su Telegram."])
                self.assertEqual(self.row(f"r-aaa{n}")["status"], "pending")
                self.unflag(flag)
        self.assertEqual(len(self.jobs()), 2)

    def test_date_only_asks_for_the_hour(self):
        for mirror in ("calendar", "none"):
            proc = self.run_cli("new", "--text", "delta", "--at", "2099-01-10", "--mirror", mirror)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(proc.stderr, "manca l'ora: a che ora, il 10/01/2099?\n")
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.ok("list"), "nessun promemoria\n")

    def test_date_only_task_rings_at_nine(self):
        out = self.ok("new", "--text", "delta", "--at", "2099-01-10", "--mirror", "task", "--id", "r-aaaa")
        self.assertEqual(out, "Sab 10/01/2099 09:00 — delta\n")
        self.assertEqual(self.google()[0][1]["body"]["due"], "2099-01-10T00:00:00.000Z")

    def test_garbage_time_is_one_clean_line(self):
        proc = self.run_cli("new", "--text", "delta", "--at", "domani alle 9", "--mirror", "none")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(proc.stderr.splitlines()), 1, proc.stderr)


class List(Sandbox):
    def test_a_reminder_without_an_alarm_is_shown_and_marked(self):
        at = local(hours=2)
        self.add("r-aaaa", "chiamare alfa", at, "unscheduled")
        self.add("r-bbbb", "pagare beta", at)
        self.add("r-cccc", "vecchio gamma", at, "cancelled")
        when = f"{at:%Y-%m-%dT%H:%M}"
        self.assertEqual(self.ok("list").splitlines(), [
            f"? r-aaaa  {when}  chiamare alfa  [unscheduled, none]  NON SUONA: hermes-remind reconcile",
            f"· r-bbbb  {when}  pagare beta  [pending, none]"])


class Reconcile(Sandbox):
    def test_repairs_unscheduled_rows(self):
        self.flag("FAIL_CREATE")
        self.run_cli("new", "--text", "delta", "--at", "in 1h", "--mirror", "none", "--id", "r-aaaa")
        self.unflag("FAIL_CREATE")
        out = self.ok("reconcile")
        self.assertIn("1 promemoria sistemati, 0 non riusciti", out)
        row = self.row("r-aaaa")
        self.assertEqual((row["status"], row["note"]), ("pending", None))
        self.assertEqual(len(self.jobs()), 1)
        self.assertIn("0 promemoria sistemati, 0 non riusciti", self.ok("reconcile"))

    def test_replaces_the_leftover_job_of_a_failed_snooze(self):
        at = local(hours=5)
        self.add("r-aaaa", "delta", at, "unscheduled")
        self.add_job("r-aaaa", local(hours=1))
        self.ok("reconcile")
        self.assertEqual([j["next_run_at"] for j in self.jobs()], [at.isoformat()])

    def test_counts_only_what_it_repaired(self):
        self.add("r-aaaa", "uno", local(hours=1), "unscheduled")
        self.add("r-bbbb", "due", local(hours=1), "unscheduled")
        self.add("r-cccc", "tre", local(hours=-1), "unscheduled")
        self.flag("FAIL_CREATE", "remind:r-bbbb")
        proc = self.run_cli("reconcile")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("1 promemoria sistemati, 1 non riusciti, 1 già passati", proc.stdout)
        self.assertEqual([self.row(r)["status"] for r in ("r-aaaa", "r-bbbb", "r-cccc")],
                         ["pending", "unscheduled", "missed"])

    def test_failure_on_a_pending_row_is_visible_to_doctor(self):
        self.add("r-aaaa", "uno", local(hours=1))
        self.flag("FAIL_CREATE")
        self.run_cli("reconcile")
        self.assertIn("[unscheduled", self.ok("list", "--all"))

    def test_leaves_a_healthy_reminder_alone(self):
        self.add("r-aaaa", "uno", local(hours=1))
        self.add_job("r-aaaa", local(hours=1))
        self.assertIn("0 promemoria sistemati", self.ok("reconcile"))
        self.assertEqual(self.jobs()[0]["id"], "old-r-aaaa")


class Resolve(Sandbox):
    def fired(self, rid, text, **ago):
        when = local(**{k: -v for k, v in ago.items()})
        self.add(rid, text, when, "fired", fired_at=when.isoformat())

    def test_pending_wins_over_old_and_recent_fired(self):
        self.fired("r-aaaa", "chiamare il dentista", days=30)
        self.fired("r-bbbb", "chiamare il dentista", hours=1)
        self.add("r-cccc", "chiamare il dentista", local(hours=1))
        self.ok("done", "dentista")
        self.assertEqual([self.row(r)["status"] for r in ("r-aaaa", "r-bbbb", "r-cccc")],
                         ["fired", "fired", "done"])

    def test_done_and_snooze_take_the_latest_fired(self):
        self.fired("r-aaaa", "chiamare il dentista", hours=1)
        self.fired("r-bbbb", "chiamare il dentista", hours=5)
        self.fired("r-cccc", "chiamare il dentista", days=3)
        self.ok("snooze", "dentista", "10m")
        self.assertEqual(self.row("r-aaaa")["status"], "pending")
        self.ok("done", "dentista")
        self.ok("done", "dentista")
        self.assertEqual([self.row(r)["status"] for r in ("r-aaaa", "r-bbbb", "r-cccc")],
                         ["done", "done", "fired"])
        self.assertEqual(self.run_cli("done", "dentista").returncode, 1)

    def test_a_reminder_just_reported_as_lost_can_be_snoozed(self):
        self.add("r-aaaa", "chiamare il dentista", local(days=-2))
        self.assertIn("Promemoria perso", self.ok("fire", "r-aaaa"))
        self.ok("snooze", "dentista", "1h")
        self.assertEqual(self.row("r-aaaa")["status"], "pending")

    def test_rm_ignores_fired_rows(self):
        self.fired("r-aaaa", "chiamare il dentista", hours=1)
        self.assertEqual(self.run_cli("rm", "dentista").returncode, 1)
        self.assertEqual(self.row("r-aaaa")["status"], "fired")

    def test_exact_id_reaches_any_state(self):
        self.fired("r-aaaa", "chiamare il dentista", days=30)
        self.ok("done", "r-aaaa")
        self.assertEqual(self.row("r-aaaa")["status"], "done")

    def test_empty_ref_is_refused(self):
        self.add("r-aaaa", "unico", local(hours=1))
        for ref in ("", "  "):
            for cmd in (["rm", ref], ["done", ref], ["snooze", ref, "10m"]):
                self.assertEqual(self.run_cli(*cmd).returncode, 1)
        self.assertEqual(self.row("r-aaaa")["status"], "pending")

    def test_ambiguity_shows_time_and_text_never_ids(self):
        self.add("r-aaaa", "chiamare il dentista", local(days=3))
        self.add("r-aabb", "pagare il dentista", local(days=4))
        for ref in ("dentista", "r-aa"):
            proc = self.run_cli("rm", ref)
            self.assertEqual(proc.returncode, 1)
            self.assertNotRegex(proc.stderr, ID)
            self.assertRegex(proc.stderr, r"\d\d:\d\d — chiamare il dentista")
            self.assertRegex(proc.stderr, r"\d\d:\d\d — pagare il dentista")


class GoogleCopies(Sandbox):
    def new(self, mirror, at="in 2h"):
        self.ok("new", "--text", "delta", "--at", at, "--mirror", mirror, "--id", "r-aaaa")
        (self.base / "google.log").unlink(missing_ok=True)

    def reset(self):
        self.sql("DELETE FROM reminders")
        (self.home / "cron" / "jobs.json").write_text('{"jobs": []}')

    def test_snooze_moves_the_event(self):
        self.new("calendar")
        self.ok("snooze", "delta", "1d")
        at = datetime.fromisoformat(self.row("r-aaaa")["at"])
        [(path, kwargs)] = self.google()
        self.assertEqual((path, kwargs["eventId"]), ("events.patch", "events-1"))
        self.assertEqual(kwargs["body"], {
            "start": {"dateTime": at.isoformat()},
            "end": {"dateTime": (at + timedelta(minutes=15)).isoformat()}})

    def test_snooze_moves_the_task(self):
        self.new("task")
        self.ok("snooze", "delta", "3d")
        at = datetime.fromisoformat(self.row("r-aaaa")["at"])
        [(path, kwargs)] = self.google()
        self.assertEqual((path, kwargs["task"]), ("tasks.patch", "tasks-1"))
        self.assertEqual(kwargs["body"], {"due": f"{at:%Y-%m-%d}T00:00:00.000Z"})

    def test_snooze_survives_google(self):
        for mirror, label in (("calendar", "Google Calendar"), ("task", "Google Tasks")):
            for flag in ("GOOGLE_FAIL", "GOOGLE_EXIT"):
                with self.subTest(mirror=mirror, flag=flag):
                    self.new(mirror)
                    self.flag(flag)
                    lines = self.ok("snooze", "delta", "1d").splitlines()
                    self.unflag(flag)
                    self.assertTrue(lines[0].startswith("posticipato a "))
                    self.assertEqual(lines[1:], [
                        f"Attenzione: copia {label} non spostata (login Google scaduto). "
                        "Il promemoria suona comunque su Telegram."])
                    self.assertEqual(self.row("r-aaaa")["status"], "pending")
                    self.reset()

    def test_failed_snooze_does_not_promise_a_ring(self):
        self.new("calendar")
        self.flag("FAIL_CREATE")
        self.flag("GOOGLE_FAIL")
        self.assertNotIn("suona comunque", self.run_cli("snooze", "delta", "1d").stdout)

    def test_rm_deletes_both_kinds(self):
        for mirror, call in (("calendar", "events.delete"), ("task", "tasks.delete")):
            self.new(mirror)
            self.assertEqual(self.ok("rm", "delta"), "annullato: delta\n")
            self.assertEqual([c[0] for c in self.google()], [call])
            self.reset()

    def test_done_deletes_only_a_future_event(self):
        self.new("calendar")
        self.assertEqual(self.ok("done", "delta"), "fatto: delta\n")
        self.assertEqual([c[0] for c in self.google()], ["events.delete"])
        (self.base / "google.log").unlink()
        past = local(hours=-1)
        self.add("r-bbbb", "past", past, "fired", event_id="ev", fired_at=past.isoformat())
        self.ok("done", "past")
        self.assertEqual(self.google(), [])

    def test_done_completes_the_task(self):
        self.new("task")
        self.assertEqual(self.ok("done", "delta"), "fatto: delta\n")
        self.assertEqual(self.google()[0][1]["body"], {"status": "completed"})

    def test_done_and_rm_name_the_copy_they_missed(self):
        for mirror, label in (("calendar", "Google Calendar"), ("task", "Google Tasks")):
            for cmd, word in (("done", "fatto"), ("rm", "annullato")):
                for flag in ("GOOGLE_FAIL", "GOOGLE_EXIT"):
                    self.new(mirror)
                    self.flag(flag)
                    self.assertEqual(self.ok(cmd, "delta"), f"{word}: delta ({label} non aggiornato)\n")
                    self.unflag(flag)
                    self.reset()

    def test_a_copy_the_user_already_deleted_is_not_a_failure(self):
        self.new("calendar")
        self.flag("GOOGLE_GONE")
        self.assertEqual(self.ok("rm", "delta"), "annullato: delta\n")

    def test_nothing_is_touched_without_a_stored_id(self):
        for cmd in (["snooze", "delta", "1h"], ["done", "delta"], ["rm", "delta"]):
            self.new("none")
            self.ok(*cmd)
            self.reset()
        self.assertEqual(self.google(), [])


class LiveDatabase(Sandbox):
    """Rows, jobs and wrappers written by the previous version keep working."""

    def test_old_rows_fire_snooze_and_close(self):
        self.add("r-0001", "chiamare alfa", local(), mirror="calendar", event_id="ev1", job_id="old-r-0001")
        self.add("r-0002", "pagare beta", local(days=2), mirror="calendar", event_id="ev2")
        self.add("r-0003", "spedire gamma", local(days=3), mirror="task", task_id="ta3")
        for rid, days in (("r-0001", 0), ("r-0002", 2), ("r-0003", 3)):
            self.add_job(rid, local(days=days))
        scripts = self.home / "scripts"
        (scripts / "reminders").mkdir(parents=True)
        (scripts / "hermes-remind.py").symlink_to(SCRIPT)
        wrapper = scripts / "reminders" / "fire-r-0001.py"
        wrapper.write_text(
            "import runpy, sys\n"
            "from pathlib import Path\n"
            'main = Path(__file__).resolve().parents[1] / "hermes-remind.py"\n'
            "sys.argv = [\"hermes-remind\", \"fire\", 'r-0001']\n"
            'runpy.run_path(str(main), run_name="__main__")\n')
        proc = subprocess.run([sys.executable, str(wrapper)], capture_output=True, text=True, env=self.env)
        self.assertRegex(proc.stdout, r"^Promemoria \d\d:\d\d — chiamare alfa\n$")
        self.ok("snooze", "beta", "1d")
        self.ok("done", "gamma")
        self.ok("done", "alfa")
        self.assertEqual([self.row(f"r-000{n}")["status"] for n in (1, 2, 3)], ["done", "pending", "done"])
        self.assertEqual([c[0] for c in self.google()], ["events.patch", "tasks.patch"])


if __name__ == "__main__":
    unittest.main()
