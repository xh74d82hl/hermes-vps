"""A oneshot unit without a start timeout can hang forever, and a hang never alerts."""

import unittest

from monitoring.sandbox import REPO


class StartTimeoutTest(unittest.TestCase):
    def test_every_job_has_a_start_timeout(self):
        units = sorted(p for p in (REPO / "systemd").glob("hermes-*.service")
                       if "@" not in p.name)
        self.assertGreaterEqual(len(units), 5)
        for unit in units:
            with self.subTest(unit=unit.name):
                self.assertRegex(unit.read_text(encoding="utf-8"), r"(?m)^TimeoutStartSec=\d+(m|min|h)$")


if __name__ == "__main__":
    unittest.main()
