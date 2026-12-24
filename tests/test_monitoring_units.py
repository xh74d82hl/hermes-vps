"""What every scheduled unit needs for its failure to be noticed."""

import re
import unittest

from monitoring.sandbox import REPO


class JobUnitsTest(unittest.TestCase):
    def setUp(self):
        self.units = {p.name: p.read_text(encoding="utf-8")
                      for p in sorted((REPO / "systemd").glob("hermes-*.service")) if "@" not in p.name}
        self.assertGreaterEqual(len(self.units), 7)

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

    def test_every_job_leaves_its_result_for_after_a_reboot(self):
        # doctor.sh reads it. The gateway watch needs none: it runs again five minutes later.
        self.units.pop("hermes-gateway-watch.service")
        lines = {name: re.findall(r"(?m)^ExecStopPost=(.*)$", text) for name, text in self.units.items()}
        self.assertEqual(set(map(tuple, lines.values())), {tuple(lines["hermes-backup.service"])}, lines)
        command, = lines["hermes-backup.service"]
        # As root, even where the job runs as the agent, and in a directory only root enters.
        self.assertTrue(command.startswith("+/bin/sh -c '"), command)
        self.assertIn("mkdir -pm 700 /var/lib/hermes-last-run ", command)

    def test_only_root_reads_what_a_job_remembers(self):
        for name in ("hermes-gateway-watch", "hermes-backup-check"):
            with self.subTest(name):
                text = self.units[f"{name}.service"]
                self.assertRegex(text, rf"(?m)^StateDirectory={name}$")
                self.assertRegex(text, r"(?m)^StateDirectoryMode=0700$")

    def test_the_agent_cannot_shape_or_starve_the_gateway_watch(self):
        # It runs the agent's login shell: a "<3>" at the start of a line would set its level.
        text = self.units["hermes-gateway-watch.service"]
        self.assertRegex(text, r"(?m)^SyslogLevelPrefix=no$")
        self.assertRegex(text, r"(?m)^MemoryMax=\d+M$")

    def test_no_backup_check_on_a_box_without_backups(self):
        conditions = [line.partition("=")[2] for line in self.units["hermes-backup-check.service"].splitlines()
                      if line.startswith("ConditionPathExists=")]
        self.assertEqual(len(conditions), 1)
        script = (REPO / "scripts/backup-check.sh").read_text(encoding="utf-8")
        self.assertIn(f'ENVF="{conditions[0]}"', script)


if __name__ == "__main__":
    unittest.main()
