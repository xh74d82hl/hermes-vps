"""brief-latest.sh and brief-speak.sh against a temp HERMES_HOME and fake audio tools."""

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
DAY = 24 * 3600


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "home"
        self.scratch = self.base / "scratch"
        self.scratch.mkdir()
        (self.home / "cron").mkdir(parents=True)
        self.env = dict(os.environ, HERMES_HOME=str(self.home), TMPDIR=str(self.scratch),
                        PATH=f"{self.base / 'bin'}:/usr/bin:/bin")
        self.env.pop("BRIEF_MAX_CHARS", None)

    def run_script(self, name, *args):
        return subprocess.run(["bash", str(SCRIPTS / name), *map(str, args)],
                              capture_output=True, text=True, env=self.env)

    def executable(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.replace("@BASE@", str(self.base)))
        path.chmod(0o755)

    def assertFails(self, proc, reason):
        self.assertEqual((proc.returncode, proc.stdout), (1, ""), proc.stderr)
        self.assertIn(reason, proc.stderr)


class Latest(Sandbox):
    def setUp(self):
        super().setUp()
        (self.home / "cron" / "jobs.json").write_text(
            json.dumps({"jobs": [{"id": "j1", "name": "morning-brief"}]}))
        self.out = self.home / "cron" / "output" / "j1"
        self.out.mkdir(parents=True)

    def brief(self, name, body, age=0):
        path = self.out / name
        path.write_text(body)
        when = time.time() - age
        os.utime(path, (when, when))

    def test_prints_the_brief_of_today(self):
        self.brief("old.md", "## Response\nieri\n", DAY)
        self.brief("new.md", "## Prompt\n## Response\nfinto\n## Response\n\nDue impegni.\nMEDIA:/x\nFine.\n")
        proc = self.run_script("brief-latest.sh")
        self.assertEqual((proc.returncode, proc.stdout), (0, "Due impegni.\nFine.\n"), proc.stderr)

    def test_refuses_an_old_brief(self):
        self.brief("old.md", "## Response\ndi ieri\n", DAY)
        self.assertFails(self.run_script("brief-latest.sh"), "not today")

    def test_no_brief_at_all_is_a_failure(self):
        self.assertFails(self.run_script("brief-latest.sh"), "not today")

    def test_failed_run_of_today_is_a_failure(self):
        self.brief("new.md", "## Prompt\nx\n## Error\nboom\n")
        self.assertFails(self.run_script("brief-latest.sh"), "no response")

    def test_empty_brief_is_silence_not_failure(self):
        for tail in ("\n\n", "\n", ""):
            self.brief("new.md", "## Prompt\nx\n## Response" + tail)
            proc = self.run_script("brief-latest.sh")
            self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)

    def test_long_brief_is_cut_and_still_succeeds(self):
        self.brief("new.md", "## Response\n" + "una riga abbastanza lunga da riempire il buffer\n" * 9000)
        proc = self.run_script("brief-latest.sh")
        self.assertEqual((proc.returncode, len(proc.stdout.splitlines())), (0, 60), proc.stderr)


if __name__ == "__main__":
    unittest.main()
