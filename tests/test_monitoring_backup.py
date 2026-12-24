"""The nightly backup that setup-backup.sh generates: one bad input must not cost the night."""

import os
import shutil
import signal
import sqlite3
import subprocess
import time
import unittest
from pathlib import Path

from monitoring import sandbox
from monitoring.sandbox import Sandbox

HEARTBEAT = "https://heartbeat.invalid/x"
RESTIC = sandbox.RESTIC + """[ -z "${RESTIC_SLEEP:-}" ] || sleep "$RESTIC_SLEEP"
exit "${RESTIC_RC:-0}"
"""


def make_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE t (x)")
        con.execute("INSERT INTO t VALUES (42)")
    con.close()


def make_big_db(path: Path) -> None:
    """Enough pages to damage one in the middle and leave the header alone."""
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as con:
        con.execute("PRAGMA journal_mode=WAL")  # like the live ones, so the copies say WAL too
        con.execute("CREATE TABLE t (x)")
        con.executemany("INSERT INTO t VALUES (?)", [("row" * 100,)] * 200)
    con.close()


def damage_a_page(path: Path) -> None:
    with path.open("r+b") as f:
        f.seek(3 * 4096)
        f.write(b"\xff" * 4096)


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.box.stub("id", "#!/bin/bash\necho 0\n")  # setup-backup.sh wants root
        self.box.stub("restic", RESTIC)
        self.box.write("etc/hermes-backup.env", f"HEARTBEAT_URL={HEARTBEAT}\n")
        self.dumps = self.box.root / "var/backups/hermes-dbs"
        make_db(self.box.hermes / "state.db")
        make_db(self.box.hermes / "finance/finance.db")

    def setup_script(self, extra: str = "") -> Path:
        setup = self.box.script("setup-backup.sh")
        self.box.write("opt/hermes-vps/vars.env", f'AGENT_USER=hermes\nBACKUP_EXTRA_PATHS="{extra}"\n')
        for unit in ("hermes-backup.service", "hermes-backup.timer"):
            self.box.write(f"opt/hermes-vps/systemd/{unit}", "")
        return setup

    def generate(self, extra: str = "") -> Path:
        """Render through the same DESTDIR contract verify-deploy.sh uses."""
        dest = self.box.root / "dest"
        run = self.box.run(self.setup_script(extra), DESTDIR=str(dest))
        self.assertEqual(run.returncode, 0, run.stderr)
        out = dest / "usr/local/sbin/hermes-backup"
        self.assertEqual(out.stat().st_mode & 0o777, 0o700)
        return out

    def pings(self) -> list[str]:
        return [line.split()[-1].removeprefix(HEARTBEAT) for line in self.box.log("curl").splitlines()]

    def assertFailedOnce(self, run, *named):
        self.assertNotEqual(run.returncode, 0)
        self.assertEqual(self.pings(), ["/start", "/fail"])
        for name in named:
            self.assertIn(name, run.stderr.splitlines()[-1])

    def test_all_good(self):
        extra = self.box.write("home/hermes/cv/cv.tex", "x").parent
        run = self.box.run(self.generate(str(extra)))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.pings(), ["/start", ""])
        self.assertEqual(self.box.log("restic").count("backup "), 1)
        self.assertTrue(self.box.log("restic").rstrip().endswith(f"{self.dumps} {extra}"))
        self.assertEqual(sorted(p.name for p in self.dumps.iterdir()),
                         ["finance_finance.db.dump", "state.db.dump"])
        for dump in self.dumps.iterdir():
            self.assertEqual(dump.stat().st_mode & 0o777, 0o600)
            with sqlite3.connect(dump) as con:
                self.assertEqual(con.execute("SELECT x FROM t").fetchall(), [(42,)])
            con.close()

    def test_only_the_agent_opens_its_databases(self):
        real = Path(shutil.which("sqlite3", path=self.box.env["PATH"]))
        if real.is_relative_to(self.box.root):  # the stand-in, about to be replaced
            real = real.rename(f"{real}-real")
        self.box.stub("sqlite3", f'#!/bin/bash\necho "${{AS:-root}} $1" >> "$LOG/sqlite3"\nexec {real} "$@"\n')
        self.box.stub("sudo", '#!/bin/bash\n[ "$1" = -u ] || exit 9\nexport AS="$2"\nshift 2\nexec "$@"\n')
        run = self.box.run(self.generate())
        self.assertEqual(run.returncode, 0, run.stderr)
        opened = {tuple(line.split()) for line in self.box.log("sqlite3").splitlines()}
        self.assertEqual(opened, {("hermes", str(self.box.hermes / "state.db")),
                                  ("hermes", str(self.box.hermes / "finance/finance.db")),
                                  ("root", str(self.dumps / ".new"))})  # the check of the received copy

    def test_no_copy_is_left_in_the_agents_home(self):
        self.box.write("home/hermes/.hermes/aaa.db", "not a database, " * 100)
        self.box.run(self.generate())
        self.assertEqual(list((self.box.root / "home/hermes").glob(".hermes-dump*")), [])

    def test_corrupt_database_does_not_cancel_the_night(self):
        self.box.write("home/hermes/.hermes/aaa.db", "not a database, " * 100)
        run = self.box.run(self.generate())
        self.assertEqual(self.box.log("restic").count("backup "), 1)
        self.assertTrue((self.dumps / "state.db.dump").exists())
        self.assertTrue((self.dumps / "finance_finance.db.dump").exists())
        self.assertFailedOnce(run, "aaa.db")

    def test_page_damage_keeps_the_last_good_dump(self):
        # sqlite3 .backup copies a damaged page and exits 0: only a check of the copy sees it.
        script = self.generate()
        state, finance = self.box.hermes / "state.db", self.box.hermes / "finance/finance.db"
        make_big_db(state)
        self.assertEqual(self.box.run(script).returncode, 0)
        dump = self.dumps / "state.db.dump"
        good, made = dump.read_bytes(), time.time() - 2 * 86400
        os.utime(dump, (made, made))
        for log in ("curl", "restic"):
            (self.box.root / "log" / log).unlink()

        damage_a_page(state)
        with sqlite3.connect(finance) as con:
            con.execute("INSERT INTO t VALUES (43)")
        con.close()
        run = self.box.run(script)
        night = time.strftime("%Y-%m-%d", time.localtime(made))
        self.assertFailedOnce(run, f"database state.db (its dump is from an earlier night: {night})")
        self.assertNotIn("finance", run.stderr)
        self.assertEqual(dump.read_bytes(), good)
        self.assertEqual(self.box.log("restic").count("backup "), 1)
        with sqlite3.connect(self.dumps / "finance_finance.db.dump") as con:
            self.assertEqual(con.execute("SELECT x FROM t").fetchall(), [(42,), (43,)])
        con.close()
        self.assertEqual(sorted(p.name for p in self.dumps.iterdir()),
                         ["finance_finance.db.dump", "state.db.dump"])

    def test_a_database_that_lost_its_tables_does_not_replace_the_dump(self):
        # Truncated to nothing, or every table dropped: sqlite finds both perfectly sound.
        state, dump = self.box.hermes / "state.db", self.dumps / "state.db.dump"
        script = self.generate()
        self.box.run(script)
        good = dump.read_bytes()

        def drop_all():
            with sqlite3.connect(state) as con:
                con.execute("CREATE TABLE IF NOT EXISTS t (x)")
                con.execute("DROP TABLE t")
            con.close()

        for name, empty in (("zero bytes", lambda: state.write_bytes(b"")), ("no tables", drop_all)):
            with self.subTest(name):
                for log in ("curl", "restic"):
                    (self.box.root / "log" / log).unlink()
                empty()
                run = self.box.run(script)
                self.assertFailedOnce(run, "database state.db (its dump is from an earlier night")
                self.assertIn("state.db: copy rejected: it has no tables, and its last dump has some", run.stderr)
                self.assertEqual(dump.read_bytes(), good)
                self.assertEqual(self.box.log("restic").count("backup "), 1)
                self.assertEqual(sorted(p.name for p in self.dumps.iterdir()),
                                 ["finance_finance.db.dump", "state.db.dump"])

    def test_a_database_that_never_had_tables_is_fine(self):
        (self.box.hermes / "unused.db").touch()
        script = self.generate()
        for night in (1, 2):
            with self.subTest(night=night):
                run = self.box.run(script)
                self.assertEqual((run.returncode, run.stderr), (0, ""))
        make_db(self.box.hermes / "unused.db")
        self.assertEqual(self.box.run(script).returncode, 0)
        with sqlite3.connect(self.dumps / "unused.db.dump") as con:
            self.assertEqual(con.execute("SELECT x FROM t").fetchall(), [(42,)])
        con.close()

    def test_page_damage_on_the_first_night(self):
        make_big_db(self.box.hermes / "state.db")
        damage_a_page(self.box.hermes / "state.db")
        self.assertFailedOnce(self.box.run(self.generate()), "database state.db (no earlier dump)")
        self.assertEqual([p.name for p in self.dumps.iterdir()], ["finance_finance.db.dump"])

    def test_check_leaves_nothing_beside_the_dumps(self):
        # Worst case: every sqlite3 call dies on exit and leaves its -wal and -shm behind.
        make_big_db(self.box.hermes / "state.db")
        sqlite = Path(shutil.which("sqlite3", path=f"{self.box.root}/bin:/usr/bin:/bin"))
        if sqlite.is_relative_to(self.box.root):
            sqlite = sqlite.rename(sqlite.with_name("sqlite3-stand-in"))
        self.box.stub("sqlite3", f"""#!/bin/bash
"{sqlite}" "$@"; rc=$?
for a in "$@"; do
  f="${{a#.backup \\'}}"; f="${{f%\\'}}"
  case "$f" in "$ROOT"/var/backups/*) touch "$f-wal" "$f-shm" ;; esac
done
exit $rc
""")
        script = self.generate()
        for night in (1, 2):
            with self.subTest(night=night):
                self.assertEqual(self.box.run(script).returncode, 0)
                self.assertEqual(sorted(p.name for p in self.dumps.iterdir()),
                                 ["finance_finance.db.dump", "state.db.dump"])

    def test_leftovers_of_an_interrupted_run(self):
        self.dumps.mkdir(parents=True)
        for name in (".new", ".new-wal", "state.db.dump-wal", "state.db.dump-shm"):
            (self.dumps / name).write_text("half written, " * 100)
        run = self.box.run(self.generate())
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(sorted(p.name for p in self.dumps.iterdir()),
                         ["finance_finance.db.dump", "state.db.dump"])

    def test_dump_left_readable_by_an_older_version(self):
        script = self.generate()
        self.box.run(script)
        (self.dumps / "state.db.dump").chmod(0o644)
        self.box.run(script)
        self.assertEqual((self.dumps / "state.db.dump").stat().st_mode & 0o777, 0o600)

    def test_missing_extra_path_is_reported(self):
        run = self.box.run(self.generate(f"{self.box.root}/gone"))
        self.assertEqual(self.box.log("restic").count("backup "), 1)
        self.assertNotIn("/gone", self.box.log("restic"))
        self.assertFailedOnce(run, f"{self.box.root}/gone")

    def test_jobs_folder_is_saved_as_soon_as_it_exists(self):
        script = self.generate()
        jobs = self.box.root / "home/hermes/jobs"
        for exists in (False, True):  # same rendered script: the choice is made at run time
            with self.subTest(exists=exists):
                for log in ("curl", "restic"):
                    (self.box.root / "log" / log).unlink(missing_ok=True)
                if exists:
                    self.box.write("home/hermes/jobs/notes.md", "x")
                run = self.box.run(script)
                self.assertEqual((run.returncode, run.stderr), (0, ""))
                self.assertEqual(self.pings(), ["/start", ""])
                self.assertEqual(self.box.log("restic").split().count(str(jobs)), int(exists))

    def test_jobs_folder_listed_as_extra_path_too(self):
        jobs = self.box.write("home/hermes/jobs/notes.md", "x").parent
        other = self.box.write("srv-data/x", "x").parent
        for spelling in (f"{jobs}", f"{jobs}/", f"{jobs.parent}//jobs", f"{jobs.parent}/./jobs"):
            with self.subTest(spelling=spelling):
                for log in ("curl", "restic"):
                    (self.box.root / "log" / log).unlink(missing_ok=True)
                run = self.box.run(self.generate(f"{spelling} {other}"))
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(self.pings(), ["/start", ""])
                self.assertEqual(self.box.log("restic").split()[-3:],
                                 [str(self.dumps), str(jobs), str(other)])

    def test_jobs_folder_listed_but_missing_is_reported(self):
        jobs = f"{self.box.root}/home/hermes/jobs"
        self.assertFailedOnce(self.box.run(self.generate(jobs)), jobs)

    def test_dead_lock_does_not_cost_the_night(self):
        # A `restic check` that was killed leaves its lock, and it would block every later night.
        (self.box.root / "dead-lock").touch()
        run = self.box.run(self.generate())
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertEqual([call.split()[0] for call in self.box.log("restic").splitlines()], ["unlock", "backup"])
        self.assertNotIn("--remove-all", self.box.log("restic"))

    def test_backup_goes_on_when_the_unlock_fails(self):
        run = self.box.run(self.generate(), UNLOCK_RC="1")
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertEqual(self.pings(), ["/start", ""])
        self.assertEqual(self.box.log("restic").count("backup "), 1)

    def test_backup_waits_for_the_monthly_check(self):
        self.box.run(self.generate())
        self.assertRegex(self.box.log("restic"), r"(?m)^backup --retry-lock 30m ")

    def test_restic_failure_is_reported_once(self):
        run = self.box.run(self.generate(), RESTIC_RC="3")
        self.assertFailedOnce(run, "restic")

    def test_every_failure_is_named(self):
        self.box.write("home/hermes/.hermes/aaa.db", "not a database, " * 100)
        run = self.box.run(self.generate("/nonexistent-extra"), RESTIC_RC="1")
        self.assertFailedOnce(run, "aaa.db", "/nonexistent-extra", "restic")

    def test_dump_of_a_deleted_database_is_removed(self):
        self.dumps.mkdir(parents=True)
        (self.dumps / "old.db.dump").write_text("x")
        (self.dumps / "notes.txt").write_text("x")
        run = self.box.run(self.generate())
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(sorted(p.name for p in self.dumps.iterdir()),
                         ["finance_finance.db.dump", "notes.txt", "state.db.dump"])

    def test_dump_of_a_database_that_fails_tonight_is_kept(self):
        self.dumps.mkdir(parents=True)
        make_db(self.dumps / "aaa.db.dump")
        self.box.write("home/hermes/.hermes/aaa.db", "not a database, " * 100)
        self.assertFailedOnce(self.box.run(self.generate()), "aaa.db")
        with sqlite3.connect(self.dumps / "aaa.db.dump") as con:
            self.assertEqual(con.execute("SELECT x FROM t").fetchall(), [(42,)])
        con.close()
        self.assertEqual(list(self.dumps.glob(".new*")), [])

    def test_nothing_is_removed_when_no_database_is_found(self):
        self.dumps.mkdir(parents=True)
        (self.dumps / "old.db.dump").write_text("x")
        (self.box.hermes / "state.db").unlink()
        (self.box.hermes / "finance/finance.db").unlink()
        self.box.run(self.generate())
        self.assertTrue((self.dumps / "old.db.dump").exists())

    @unittest.skipIf(os.getuid() == 0, "root reads every directory")
    def test_nothing_is_removed_when_the_scan_is_incomplete(self):
        self.dumps.mkdir(parents=True)
        (self.dumps / "hidden_old.db.dump").write_text("x")
        make_db(self.box.hermes / "hidden/old.db")
        (self.box.hermes / "hidden").chmod(0)
        run = self.box.run(self.generate())
        self.assertEqual(self.box.log("restic").count("backup "), 1)
        self.assertFailedOnce(run)
        self.assertTrue((self.dumps / "hidden_old.db.dump").exists())

    def test_start_timeout_reports_fail_once(self):
        script = self.generate()
        proc = subprocess.Popen(["bash", str(script)], env={**self.box.env, "RESTIC_SLEEP": "30"},
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        for _ in range(100):
            if "backup " in self.box.log("restic"):
                break
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGTERM)  # systemd signals the whole cgroup
        self.assertNotEqual(proc.wait(timeout=20), 0)
        self.assertEqual(self.pings(), ["/start", "/fail"])

    def test_locked_database_gets_time(self):
        self.assertIn(".timeout 30000", self.generate().read_text(encoding="utf-8"))

    def test_printed_test_command_works(self):
        # Run what the installer tells the owner to paste, with a restic that wants credentials.
        self.box.write("etc/hermes-backup.env", "RESTIC_REPOSITORY=r\nRESTIC_PASSWORD=p\n")
        self.box.stub("systemctl", '#!/bin/bash\necho "$*" >> "$LOG/systemctl"\n')
        self.box.stub("restic", '#!/bin/bash\n[ -n "$RESTIC_REPOSITORY" ] && [ -n "$RESTIC_PASSWORD" ]'
                                ' && [ "$*" = snapshots ] && echo listed\n')
        setup = self.box.script("setup-backup.sh").read_text(encoding="utf-8")
        hint, = (line for line in setup.splitlines() if line.startswith('echo "Test now: '))
        printed = self.box.run("-c", hint).stdout.removeprefix("Test now: ")
        run = self.box.run("-c", printed)
        self.assertEqual((run.returncode, run.stdout), (0, "listed\n"), printed + run.stderr)
        self.assertEqual(self.box.log("systemctl"), "start hermes-backup.service\n")

    def install(self, **env):
        """A real run, not a render, with its absolute paths inside the box."""
        self.box.stub("systemctl", '#!/bin/bash\necho "$*" >> "$LOG/systemctl"\n')
        setup = self.setup_script()
        setup.write_text(setup.read_text().replace("$DESTDIR/", f"{self.box.root}/"))
        return self.box.run(setup, **env)

    def everything(self) -> dict:
        logs = self.box.root / "log"
        return {str(p): (p.stat().st_mode, p.is_file() and p.read_bytes())
                for p in self.box.root.rglob("*") if logs not in p.parents and p != logs}

    def assertRefused(self, found, **env):
        self.install(RESTIC_VERSION="0.18.0")
        (self.box.root / "usr/local/sbin/hermes-backup").write_text("the version before")
        next((self.box.root / "etc").glob("hermes-backup*")).chmod(0o640)
        (self.box.root / "log/systemctl").unlink()
        before = self.everything()
        run = self.install(**env)
        self.assertEqual(run.returncode, 1)
        self.assertIn(f"restic 0.16 or later is needed, found {found}", run.stderr)
        self.assertEqual(self.everything(), before)
        self.assertEqual(self.box.log("systemctl"), "")

    def test_a_restic_without_retry_lock_is_refused_before_any_change(self):
        for version in ("0.14.0", "0.12.1", "0.9.6"):
            with self.subTest(version=version):
                self.assertRefused(version, RESTIC_VERSION=version)

    @unittest.skipIf(shutil.which("restic"), "the real restic is on the PATH")
    def test_no_restic_is_refused_before_any_change(self):
        stub = self.box.root / "bin/restic"
        self.box.stub("restic", '#!/bin/bash\n[ -z "$NO_RESTIC" ] || exit 127\n' + RESTIC.split("\n", 1)[1])
        self.assertRefused("none", NO_RESTIC="1")
        stub.unlink()
        self.assertEqual(self.install().returncode, 1)

    def test_a_recent_restic_is_accepted(self):
        for version in ("0.16.0", "0.16.4", "0.18.0", "0.18.0-dev (compiled manually)", "1.0.0"):
            with self.subTest(version=version):
                run = self.install(RESTIC_VERSION=version)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertTrue((self.box.root / "usr/local/sbin/hermes-backup").exists())

    def test_a_locked_repository_is_not_taken_for_a_missing_one(self):
        (self.box.root / "dead-lock").touch()
        self.assertEqual(self.install().returncode, 0)
        self.assertNotIn("init", self.box.log("restic"))

    @unittest.skipIf(shutil.which("restic"), "the real restic is on the PATH")
    def test_a_render_does_not_need_restic(self):
        (self.box.root / "bin/restic").unlink()
        self.generate()

    def test_reinstall_does_not_truncate_the_running_script(self):
        out = self.generate()
        with out.open(encoding="utf-8") as running:
            before = out.read_text(encoding="utf-8")
            self.generate("/another")
            self.assertEqual(running.read(), before)
        self.assertIn("/another", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
