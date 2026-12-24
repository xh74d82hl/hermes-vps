"""A second bootstrap run keeps the firewall up and the admin's keys intact."""

import unittest

from installers.box import Box

NEW = "ssh-ed25519 AAAAnew adminx"
OLD = "ssh-ed25519 AAAAold laptop"


class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.box = Box(self)
        self.box.jail("bootstrap.sh")
        for d in ("/etc/sudoers.d", "/etc/sysctl.d", "/etc/fail2ban/jail.d", "/home/adminx/.ssh"):
            self.box.at(d).mkdir(parents=True)
        self.keys = self.box.at("/home/adminx/.ssh/authorized_keys")

    def bootstrap(self):
        # Root can rewrite this 0440 file on a second run; the user running the tests cannot.
        self.box.at("/etc/sudoers.d/90-adminx").unlink(missing_ok=True)
        done = self.box.run("bootstrap.sh")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_firewall_is_never_reset_and_ssh_is_allowed_first(self):
        self.bootstrap()
        self.assertEqual(self.box.calls("ufw"), [
            "ufw allow 22/tcp", "ufw default deny incoming", "ufw default allow outgoing", "ufw --force enable"])

    def test_key_is_added_on_its_own_line(self):
        for label, existing in {"none": None, "empty": "", "newline": f"{OLD}\n", "no newline": OLD}.items():
            with self.subTest(label):
                self.keys.unlink(missing_ok=True)
                if existing is not None:
                    self.keys.write_text(existing)
                self.bootstrap()
                self.assertEqual(self.keys.read_text(), f"{OLD}\n{NEW}\n" if existing else f"{NEW}\n")
                self.assertEqual(self.keys.stat().st_mode & 0o7777, 0o600)

    def test_fail2ban_jail_is_exactly_the_live_file(self):
        self.bootstrap()
        self.assertEqual(self.box.at("/etc/fail2ban/jail.d/sshd.local").read_text(),
                         "[sshd]\nenabled = true\nbackend = systemd\nmaxretry = 5\nbantime = 1h\n"
                         "banaction = iptables-multiport\n")

    def test_a_render_writes_what_a_real_run_leaves_and_nothing_else(self):
        self.bootstrap()
        rendered = Box(self)
        done = rendered.render("bootstrap")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(rendered.calls(), [])
        self.assertEqual({p: mode for p, (mode, _) in rendered.files().items()},
                         {"/etc/sudoers.d/90-adminx": 0o440, "/etc/sysctl.d/99-swappiness.conf": 0o644,
                          "/etc/fail2ban/jail.d/sshd.local": 0o644})
        self.assertEqual({p: f for p, f in self.box.files().items() if p.startswith("/etc/")}, rendered.files())

    def test_packages_left_out_by_no_install_recommends(self):
        self.bootstrap()
        packages = self.box.calls("apt-get install")[0].split()
        self.assertIn("logrotate", packages)

    def test_second_run_adds_nothing(self):
        self.keys.write_text(OLD)
        self.bootstrap()
        self.bootstrap()
        self.assertEqual(self.keys.read_text(), f"{OLD}\n{NEW}\n")


if __name__ == "__main__":
    unittest.main()
