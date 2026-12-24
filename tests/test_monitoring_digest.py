"""health-digest.sh: a doctor that did not run is a failure, not good news."""

import unittest

from monitoring.sandbox import Sandbox, snapshot_aged

PID = 4242


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.box.host()
        self.box.stub("hermes", "#!/bin/bash\n")
        self.gateway(PID)
        self.box.process(PID, 590)
        self.box.write("etc/hermes-backup.env", "X=1\n")
        self.doctor("echo 'All clear (0 failures).'")
        self.script = self.box.script("health-digest.sh")

    def doctor(self, body: str) -> None:
        self.box.stub("doctor.sh", f"#!/bin/bash\n{body}\n", "opt/hermes-vps/scripts")

    def gateway(self, pid: int) -> None:
        # MemoryCurrent counts file cache as well: 5 GB here, so using it would raise an alarm.
        self.box.stub("systemctl", f'#!/bin/bash\ncase "$*" in *MainPID*) echo {pid} ;; '
                                   "*MemoryCurrent*) echo 5368709120 ;; "
                                   "*ActiveState*) echo active ;; "
                                   "'list-timers hermes-backup.timer '*) printf 'NEXT\nFri 2030-01-04 03:33:00 x\n' ;; "
                                   "'list-timers hermes-backup-check.timer '*) "
                                   "printf 'NEXT\nTue 2030-01-15 04:30:00 x\n' ;; esac\n")

    def digest(self, **env) -> list[str]:
        (self.box.root / "log/notify").unlink(missing_ok=True)
        self.box.run(self.script, **env)
        return self.box.log("notify").splitlines()

    def test_all_good(self):
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: ok")
        self.assertIn("doctor: tutto ok", lines)

    def test_a_dead_lock_does_not_hide_the_snapshots(self):
        (self.box.root / "dead-lock").touch()
        self.assertIn("backup: ultimo snapshot 0h fa", self.digest())

    def test_next_backup_and_next_full_check(self):
        lines = self.digest()
        self.assertIn("backup: prossimo giro Fri 2030-01-04 03:33:00", lines)
        self.assertIn("backup: prossima lettura completa Tue 2030-01-15 04:30:00", lines)

    def test_doctor_missing(self):
        (self.box.root / "opt/hermes-vps/scripts/doctor.sh").unlink()
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: 1 problemi")
        self.assertIn("doctor: non eseguito (codice 127)", lines)
        self.assertNotIn("doctor: tutto ok", lines)

    def test_doctor_stops_before_the_verdict(self):
        for rc in (0, 1, 2):
            with self.subTest(rc=rc):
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

    # The last quiet value and the first alarming one: these limits are deliberate (AGENTS.md).

    def assertThreshold(self, quiet: dict, alarm: dict, line: str, head: str) -> None:
        self.assertEqual(self.digest(**quiet)[0], "Salute Hermes: ok")
        lines = self.digest(**alarm)
        self.assertEqual(lines[0], f"Salute Hermes: {head}")
        self.assertIn(line, lines)

    def test_disk_threshold(self):
        self.assertThreshold({"T_DISK": "84"}, {"T_DISK": "85"},
                             "disco: 85% usato, 9G liberi", "1 problemi")

    def test_available_memory_threshold(self):
        self.assertThreshold({"T_MEM": "251"}, {"T_MEM": "250"},
                             "memoria: 250 MB disponibili", "ok, 1 avvisi")

    def test_backup_age_threshold(self):
        self.assertThreshold(snapshot_aged(36), snapshot_aged(37),
                             "backup: ultimo snapshot 37h fa, troppo vecchio", "1 problemi")

    def test_gateway_memory_threshold_is_on_rss_anon(self):
        self.box.process(PID, 699)
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: ok")
        self.assertIn("gateway: 699 MB", lines)
        self.box.process(PID, 700)
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: ok, 1 avvisi")
        self.assertIn("gateway: 700 MB", lines)

    def test_unreadable_gateway_memory_is_a_warning(self):
        self.gateway(0)
        lines = self.digest()
        self.assertEqual(lines[0], "Salute Hermes: ok, 1 avvisi")
        self.assertIn("gateway: non leggibile", lines)


if __name__ == "__main__":
    unittest.main()
