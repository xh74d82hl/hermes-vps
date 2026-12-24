"""verify-deploy.sh notices any difference between the box and the repo, and only reads."""

import shutil
import unittest

from installers.box import HOME, SKILLS, TIMERS, UNITS, Box

SCRIPTS = f"{HOME}/.hermes/scripts"
MARKER = "written on the box"


class Verify(unittest.TestCase):
    def setUp(self):
        self.box = Box(self)
        self.box.install_all()

    def verify(self, *args, **env):
        return self.box.run("scripts/verify-deploy.sh", *args, VERIFY_ROOT=str(self.box.root), **env)

    def assert_drift(self, path, *args, **env):
        done = self.verify(*args, **env)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        lines = [l for l in done.stdout.splitlines() if "DRIFT" in l]
        self.assertEqual(len(lines), 1, done.stdout)
        self.assertTrue(lines[0].startswith(path + " "), lines[0])
        self.assertNotIn("no drift", done.stdout)
        return done, lines[0]

    def test_fresh_box_has_no_drift(self):
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines()[-1], "no drift")
        for path in self.box.files():
            self.assertRegex(done.stdout, rf"(?m)^{path} +ok$")

    def test_quiet_prints_only_the_verdict(self):
        done = self.verify("--quiet")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(done.stdout.splitlines()[1:], ["no drift"])

    def test_changed_content_of_any_file(self):
        paths = list(self.box.files())
        for path in paths:
            mode = self.box.at(path).stat().st_mode
            self.box.at(path).chmod(0o600)  # the sudoers file is read-only
            with self.box.at(path).open("a") as f:
                f.write(f"# {MARKER}\n")
            self.box.at(path).chmod(mode)
        done = self.verify()
        self.assertEqual(done.returncode, 1)
        for path in paths:
            self.assertRegex(done.stdout, rf"(?m)^{path} +DRIFT: content$")

    def test_changed_mode(self):
        for path, mode in ((f"{SCRIPTS}/finance-ledger.py", 0o775), ("/usr/local/sbin/hermes-backup", 0o755),
                           ("/usr/local/sbin/hermes-notify", 0o4700), ("/etc/sudoers.d/90-adminx", 0o644),
                           (f"{HOME}/.hermes/finance", 0o755), (f"{SCRIPTS}/reminders", 0o755),
                           (SCRIPTS, 0o777), (f"{UNITS}/hermes-backup.service.d", 0o775)):
            with self.subTest(path):
                target = self.box.at(path)
                original = target.stat().st_mode & 0o7777
                target.chmod(mode)
                _, line = self.assert_drift(path)
                self.assertIn(f"{mode:o} ", line)
                target.chmod(original)

    def test_changed_owner(self):
        for path in (f"{SKILLS}/finance/SKILL.md", f"{HOME}/.hermes/finance", f"{UNITS}/hermes-backup.service.d"):
            with self.subTest(path):
                _, line = self.assert_drift(path, BOX_FOREIGN=str(self.box.at(path)))
                self.assertIn("nobody:nogroup", line)

    def test_parents_keep_the_mode_of_the_box(self):
        for path, mode in ((HOME, 0o700), (f"{HOME}/.hermes", 0o700), (f"{HOME}/.local/bin", 0o775),
                           ("/etc/sudoers.d", 0o750)):
            self.box.at(path).chmod(mode)
        self.assertEqual(self.verify().returncode, 0)

    def test_the_owners_personal_rules_are_not_drift(self):
        self.box.at(f"{SKILLS}/google-workspace/references/personal.md").write_text(f"{MARKER}\n")
        done = self.verify()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("personal.md", done.stdout + done.stderr)

    def test_missing_directory(self):
        path = f"{SCRIPTS}/reminders"
        self.box.at(path).rmdir()
        _, line = self.assert_drift(path)
        self.assertIn("missing directory", line)

    def test_link_in_place_of_a_directory(self):
        # The files behind the link are identical, so nothing else would tell.
        for path in (SCRIPTS, f"{HOME}/.hermes/finance", f"{HOME}/.local", f"{HOME}/.hermes",
                     f"{UNITS}/hermes-backup.service.d"):
            with self.subTest(path):
                elsewhere = self.box.dir / "elsewhere"
                self.box.at(path).rename(elsewhere)
                self.box.at(path).symlink_to(elsewhere)
                _, line = self.assert_drift(path)
                self.assertIn("a link instead of a directory", line)
                self.box.at(path).unlink()
                elsewhere.rename(self.box.at(path))

    def test_masked_service(self):
        path = f"{UNITS}/hermes-guard.service"
        self.box.at(path).unlink()
        self.box.at(path).symlink_to("/dev/null")
        _, line = self.assert_drift(path)
        self.assertIn("a link", line)

    def test_bootstrap_files(self):
        jail = "/etc/fail2ban/jail.d/sshd.local"
        self.box.at(jail).write_text("[sshd]\nenabled = false\n")
        done, line = self.assert_drift(jail)
        self.assertIn("content", line)
        self.assertIn("bootstrap.sh", done.stderr)

    def test_a_box_that_is_not_hardened_yet(self):
        path = "/etc/ssh/sshd_config.d/00-hardening.conf"
        self.box.at(path).write_text("PermitRootLogin yes\n")
        done, line = self.assert_drift(path)
        self.assertIn("content", line)
        self.assertIn("harden-ssh.sh", done.stderr)
        self.box.at(path).unlink()
        _, line = self.assert_drift(path)
        self.assertIn("missing: SSH is not hardened yet, run scripts/harden-ssh.sh", line)

    def test_missing_file(self):
        path = f"{HOME}/.local/bin/hermes-python"
        self.box.at(path).unlink()
        _, line = self.assert_drift(path)
        self.assertIn("missing", line)

    def test_symlink_in_place_of_the_file(self):
        path = f"{SCRIPTS}/brief-speak.sh"
        copy = self.box.dir / "copy"
        copy.write_bytes(self.box.at(path).read_bytes())
        copy.chmod(0o755)
        self.box.at(path).unlink()
        self.box.at(path).symlink_to(copy)
        _, line = self.assert_drift(path)
        self.assertIn("a link instead of a file", line)
        copy.write_text(f"{MARKER}\n")  # not even counted: it is never opened
        done, _ = self.assert_drift(path)
        self.assertNotIn("lines differ", done.stdout)

    def test_agent_files_are_counted_never_shown(self):
        path = f"{SKILLS}/finance/SKILL.md"
        with self.box.at(path).open("a") as f:
            f.write(f"{MARKER}\n{MARKER}\n")
        done, _ = self.assert_drift(path)
        self.assertNotIn(MARKER, done.stdout + done.stderr)
        self.assertIn("2 lines differ", done.stdout)

    def test_root_files_get_a_short_diff_unless_quiet(self):
        path = f"{UNITS}/hermes-backup.service.d/onfailure.conf"
        with self.box.at(path).open("a") as f:
            f.write(f"# {MARKER}\n")
        done, _ = self.assert_drift(path)
        self.assertIn(f"+# {MARKER}", done.stdout)
        self.assertIn("drift detected", done.stderr)
        done, _ = self.assert_drift(path, "--quiet")
        self.assertNotIn(MARKER, done.stdout)
        self.assertIn("drift detected", done.stderr)

    def test_unexpected_drop_in(self):
        for unit in ("hermes-guard.service.d", "hermes-guard.timer.d", "hermes-backup.service.d"):
            with self.subTest(unit):
                path = f"{UNITS}/{unit}/override.conf"
                self.box.at(path).parent.mkdir(exist_ok=True)
                self.box.at(path).write_text("[Unit]\n")
                _, line = self.assert_drift(path)
                self.assertIn("unexpected", line)
                self.box.at(path).unlink()

    def test_drop_in_outside_etc(self):
        for where in ("/run/systemd/system", "/etc/systemd/system.control", "/run/systemd/system.control"):
            with self.subTest(where):
                path = f"{where}/hermes-guard.service.d/50-x.conf"
                self.box.at(path).parent.mkdir(parents=True)
                self.box.at(path).write_text("[Service]\n")
                _, line = self.assert_drift(path)
                self.assertIn("unexpected", line)
                shutil.rmtree(self.box.at(path).parent)

    def test_timer_not_enabled(self):
        for timer in TIMERS:
            for state in ("disabled", "enabled-runtime", "masked"):
                with self.subTest(f"{timer} {state}"):
                    (self.box.timers / timer).write_text(f"{state}\n")
                    _, line = self.assert_drift(timer)
                    self.assertIn(state, line)
                    (self.box.timers / timer).write_text("enabled\n")

    def test_installer_that_cannot_render_is_not_a_pass(self):
        (self.box.clone / "skills/finance/SKILL.md").unlink()
        done = self.verify()
        self.assertEqual(done.returncode, 1)
        self.assertIn("install-finance.sh", done.stdout)
        self.assertNotIn("no drift", done.stdout)

    def test_edited_skill_is_reported_not_refused(self):
        self.box.commit()
        path = f"{SKILLS}/intake/SKILL.md"
        self.box.at(path).write_text(f"{MARKER}\n")
        self.assert_drift(path)

    def test_only_reads(self):
        before, clone = self.box.files(), self.box.files(self.box.clone)
        (self.box.dir / "calls").unlink(missing_ok=True)
        self.verify()
        self.assertEqual(self.box.files(), before)
        self.assertEqual(self.box.files(self.box.clone), clone)
        self.assertEqual(list(self.box.tmp.iterdir()), [])
        self.assertEqual([c for c in self.box.calls() if not c.startswith("systemctl is-enabled ")], [])

    def test_wants_root_and_known_options(self):
        self.assertEqual(self.verify(BOX_UID="1000").returncode, 1)
        self.assertEqual(self.verify("--nonsense").returncode, 2)

    def test_help_is_only_the_header(self):
        done = self.verify("--help")
        self.assertEqual(done.returncode, 0)
        self.assertIn("--quiet", done.stdout)
        self.assertNotIn("set -", done.stdout)


if __name__ == "__main__":
    unittest.main()
