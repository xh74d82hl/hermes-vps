"""DESTDIR renders exactly the installed files and changes nothing else."""

import unittest

from installers.box import AGENT, HOME, SKILLS, UNITS, Box

SBIN, SCRIPTS = "/usr/local/sbin", f"{HOME}/.hermes/scripts"
GOOGLE = f"{SKILLS}/google-workspace"
EXPECTED = {
    "install-alerts": {
        f"{SBIN}/hermes-alert": 0o700,
        f"{UNITS}/hermes-alert@.service": 0o644,
        f"{UNITS}/hermes-backup.service.d/onfailure.conf": 0o644,
    },
    "install-ops": {
        **{f"{SBIN}/hermes-{n}": 0o700 for n in ("notify", "health-digest", "resource-guard", "restore-drill")},
        **{f"{UNITS}/hermes-{n}.{k}": 0o644 for n in ("health", "guard", "drill") for k in ("service", "timer")},
    },
    "install-reminders": {
        "/usr/local/bin/hermes-remind": 0o755,
        f"{HOME}/.local/bin/hermes-python": 0o755,
        f"{SCRIPTS}/hermes-remind.py": 0o755,
        f"{SCRIPTS}/brief-speak.sh": 0o755,
        f"{SCRIPTS}/brief-latest.sh": 0o755,
        f"{SKILLS}/reminders/SKILL.md": 0o644,
        f"{SKILLS}/voice-brief/SKILL.md": 0o644,
    },
    "install-finance": {
        "/usr/local/bin/finance-ledger": 0o755,
        f"{SCRIPTS}/finance-ledger.py": 0o755,
        f"{SCRIPTS}/finance-insights.sh": 0o755,
        f"{SKILLS}/finance/SKILL.md": 0o644,
        f"{SKILLS}/intake/SKILL.md": 0o644,
        f"{UNITS}/hermes-bank-sync.service": 0o644,
        f"{UNITS}/hermes-bank-sync.timer": 0o644,
    },
    "install-google": {
        f"{GOOGLE}/SKILL.md": 0o644,
        f"{GOOGLE}/references/daily-brief.md": 0o644,
        f"{GOOGLE}/references/gmail-search-syntax.md": 0o644,
        f"{GOOGLE}/references/oauth-publishing.md": 0o644,
        f"{GOOGLE}/scripts/_hermes_home.py": 0o644,
        f"{GOOGLE}/scripts/google_api.py": 0o644,
        f"{GOOGLE}/scripts/gws_bridge.py": 0o755,
        f"{GOOGLE}/scripts/setup.py": 0o644,
    },
}


class Destdir(unittest.TestCase):
    def test_renders_exactly_the_installed_files(self):
        for installer, expected in EXPECTED.items():
            with self.subTest(installer):
                box = Box(self)
                done = box.render(installer)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual({p: mode for p, (mode, _) in box.files().items()}, expected)

    def test_makes_no_system_change(self):
        # Paths outside DESTDIR are not writable here, so exit 0 also means none was written.
        for installer in EXPECTED:
            with self.subTest(installer):
                box = Box(self)
                before = box.files(box.clone)
                done = box.render(installer)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(box.calls(), [])
                self.assertEqual(list(box.tmp.iterdir()), [], "temp files left behind")
                self.assertEqual(box.files(box.clone), before)

    def test_agent_files_belong_to_the_agent(self):
        for installer in ("install-reminders", "install-finance", "install-google"):
            with self.subTest(installer):
                box = Box(self)
                self.assertEqual(box.render(installer).returncode, 0)
                owners = box.owners()
                for path in EXPECTED[installer]:
                    if path.startswith(HOME):
                        self.assertEqual(owners.get(str(box.at(path))), AGENT, path)

    def test_relative_destdir_stays_where_it_was_asked(self):
        for installer, expected in EXPECTED.items():
            with self.subTest(installer):
                box = Box(self)
                done = box.render(installer, DESTDIR="root")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(set(box.files()), set(expected))

    def test_still_wants_root(self):
        for installer in EXPECTED:
            with self.subTest(installer):
                box = Box(self)
                self.assertNotEqual(box.render(installer, BOX_UID="1000").returncode, 0)
                self.assertEqual(box.files(), {})


class WithoutDestdir(unittest.TestCase):
    """The real path, with every absolute path of the script pointed at the fake root."""

    def install(self, installer, **env):
        box = Box(self)
        box.jail(f"scripts/{installer}.sh")
        for d in ("/usr/local/bin", "/usr/local/sbin", UNITS, f"{HOME}/.hermes"):
            box.at(d).mkdir(parents=True)
        done = box.run(f"scripts/{installer}.sh", **env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return box, done

    def test_installs_the_files_and_enables_the_timers(self):
        timers = {
            "install-alerts": None,
            "install-ops": "systemctl enable --now hermes-health.timer hermes-guard.timer hermes-drill.timer",
            "install-reminders": None,
            "install-finance": "systemctl enable --now hermes-bank-sync.timer",
            "install-google": None,
        }
        for installer, enable in timers.items():
            with self.subTest(installer):
                box, _ = self.install(installer)
                credentials = {"/etc/hermes-alert.env": 0o600} if installer == "install-alerts" else {}
                self.assertEqual({p: mode for p, (mode, _) in box.files().items()},
                                 {**EXPECTED[installer], **credentials})
                self.assertEqual("systemctl daemon-reload" in box.calls(),
                                 installer not in ("install-reminders", "install-google"))
                if enable:
                    self.assertIn(enable, box.calls())

    def test_hints_name_units_that_exist(self):
        _, done = self.install("install-ops")
        for line in done.stdout.splitlines():
            if "systemctl start" in line:
                unit = line.split("systemctl start ")[1].split()[0]
                self.assertTrue((Box(self).clone / "systemd" / unit).exists(), unit)

    def test_alert_hint_does_not_offer_an_unexpanded_specifier(self):
        _, done = self.install("install-alerts")
        self.assertNotIn("systemd-run", done.stdout)
        self.assertIn("SETUP.md section 11", done.stdout)

    def test_reminders_use_hermes_python_when_it_works(self):
        box, _ = self.install("install-reminders")
        self.assertIn(f"{HOME}/.local/bin/hermes-python", box.at("/usr/local/bin/hermes-remind").read_text())

    def test_reminders_still_work_without_the_google_venv(self):
        box, done = self.install("install-reminders", BOX_SUDO_FAILS="1")
        self.assertIn("/usr/bin/env python3", box.at("/usr/local/bin/hermes-remind").read_text())
        self.assertIn("WARN", done.stderr)


if __name__ == "__main__":
    unittest.main()
