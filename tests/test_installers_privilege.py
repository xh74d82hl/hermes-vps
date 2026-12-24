"""Root never writes through, or runs, something the agent owns."""

import os
import pty
import unittest

from installers.box import AGENT, HOME, SKILLS, UNITS, Box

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


class PlantedParent(unittest.TestCase):
    """The verifier's reproduction (parent_link.py): a link where a directory should be."""

    CASES = [("install-finance", ".hermes/scripts"), ("install-reminders", ".hermes/scripts"),
             ("install-finance", ".hermes/finance"), ("install-reminders", ".hermes/scripts/reminders"),
             ("install-reminders", ".hermes/skills/productivity/reminders"), ("install-reminders", ".local/bin"),
             ("install-reminders", ".local"), ("install-finance", ".hermes/skills"),
             ("install-finance", ".hermes"), ("install-google", ".hermes/skills/productivity"),
             ("install-google", ".hermes/skills/productivity/google-workspace/scripts")]

    def attack(self, installer, parent, run):
        box = Box(self)
        victim = box.dir / "etc-cron.d"
        victim.mkdir(mode=0o750)
        link = box.at(f"{HOME}/{parent}")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(victim)
        done = run(box, installer)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"{link} is a link", done.stderr)
        self.assertEqual(list(victim.iterdir()), [])
        self.assertEqual(victim.stat().st_mode & 0o7777, 0o750)

    def test_a_render_stops(self):
        for installer, parent in self.CASES:
            with self.subTest(f"{installer} {parent}"):
                self.attack(installer, parent, lambda box, i: box.render(i, FORCE="1"))

    def test_a_real_run_stops(self):
        def real(box, installer):
            box.jail(f"scripts/{installer}.sh")
            box.at("/usr/local/bin").mkdir(parents=True)
            box.at(UNITS).mkdir(parents=True)
            return box.run(f"scripts/{installer}.sh", FORCE="1")

        for installer, parent in self.CASES:
            with self.subTest(f"{installer} {parent}"):
                self.attack(installer, parent, real)


class PlantedRead(unittest.TestCase):
    def test_a_link_is_an_edit_and_its_target_is_never_shown(self):
        box = Box(self)
        box.commit()
        secret = box.dir / "shadow"
        secret.write_text("root only secret\n")
        planted = box.at(f"{SKILLS}/finance/SKILL.md")
        planted.parent.mkdir(parents=True)
        planted.symlink_to(secret)
        done = box.render("install-finance")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"edited on the box: {planted}", done.stderr)
        self.assertNotIn("root only secret", done.stdout + done.stderr)

    def test_a_pipe_does_not_hang_the_installer(self):
        box = Box(self)
        box.commit()
        planted = box.at(f"{SKILLS}/finance/SKILL.md")
        planted.parent.mkdir(parents=True)
        os.mkfifo(planted)
        self.assertNotEqual(box.render("install-finance").returncode, 0)  # Box.run times out at 60 s

    def test_the_diff_hint_reads_as_the_agent(self):
        box = Box(self)
        planted = box.at(f"{SKILLS}/finance/SKILL.md")
        planted.parent.mkdir(parents=True)
        planted.write_text("mine\n")
        self.assertIn(f"sudo -u {AGENT} cat {planted} | diff -u ", box.render("install-finance").stderr)


class Tectonic(unittest.TestCase):
    def install(self, prepare=lambda box: None):
        box = Box(self)
        box.jail("scripts/install-tectonic.sh")
        box.script(box.bin / "jq", "cat >/dev/null; echo https://example.invalid/tectonic.tar.gz\n")
        box.script(box.bin / "tar", 'echo binary > "${@: -1}/tectonic"\n')
        box.at(HOME).mkdir(parents=True)
        prepare(box)
        return box, box.run("scripts/install-tectonic.sh")

    def test_the_agent_installs_it(self):
        box, done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual({p: mode for p, (mode, _) in box.files().items()}, {f"{HOME}/.local/bin/tectonic": 0o755})
        self.assertEqual(len(box.calls(f"sudo -u {AGENT} ")), 1)

    def test_a_planted_parent_stops_it(self):
        def plant(box):
            (box.dir / "victim").mkdir()
            box.at(f"{HOME}/.local").symlink_to(box.dir / "victim")

        box, done = self.install(plant)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is a link", done.stderr)
        self.assertEqual(list((box.dir / "victim").iterdir()), [])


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

    def test_the_temp_dir_is_created_and_removed_by_the_agent(self):
        as_agent = f"sudo -u {AGENT} env HOME={self.box.root}{HOME} "
        self.assertEqual(len(self.box.calls(as_agent + "mktemp -d")), 1)
        self.assertEqual(len(self.box.calls(as_agent + "rm -rf ")), 1)
        self.assertEqual(self.box.calls("chown"), [])
        self.assertEqual(list(self.box.tmp.iterdir()), [])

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
