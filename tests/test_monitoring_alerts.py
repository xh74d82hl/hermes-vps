"""alert-telegram.sh and notify.sh: a message that was not delivered is not "sent"."""

import subprocess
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
