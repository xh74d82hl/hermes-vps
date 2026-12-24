"""harden-ssh.sh: a configuration sshd refuses never goes live, or the next restart locks everyone out."""

import unittest

from installers.box import Box

CONF = "/etc/ssh/sshd_config.d/00-hardening.conf"
MAIN = "# the system's own\nInclude /etc/ssh/sshd_config.d/*.conf\nUsePAM yes\n"
# As the real one: -t checks the file given with -f, or the live configuration.
SSHD = '''printf 'sshd %s\\n' "$*" >> "$BOX/calls"
[ "$1 $2" = "-t -f" ] || exit 9
cat "$3" > "$BOX/tested"
[ -z "${BOX_SSHD_REFUSES:-}" ] || { echo "Bad configuration option" >&2; exit 255; }
'''


class Harden(unittest.TestCase):
    def setUp(self):
        self.box = Box(self)
        self.box.jail("scripts/harden-ssh.sh")
        self.box.script(self.box.bin / "sshd", SSHD)
        self.box.at(CONF).parent.mkdir(parents=True)
        self.box.at("/etc/ssh/sshd_config").write_text(MAIN)
        self.keys = self.box.at("/home/adminx/.ssh/authorized_keys")
        self.keys.parent.mkdir(parents=True)
        self.keys.write_text("ssh-ed25519 AAAAnew adminx\n")

    def harden(self, **env):
        return self.box.run("scripts/harden-ssh.sh", **env)

    def test_the_whole_configuration_is_tested_then_goes_live(self):
        done = self.harden()
        self.assertEqual(done.returncode, 0, done.stderr)
        text = self.box.at(CONF).read_text()
        for line in ("PermitRootLogin no", "PasswordAuthentication no", "AllowUsers adminx"):
            self.assertIn(f"{line}\n", text)
        self.assertEqual(self.box.at(CONF).stat().st_mode & 0o7777, 0o644)
        # sshd keeps the first value it reads, and this file is the first it includes
        self.assertEqual((self.box.dir / "tested").read_text(), text + MAIN)
        calls = [call.split()[0:2] for call in self.box.calls("sshd", "systemctl")]
        self.assertEqual(calls, [["sshd", "-t"], ["systemctl", "reload"]])
        self.assertEqual(list(self.box.tmp.iterdir()), [])

    def test_a_refused_configuration_changes_nothing(self):
        for before in (None, "PermitRootLogin no\n"):
            with self.subTest(before):
                if before:
                    self.box.at(CONF).write_text(before)
                files = self.box.files()
                done = self.harden(BOX_SSHD_REFUSES="1")
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("Nothing was changed", done.stderr)
                self.assertEqual(self.box.files(), files)
                self.assertEqual(self.box.calls("systemctl"), [])
                self.assertEqual(list(self.box.tmp.iterdir()), [])

    def test_without_a_key_for_the_admin_it_refuses(self):
        self.keys.write_text("")
        self.assertNotEqual(self.harden().returncode, 0)
        self.assertFalse(self.box.at(CONF).exists())

    def test_a_render_is_the_same_file_and_nothing_else(self):
        self.harden()
        rendered = Box(self)
        done = rendered.render("harden-ssh")  # no sshd, and no key, in this one
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(rendered.calls(), [])
        self.assertEqual(rendered.files(), {CONF: self.box.files()[CONF]})


if __name__ == "__main__":
    unittest.main()
