"""health-digest.sh: a doctor that did not run is a failure, not good news."""

import datetime
import json
import os
import unittest

from monitoring.sandbox import Sandbox


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.box.stub("restic", f"#!/bin/bash\necho '{json.dumps([{'time': now}])}'\n")
        self.box.stub("df", "#!/bin/bash\nprintf 'h\\n/dev/x 1 1 9G 10%% /\\n'\n")
        self.box.stub("free", "#!/bin/bash\necho 'Mem: 1 1 1 1 1 4000'\n")
        self.box.stub("hermes", "#!/bin/bash\n")
        self.gateway(os.getpid())
        self.box.write("etc/hermes-backup.env", "X=1\n")
        self.doctor("echo 'All clear (0 failures).'")
        self.script = self.box.script("health-digest.sh")

    def doctor(self, body: str) -> None:
        self.box.stub("doctor.sh", f"#!/bin/bash\n{body}\n", "opt/hermes-vps/scripts")

    def gateway(self, pid: int) -> None:
        self.box.stub("systemctl", f'#!/bin/bash\ncase "$*" in *MainPID*) echo {pid} ;; '
                                   "*ActiveState*) echo active ;; esac\n")

    def digest(self) -> list[str]:
        self.box.run(self.script)
        return self.box.log("notify").splitlines()

    def test_all_good(self):
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: ok")
        self.assertIn("doctor: tutto ok", lines)

    def test_doctor_missing(self):
        (self.box.root / "opt/hermes-vps/scripts/doctor.sh").unlink()
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: 1 problemi")
        self.assertIn("doctor: non eseguito (codice 127)", lines)
        self.assertNotIn("doctor: tutto ok", lines)

    def test_doctor_stops_before_the_verdict(self):
        for rc in (0, 1, 2):
            with self.subTest(rc=rc):
                (self.box.root / "log/notify").unlink(missing_ok=True)
                self.doctor(f"echo '  OK    swap active'\nexit {rc}")
                lines = self.digest()
                self.assertEqual(lines[0], "Salute Hermes: 1 problemi")
                self.assertIn(f"doctor: non eseguito (codice {rc})", lines)

    def test_partial_doctor_keeps_the_lines_it_printed(self):
        self.doctor("echo '  FAIL  no swap'\nexit 2")
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: 2 problemi")
        self.assertIn("    FAIL  no swap", lines)

    def test_doctor_findings_are_forwarded(self):
        self.doctor("echo '  FAIL  no swap'\necho '  WARN  reboot'\n"
                    "echo '1 check(s) FAILED.'\nexit 1")
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: 1 problemi, 1 avvisi")
        self.assertFalse([line for line in lines if "non eseguito" in line])

    def test_unreadable_gateway_memory_is_a_warning(self):
        self.gateway(0)
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: ok, 1 avvisi")
        self.assertIn("gateway: non leggibile", lines)


if __name__ == "__main__":
    unittest.main()
