"""backup-check.sh: silent when every byte can be read, and it never prints a credential."""

import os
import signal
import subprocess
import time
import unittest

from monitoring import sandbox
from monitoring.sandbox import Sandbox

SECRETS = {"RESTIC_PASSWORD": "correct horse battery", "AWS_ACCESS_KEY_ID": "0035deadbeef0000001",
           "AWS_SECRET_ACCESS_KEY": "K003/abc+def*[x]?", "HEARTBEAT_URL": "https://heartbeat.invalid/uuid"}
RESTIC = sandbox.RESTIC + """printf '%s\\n' "$HOME" "$RESTIC_PASSWORD" "$AWS_SECRET_ACCESS_KEY" > "$LOG/environment"
[ -z "${NOISE:-}" ] || seq -f 'pack %g ok' "$NOISE"
echo "using temporary cache"
[ -z "${RESTIC_SLEEP:-}" ] || { echo "read all data as $AWS_ACCESS_KEY_ID"; touch "$LOG/reading"; sleep "$RESTIC_SLEEP"; }
[ "${RESTIC_RC:-0}" = 0 ] || printf '%s\\n' "$SAYS" >&2
exit "${RESTIC_RC:-0}"
"""
EARLIER = "1893456000\n"


class BackupCheckTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.box.stub("restic", RESTIC)
        self.credentials(RESTIC_REPOSITORY="s3:https://s3.invalid/bucket/hermes")
        self.state = self.box.root / "var/lib/hermes-backup-check"
        self.state.mkdir(parents=True)
        self.last_good = self.state / "last-good"
        self.script = self.box.script("backup-check.sh")

    def credentials(self, **extra) -> None:
        self.box.write("etc/hermes-backup.env", "# comment\n" + "".join(
            f"{name}='{value}'\n" for name, value in {**SECRETS, **extra}.items()))

    def failure(self, says="Fatal: repository contains errors", rc=1, **env) -> str:
        run = self.box.run(self.script, RESTIC_RC=str(rc), SAYS=says, **env)
        self.assertEqual((run.returncode, run.stdout), (rc, ""))
        for name, secret in SECRETS.items():
            self.assertNotIn(secret, run.stderr, name)
        return run.stderr

    def test_silent_when_the_repository_is_sound(self):
        run = self.box.run(self.script, NOISE="50")
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "", ""))
        self.assertEqual(self.box.log("notify"), "")

    def test_reads_everything_and_waits_for_a_running_backup(self):
        self.box.run(self.script)
        self.assertEqual(self.box.log("restic").splitlines()[-1], "check --read-data --retry-lock 15m")

    def test_clears_dead_locks_first_and_never_one_in_use(self):
        # Without options `unlock` removes only stale locks; --remove-all would take a live one too.
        (self.box.root / "dead-lock").touch()
        run = self.box.run(self.script)
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        calls = self.box.log("restic").splitlines()
        self.assertEqual([call.split()[0] for call in calls], ["unlock", "check"])
        self.assertNotIn("--remove-all", " ".join(calls))

    def test_restic_gets_the_credentials_and_roots_home(self):
        self.box.run(self.script)
        self.assertEqual(self.box.log("environment").splitlines(),
                         ["/root", SECRETS["RESTIC_PASSWORD"], SECRETS["AWS_SECRET_ACCESS_KEY"]])

    def test_failure_keeps_the_code_and_the_last_lines_of_restic(self):
        # 11 is what restic returns when the repository stays locked.
        for rc in (1, 11):
            with self.subTest(rc=rc):
                lines = self.failure(rc=rc, NOISE="5000").splitlines()
                self.assertEqual(lines[-1], "Fatal: repository contains errors")
                self.assertIn("pack 5000 ok", lines)
                self.assertNotIn("pack 100 ok", lines)
                self.assertLess(len(lines), 25)

    def test_credentials_never_reach_the_journal(self):
        said = self.failure(says="; ".join(f"bad {v}" for v in SECRETS.values()))
        self.assertIn("bad ***", said)

    def test_credentials_inside_the_repository_address(self):
        for password in ("hunter2", "hun@ter2", "@hunter2@"):
            with self.subTest(password=password):
                address = f"rest:https://owner:{password}@backup.invalid/hermes"
                self.credentials(RESTIC_REPOSITORY=address)
                said = self.failure(says=f"Fatal: unable to open {address}: EOF, mail a@b.invalid")
                self.assertIn("open rest:https://***@backup.invalid/hermes: EOF, mail a@b.invalid", said)

    def test_a_short_harmless_value_does_not_garble_the_message(self):
        self.credentials(RESTIC_EXTRA_ARGS="", RESTIC_COMPRESSION="s")
        self.assertIn("Fatal: repository contains errors", self.failure())

    def test_no_credentials_file(self):
        (self.box.root / "etc/hermes-backup.env").unlink()
        run = self.box.run(self.script)
        self.assertEqual(run.returncode, 1)
        self.assertIn("hermes-backup.env", run.stderr)
        self.assertEqual(self.box.log("restic"), "")

    def test_remembers_when_the_last_good_run_ended(self):
        before = int(time.time())
        self.box.run(self.script)
        good = self.last_good.read_text()
        self.assertRegex(good, r"^\d+\n$")
        self.assertTrue(before <= int(good) <= time.time())
        self.last_good.write_text(EARLIER)
        self.failure()
        self.assertEqual(self.last_good.read_text(), EARLIER)
        self.assertEqual(list(self.state.iterdir()), [self.last_good])  # nor what restic said, uncensored

    @unittest.skipIf(os.getuid() == 0, "root writes everywhere")
    def test_a_good_run_that_cannot_be_recorded_is_a_failure(self):
        self.state.chmod(0o500)
        run = self.box.run(self.script)
        self.assertNotEqual(run.returncode, 0)
        self.assertNotEqual(run.stderr, "")

    def test_stopped_by_the_time_limit_it_says_how_far_it_got(self):
        self.last_good.write_text(EARLIER)
        with (self.box.root / "log/stderr").open("w") as stderr:
            proc = subprocess.Popen(["bash", str(self.script)], env={**self.box.env, "RESTIC_SLEEP": "30"},
                                    stdout=subprocess.DEVNULL, stderr=stderr, start_new_session=True)
        for _ in range(100):
            if (self.box.root / "log/reading").exists():
                break
            time.sleep(0.05)
        os.killpg(proc.pid, signal.SIGTERM)  # systemd signals the whole cgroup
        self.assertNotEqual(proc.wait(timeout=20), 0)
        said = self.box.log("stderr")
        self.assertIn("time limit", said)
        self.assertIn("using temporary cache\nread all data as ***\n", said)
        self.assertNotIn(SECRETS["AWS_ACCESS_KEY_ID"], said)
        self.assertEqual(self.last_good.read_text(), EARLIER)
        self.assertEqual(list(self.state.iterdir()), [self.last_good])


if __name__ == "__main__":
    unittest.main()
