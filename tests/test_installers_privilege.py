"""Root never writes through, or runs, something the agent owns."""

import os
import pty
import unittest

from installers.box import AGENT, HOME, Box

SHIM = f"{HOME}/.hermes/scripts/finance-insights.sh"


class PlantedSymlink(unittest.TestCase):
    def test_file_behind_the_link_is_untouched(self):
        box = Box(self)
        victim = box.dir / "victim"
        victim.write_text("root only\n")
        box.at(SHIM).parent.mkdir(parents=True)
        box.at(SHIM).symlink_to(victim)
        done = box.render("install-finance")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(victim.read_text(), "root only\n")
        self.assertFalse(box.at(SHIM).is_symlink())
        self.assertIn("finance-ledger insights", box.at(SHIM).read_text())

    def test_directory_behind_the_link_gets_no_file(self):
        for installer in ("install-finance", "install-reminders", "install-google"):
            rendered = Box(self)
            self.assertEqual(rendered.render(installer).returncode, 0)
            for path in (p for p in rendered.files() if p.startswith(HOME)):
                with self.subTest(path):
                    box = Box(self)
                    victim = box.dir / "victim.d"
                    victim.mkdir()
                    box.at(path).parent.mkdir(parents=True)
                    box.at(path).symlink_to(victim)
                    done = box.render(installer, FORCE="1")
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertEqual(list(victim.iterdir()), [])
                    self.assertFalse(box.at(path).is_symlink())


class Voice(unittest.TestCase):
    def setUp(self):
        self.box = Box(self)
        self.box.jail("scripts/install-voice.sh")
        for tool in ("python-3.14.9/bin/python3", "python-3.14.10/bin/python3", "uv-0.9.9/uv", "uv-0.10.1/uv"):
            self.box.script(self.box.at(f"{HOME}/.hermes/tools/{tool}"),
                            f'printf "%s\\n" "{tool} as ${{BOX_AS:-root}}: $*" >> "$BOX/calls"\n')
        self.done = self.box.run("scripts/install-voice.sh", BOX_SUDO_EXEC="1")
        self.assertEqual(self.done.returncode, 0, self.done.stderr)

    def test_agent_binaries_never_run_as_root(self):
        ran = self.box.calls("python-", "uv-")
        self.assertTrue(ran)
        self.assertEqual([l for l in ran if " as agent: " not in l], [])

    def test_smoke_test_files_are_written_by_the_agent(self):
        # The temp dir belongs to the agent, so root must not open files in it for writing.
        written = [l for l in self.box.calls("ffmpeg") if ".ogg" in l]
        self.assertEqual(len(written), 1)
        self.assertIn("ffmpeg as agent: ", written[0])

    def test_newest_version_wins_not_the_last_name(self):
        ran = "\n".join(self.box.calls("python-", "uv-"))
        self.assertIn("python-3.14.10/", ran)
        self.assertIn("uv-0.10.1/", ran)
        self.assertNotIn("python-3.14.9/bin/python3 as", ran)
        self.assertNotIn("uv-0.9.9/uv as", ran)


class HermesPython(unittest.TestCase):
    def test_the_hint_names_one_uv_the_newest(self):
        box = Box(self)
        for version in ("0.9.9", "0.10.1"):
            box.script(box.dir / f".hermes/tools/uv-{version}/uv", "")
        done = box.run("examples/hermes-python")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"with {box.dir}/.hermes/tools/uv-0.10.1/uv pip install", done.stderr)
        self.assertNotIn("uv-0.9.9", done.stderr)
        self.assertNotIn("*", done.stderr)


class VoiceWithoutHermes(unittest.TestCase):
    def test_says_what_is_missing(self):
        box = Box(self)
        box.jail("scripts/install-voice.sh")
        done = box.run("scripts/install-voice.sh")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("install Hermes first", done.stderr)


class HermesInstaller(unittest.TestCase):
    def test_without_a_terminal_it_stops_before_downloading(self):
        box = Box(self)
        done = box.run("scripts/install-hermes.sh")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("terminal", done.stderr)
        self.assertEqual(box.calls("curl", "sudo"), [])

    def test_with_a_terminal_it_runs_from_a_neutral_directory(self):
        box = Box(self)
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        os.write(master, b"\n")
        done = box.run("scripts/install-hermes.sh", stdin=slave)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("sudo less ", done.stdout)
        self.assertEqual(len(box.calls(f"sudo -u {AGENT} ")), 1)
        self.assertEqual((box.dir / "sudo_cwd").read_text(), "/\n")


if __name__ == "__main__":
    unittest.main()
