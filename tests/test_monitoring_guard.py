"""resource-guard.sh: silent when healthy, and an input it cannot read is not healthy."""

import datetime
import json
import os
import shutil
import unittest

from monitoring.sandbox import Sandbox, snapshot_aged

PID = 4242


def in_days(days: int) -> str:
    when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days, hours=1)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.box.host()
        self.box.stub("hermes-python", '#!/bin/bash\nexit "${GOOGLE_RC:-0}"\n')
        self.box.write("etc/hermes-backup.env", "X=1\n")
        self.box.write("home/hermes/.hermes/google_token.json", "{}")
        self.session({"access": {"valid_until": in_days(90)}})
        self.gateway(PID)
        self.box.process(PID, 590)
        self.script = self.box.script("resource-guard.sh")

    def session(self, data) -> None:
        self.box.write("home/hermes/.hermes/enablebanking/session.json", json.dumps(data))

    def gateway(self, pid: int, state: str = "active") -> None:
        # MemoryCurrent counts file cache as well: 5 GB here, so using it would raise an alarm.
        self.box.stub("systemctl", f'#!/bin/bash\ncase "$*" in *MainPID*) echo {pid} ;; '
                                   "*MemoryCurrent*) echo 5368709120 ;; "
                                   f"*is-active*) echo {state} ;; esac\n")

    def guard(self, **env) -> list[str]:
        (self.box.root / "log/notify").unlink(missing_ok=True)
        run = self.box.run(self.script, **env)
        self.assertEqual(run.returncode, 0, run.stderr)
        return [line for line in self.box.log("notify").splitlines() if line.startswith("- ")]

    def assertOneMessage(self, messages, text):
        self.assertEqual(len(messages), 1, messages)
        self.assertIn(text, messages[0])

    def test_silent_when_healthy(self):
        self.assertEqual(self.guard(), [])
        self.assertEqual(self.box.log("notify"), "")

    def test_unused_features_are_silent(self):
        shutil.rmtree(self.box.hermes / "enablebanking")
        (self.box.hermes / "google_token.json").unlink()
        self.assertEqual(self.guard(GOOGLE_RC="1"), [])

    def test_disk_or_memory_unreadable(self):
        for tool, message in (("df", "Spazio su disco non leggibile"), ("free", "Memoria disponibile non leggibile")):
            for name, body in {"fails": "exit 1", "no answer": "exit 0", "cut short": "echo Mem:; echo /dev/x",
                               "not a number": "echo Mem: 1 2 3 4 5 molta; echo /dev/x 1 2 3 - /"}.items():
                with self.subTest(tool=tool, name=name):
                    self.box.host()
                    self.box.stub(tool, f"#!/bin/bash\n{body}\n")
                    self.assertOneMessage(self.guard(), message)

    def test_gateway_memory_unreadable(self):
        self.gateway(0)
        self.assertOneMessage(self.guard(), "Memoria del gateway non leggibile")

    def test_stopped_gateway_is_one_message(self):
        self.gateway(0, "inactive")
        self.assertOneMessage(self.guard(), "Gateway non attivo: inactive")

    def test_backup_configuration_missing(self):
        (self.box.root / "etc/hermes-backup.env").unlink()
        self.assertOneMessage(self.guard(), "Backup non verificabile")

    @unittest.skipIf(shutil.which("restic"), "the real restic is on the PATH")
    def test_restic_missing(self):
        (self.box.root / "bin/restic").unlink()
        self.assertOneMessage(self.guard(), "Backup non verificabile")

    def test_backup_snapshot_unreadable(self):
        for name, restic in {"restic fails": "echo wrong password >&2; exit 1", "no snapshot yet": "echo '[]'",
                             "no answer": "exit 0", "not json": "echo locked",
                             "no valid date": """echo '[{"time": "soon"}]'"""}.items():
            with self.subTest(name):
                self.box.stub("restic", f"#!/bin/bash\n{restic}\n")
                self.assertOneMessage(self.guard(), "Backup: non riesco a leggere l'ultimo snapshot")

    def test_a_dead_lock_does_not_hide_the_snapshots(self):
        (self.box.root / "dead-lock").touch()
        self.assertEqual(self.guard(), [])

    def test_bank_session_without_a_valid_date(self):
        for data in ({}, {"access": {"valid_until": "soon"}}, {"access": {"valid_until": "2030-01-01"}}, []):
            with self.subTest(data=data):
                self.session(data)
                self.assertOneMessage(self.guard(), "Consenso bancario non verificabile")

    # The last quiet value and the first alarming one: these limits are deliberate (AGENTS.md).

    def test_disk_threshold(self):
        self.assertEqual(self.guard(T_DISK="84"), [])
        self.assertOneMessage(self.guard(T_DISK="85"), "Disco al 85% (soglia 85%)")

    def test_available_memory_threshold(self):
        self.assertEqual(self.guard(T_MEM="251"), [])
        self.assertOneMessage(self.guard(T_MEM="250"), "Memoria disponibile 250 MB (soglia 250)")

    def test_gateway_memory_threshold_is_on_rss_anon(self):
        self.box.process(PID, 699)
        self.assertEqual(self.guard(), [])
        self.box.process(PID, 700)
        self.assertOneMessage(self.guard(), "Gateway a 700 MB (soglia 700)")

    def test_backup_age_threshold(self):
        self.assertEqual(self.guard(**snapshot_aged(26)), [])
        self.assertOneMessage(self.guard(**snapshot_aged(27)), "Backup fermo da 27h (soglia 26h)")

    def test_bank_consent_threshold(self):
        self.session({"access": {"valid_until": in_days(22)}})
        self.assertEqual(self.guard(), [])
        self.session({"access": {"valid_until": in_days(21)}})
        self.assertOneMessage(self.guard(), "Consenso bancario in scadenza tra 21 giorni")

    def test_google_token_age_does_not_matter(self):
        os.utime(self.box.hermes / "google_token.json", (0, 0))
        self.assertEqual(self.guard(), [])

    def test_google_check_fails(self):
        self.assertOneMessage(self.guard(GOOGLE_RC="1"), "Google")


if __name__ == "__main__":
    unittest.main()
