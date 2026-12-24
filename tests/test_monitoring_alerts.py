"""alert-telegram.sh and notify.sh: a message that was not delivered is not "sent"."""

import subprocess
import time
import unittest

from monitoring.sandbox import Sandbox

UNIT = "demo.service"


class AlertTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.box.stub("journalctl", "#!/bin/bash\necho 'last journal line'\n")
        self.box.write("etc/hermes-alert.env", "ALERT_BOT_TOKEN=t\nALERT_CHAT_ID=1\n")
        self.script = self.box.script("alert-telegram.sh")
        self.stamp = self.box.root / "run" / f"hermes-alert.{UNIT}"

    def test_failed_send_does_not_silence_the_next_alert(self):
        failed = self.box.run(self.script, UNIT, CURL_RC="22")
        self.assertEqual(failed.returncode, 1)
        self.assertFalse(self.stamp.exists())

        retried = self.box.run(self.script, UNIT)
        self.assertEqual(retried.returncode, 0, retried.stderr)
        self.assertIn("alert sent", retried.stderr)

    def test_delivered_alert_is_deduplicated(self):
        self.assertEqual(self.box.run(self.script, UNIT).returncode, 0)
        again = self.box.run(self.script, UNIT)
        self.assertEqual(again.returncode, 0)
        self.assertIn("suppressed", again.stderr)
        self.assertEqual(self.box.log("curl").count("sendMessage"), 1)

    def test_repeat_window(self):
        # The gateway watch runs every five minutes: with the common window a lasting fault would
        # send an alert at every run.
        for unit, quiet in ((UNIT, 300), ("hermes-gateway-watch.service", 6 * 3600)):
            stamp = self.box.root / "run" / f"hermes-alert.{unit}"
            for age, sent in ((quiet - 60, 0), (quiet + 1, 1)):
                with self.subTest(unit=unit, age=age):
                    (self.box.root / "log/curl").unlink(missing_ok=True)
                    stamp.write_text(f"{int(time.time()) - age}\n")
                    self.assertEqual(self.box.run(self.script, unit).returncode, 0)
                    self.assertEqual(self.box.log("curl").count("sendMessage"), sent)

    def alerts(self, unit, *statuses, **env):
        """How many alerts leave for these failures in a row; systemd passes the exit status."""
        (self.box.root / "log/curl").unlink(missing_ok=True)
        for status in statuses:
            run = self.box.run(self.script, unit, MONITOR_EXIT_STATUS=status, **env)
            self.assertEqual(run.returncode, 0, run.stderr)
        return self.box.log("curl").count("sendMessage")

    def test_another_fault_of_the_gateway_watch_gets_through(self):
        watch = "hermes-gateway-watch.service"
        self.assertEqual(self.alerts(watch, "1", "1", "3"), 2)
        self.assertEqual(self.alerts(watch, *["1", "3"] * 4), 0)  # alternating is not news
        self.assertEqual(self.alerts(watch, "TERM"), 1)
        self.assertEqual(len(list((self.box.root / "run").glob("hermes-alert.*"))), 3)

    def test_other_units_have_one_window_whatever_the_fault(self):
        self.assertEqual(self.alerts(UNIT, "1", "3", "TERM"), 1)

    def test_a_stamp_in_the_future_silences_nothing(self):
        for unit in (UNIT, "hermes-gateway-watch.service"):
            with self.subTest(unit):
                self.alerts(unit, "1")
                for stamp in (self.box.root / "run").glob(f"hermes-alert.{unit}*"):
                    stamp.write_text(f"{int(time.time()) + 86400}\n")
                self.assertEqual(self.alerts(unit, "1"), 1)
                self.assertEqual(self.alerts(unit, "1"), 0)

    def test_send_is_retried(self):
        self.box.run(self.script, UNIT)
        self.assertIn("--retry 3 --retry-all-errors", self.box.log("curl"))


class NotifyTest(unittest.TestCase):
    def test_send_is_retried_and_failure_is_reported(self):
        box = Sandbox()
        self.addCleanup(box.close)
        box.write("home/hermes/.hermes/.env", "TELEGRAM_BOT_TOKEN=t\nTELEGRAM_HOME_CHANNEL=1\n")
        script = box.script("notify.sh")
        run = subprocess.run(["bash", str(script)], input="ciao", text=True, capture_output=True,
                             env={**box.env, "CURL_RC": "22"}, timeout=60)
        self.assertEqual(run.returncode, 22)
        self.assertIn("--retry 3 --retry-all-errors", box.log("curl"))


if __name__ == "__main__":
    unittest.main()
