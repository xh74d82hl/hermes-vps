"""restore-drill.sh: every restored dump is checked, and nothing restored is left behind."""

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

# "restore latest --target DIR": copies the fixture snapshot, and notes the mode of DIR.
RESTIC = sandbox.RESTIC + """[ "$1" = restore ] || exit 0
stat -c %a "$4" > "$LOG/target-mode"
cp -r "$ROOT/snapshot/." "$4"
echo restored > "$LOG/restored"
[ -z "${RESTIC_SLEEP:-}" ] || sleep "$RESTIC_SLEEP"
"""


def make_db(path: Path, tables: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as con:
        for i in range(tables):
            con.execute(f"CREATE TABLE t{i} (x)")
        con.executemany("INSERT INTO t0 VALUES (?)", [("row" * 100,)] * 200)
    con.close()


class DrillTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.box.stub("restic", RESTIC)
        self.box.write("etc/hermes-backup.env", "RESTIC_REPOSITORY=stub\n")
        self.box.write("snapshot/home/hermes/.hermes/config.yaml", "model: x\n")
        self.box.write("snapshot/home/hermes/.hermes/finance/preferences.md", "x\n")
        self.dumps = self.box.root / "snapshot/var/backups/hermes-dbs"
        make_db(self.dumps / "state.db.dump", 12)
        make_db(self.dumps / "finance_finance.db.dump", 3)
        self.script = self.box.script("restore-drill.sh")

    def drill(self) -> subprocess.CompletedProcess:
        run = self.box.run(self.script)
        self.assertEqual(list((self.box.root / "tmp").iterdir()), [], "restored files left behind")
        self.assertEqual(run.stdout, self.box.log("notify"), "the journal must hold the verdict")
        return run

    def assertDrillFails(self, *named):
        run = self.drill()
        self.assertEqual(run.returncode, 1)
        self.assertIn("FALLITO", run.stdout)
        for name in named:
            self.assertIn(name, run.stdout)

    def test_all_good(self):
        run = self.drill()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("Drill di ripristino ok", run.stdout)
        self.assertEqual(self.box.log("target-mode").strip(), "700")

    def test_a_dead_lock_does_not_stop_it(self):
        (self.box.root / "dead-lock").touch()
        self.assertEqual(self.drill().returncode, 0)

    def test_corrupt_dump_other_than_state(self):
        dump = self.dumps / "finance_finance.db.dump"
        data = bytearray(dump.read_bytes())
        data[8192:12288] = b"\xff" * 4096  # a page inside the file: the header stays valid
        dump.write_bytes(data)
        self.assertDrillFails("finance_finance.db.dump")

    def test_dump_that_is_not_a_database(self):
        (self.dumps / "kanban.db.dump").write_text("not a database, " * 100)
        self.assertDrillFails("kanban.db.dump")

    def test_empty_dump(self):
        # sqlite reads a zero-byte file as a valid empty database
        (self.dumps / "kanban.db.dump").write_text("")
        self.assertDrillFails("kanban.db.dump")

    def test_finance_directory_without_its_dump(self):
        (self.dumps / "finance_finance.db.dump").unlink()
        self.assertDrillFails("finance")

    def test_no_finance_no_finance_dump_needed(self):
        (self.dumps / "finance_finance.db.dump").unlink()
        shutil.rmtree(self.box.root / "snapshot/home/hermes/.hermes/finance")
        self.assertEqual(self.drill().returncode, 0)

    def test_state_dump_missing(self):
        (self.dumps / "state.db.dump").unlink()
        self.assertDrillFails("state.db")

    def test_no_dump_at_all(self):
        shutil.rmtree(self.dumps)
        self.assertDrillFails("nessun dump")

    def test_too_few_tables(self):
        (self.dumps / "state.db.dump").unlink()
        make_db(self.dumps / "state.db.dump", 2)
        self.assertDrillFails("2 tabelle")

    def test_start_timeout_removes_the_restored_files(self):
        proc = subprocess.Popen(["bash", str(self.script)],
                                env={**self.box.env, "RESTIC_SLEEP": "30"},
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        for _ in range(100):
            if self.box.log("restored"):
                break
            time.sleep(0.05)
        self.assertTrue(list((self.box.root / "tmp").iterdir()))
        os.killpg(proc.pid, signal.SIGTERM)  # systemd signals the whole cgroup
        self.assertNotEqual(proc.wait(timeout=20), 0)
        self.assertEqual(list((self.box.root / "tmp").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
