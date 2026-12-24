"""What every scheduled unit needs for its failure to be noticed."""

import unittest

from monitoring.sandbox import REPO


class JobUnitsTest(unittest.TestCase):
    def setUp(self):
        self.units = {p.name: p.read_text(encoding="utf-8")
                      for p in sorted((REPO / "systemd").glob("hermes-*.service")) if "@" not in p.name}
        self.assertGreaterEqual(len(self.units), 6)

    def test_every_job_has_a_start_timeout(self):
        # A oneshot unit without one can hang forever, and a hang never alerts.
        for name, text in self.units.items():
            with self.subTest(unit=name):
                self.assertRegex(text, r"(?m)^TimeoutStartSec=\d+(m|min|h)$")

    def test_every_job_alerts_when_it_fails(self):
        self.units.pop("hermes-backup.service")  # its hook is a drop-in, written by install-alerts.sh
        for name, text in self.units.items():
            with self.subTest(unit=name):
                self.assertRegex(text, r"(?m)^OnFailure=hermes-alert@%n\.service$")

    def test_only_root_reads_what_the_gateway_watch_remembers(self):
        text = self.units["hermes-gateway-watch.service"]
        self.assertRegex(text, r"(?m)^StateDirectory=hermes-gateway-watch$")
        self.assertRegex(text, r"(?m)^StateDirectoryMode=0700$")


if __name__ == "__main__":
    unittest.main()
