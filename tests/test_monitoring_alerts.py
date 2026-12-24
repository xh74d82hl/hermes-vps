"""alert-telegram.sh and notify.sh: a message that was not delivered is not "sent"."""

import re
import subprocess
import time
import unittest

from monitoring.sandbox import REPO, Sandbox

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

    # --- systemd starts it again until the alert has left, and keeps RUNTIME_DIRECTORY meanwhile

    def attempt(self, unit, delivered, status="1", line="the cause", tries="kept"):
        """One start by systemd. Returns the text it tried to send, or "" when it sent nothing."""
        kept = self.box.root / "run" / tries
        kept.mkdir(exist_ok=True)
        (self.box.root / "log/curl").unlink(missing_ok=True)
        self.box.stub("journalctl", f"#!/bin/bash\necho '{line}'\n")
        run = self.box.run(self.script, unit, CURL_RC="0" if delivered else "22",
                           MONITOR_EXIT_STATUS=status, RUNTIME_DIRECTORY=str(kept))
        self.assertEqual(run.returncode, 0 if delivered else 1, run.stderr)
        return self.box.log("curl")

    def test_a_late_alert_is_the_first_one_word_for_word(self):
        self.box.stub("date", '#!/bin/bash\ncase "$1" in +%s) exec /usr/bin/date "$@" ;; '
                              '*) cat "$ROOT/clock" ;; esac\n')
        clock = self.box.write("clock", "24/12 03:31\n")
        first = self.attempt(UNIT, delivered=False)
        self.assertIn(f"{UNIT} failed on ", first)
        self.assertIn("24/12 03:31", first)
        clock.write_text("24/12 09:00\n")
        for delivered in (False, True):  # meanwhile the unit has run again, and said something else
            self.assertEqual(self.attempt(UNIT, delivered, status="", line="all is well"), first)

    def test_a_late_alert_silences_its_own_fault_only(self):
        watch = "hermes-gateway-watch.service"
        self.attempt(watch, delivered=False, status="4")
        self.assertIn("the cause", self.attempt(watch, delivered=True, status="5", line="another"))
        self.assertEqual(self.attempt(watch, delivered=True, status="4", tries="later"), "")
        self.assertIn("another", self.attempt(watch, delivered=True, status="5", line="another", tries="even-later"))

    def test_a_suppressed_alert_keeps_nothing_to_send(self):
        self.attempt(UNIT, delivered=True)
        self.assertEqual(self.attempt(UNIT, delivered=True, tries="later"), "")
        self.assertEqual(list((self.box.root / "run/later").iterdir()), [])

    def test_without_credentials_another_try_is_useless(self):
        path = next((self.box.root / "etc").glob("hermes-alert*"))
        unit = (REPO / "systemd/hermes-alert@.service").read_text(encoding="utf-8")
        useless = int(re.search(r"(?m)^RestartPreventExitStatus=(\d+)$", unit).group(1))
        for text in ("ALERT_CHAT_ID=1\n", "ALERT_BOT_TOKEN=t\n", None):
            with self.subTest(text):
                path.write_text(text) if text else path.unlink()
                run = self.box.run(self.script, UNIT)
                self.assertEqual(run.returncode, useless)
                self.assertIn("hermes-alert", run.stderr)
        self.assertNotEqual(useless, 1)  # not delivered: that one is worth another try

    def test_the_unit_never_gives_up_an_alert_that_can_still_leave(self):
        unit = (REPO / "systemd/hermes-alert@.service").read_text(encoding="utf-8")
        # Starts that come from OnFailure count too: a limit would refuse the next alerts.
        before_service, service = unit.split("[Service]")
        self.assertIn("\nStartLimitIntervalSec=0\n", before_service)
        for line in ("Restart=on-failure", "RestartSec=1min", "RestartMaxDelaySec=1h", "RestartSteps=6",
                     "RuntimeDirectory=hermes-alert-%i", "RuntimeDirectoryPreserve=restart",
                     "RuntimeDirectoryMode=0700"):
            self.assertIn(f"\n{line}\n", service)
        self.assertRegex(service, r"(?m)^TimeoutStartSec=\d+min$")  # a hang is no failure, so no other try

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
