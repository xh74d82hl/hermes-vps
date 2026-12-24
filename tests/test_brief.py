"""brief-latest.sh and brief-speak.sh against a temp HERMES_HOME and fake audio tools."""

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
DAY = 24 * 3600

# Stands in for the gateway's python: `-c` is the import probe, `-m edge_tts` the synthesis.
FAKE_PYTHON = '''#!/bin/bash
echo "@NAME@ $*" >> "@BASE@/calls"
if [ "$1" = -c ]; then [ ! -e "@BASE@/HANG-@NAME@" ] || exec sleep 9; exit @PROBE@; fi
[ ! -e "@BASE@/HANG-edge-tts" ] || exec sleep 9
while [ $# -gt 0 ]; do
  case "$1" in
    --file) cp "$2" "@BASE@/spoken"; stat -c %a "$2" > "@BASE@/text-mode" ;;
    --write-media) echo mp3 > "$2" ;;
  esac
  shift
done
if [ -e "@BASE@/TTS_FAIL" ]; then echo "Traceback" >&2; echo "NoAudioReceived: no audio" >&2; exit 1; fi
'''
FAKE_FFMPEG = '#!/bin/bash\n[ ! -e "@BASE@/HANG-ffmpeg" ] || exec sleep 9\nfor last; do :; done\n[ -e "@BASE@/EMPTY" ] || echo ogg > "$last"\n'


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

    def test_jobs_that_cannot_be_read_are_a_failure(self):
        self.brief("new.md", "## Response\nDue impegni.\n")
        jobs = self.home / "cron" / "jobs.json"
        for content in (None, "", "{", "null", '{"jobs": null}', '{"jobs": ["x"]}'):
            with self.subTest(content):
                jobs.unlink() if content is None else jobs.write_text(content)
                self.assertFails(self.run_script("brief-latest.sh"), f"cannot read {jobs}")

    def test_no_morning_brief_among_the_jobs_is_a_failure(self):
        for jobs in ([], [{"id": "j1", "name": "brief-voice"}], [{"name": "morning-brief"}]):
            for content in (jobs, {"jobs": jobs}):
                with self.subTest(content):
                    (self.home / "cron" / "jobs.json").write_text(json.dumps(content))
                    self.assertFails(self.run_script("brief-latest.sh"), "no job called morning-brief")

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


class Speak(Sandbox):
    def setUp(self):
        super().setUp()
        self.executable(self.base / "bin" / "ffmpeg", FAKE_FFMPEG)
        self.text = self.base / "voice.txt"

    def interpreter(self, version, works=True):
        self.executable(self.home / "tools" / f"python-{version}" / "bin" / "python3",
                        FAKE_PYTHON.replace("@NAME@", version).replace("@PROBE@", "0" if works else "1"))

    def speak(self, text="Ciao."):
        self.text.write_text(text)
        proc = self.run_script("brief-speak.sh", self.text)
        if proc.stdout.startswith("MEDIA:"):
            self.audio = Path(proc.stdout.strip()[len("MEDIA:"):])
            self.addCleanup(self.audio.unlink, missing_ok=True)
        return proc

    def spoken(self, text):
        proc = self.speak(text)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return (self.base / "spoken").read_text().strip()

    def test_audio_and_text_stay_private(self):
        self.interpreter("3.14.9+1")
        proc = self.speak("Il dentista alle nove.")
        self.assertRegex(proc.stdout, r"^MEDIA:/tmp/\S+\.ogg\n$")
        self.assertEqual(self.audio.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.base / "text-mode").read_text().strip(), "600")
        self.assertNotIn("dentista", (self.base / "calls").read_text())  # argv is world-readable
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_two_runs_in_one_minute_do_not_share_the_audio(self):
        self.interpreter("3.14.9+1")
        self.assertNotEqual(self.speak().stdout, self.speak().stdout)

    def test_newest_interpreter_that_works_wins(self):
        self.interpreter("3.14.9+1")
        self.interpreter("3.14.10+1")
        self.interpreter("3.15.0+1", works=False)
        self.speak()
        self.assertTrue((self.base / "calls").read_text().splitlines()[-1].startswith("3.14.10+1 -m edge_tts"))

    def test_no_interpreter_says_what_to_do(self):
        self.assertFails(self.speak(), "install-voice.sh")
        self.interpreter("3.15.0+1", works=False)
        self.assertFails(self.speak(), "install-voice.sh")

    def test_failed_synthesis_says_why_and_cleans_up(self):
        self.interpreter("3.14.9+1")
        (self.base / "TTS_FAIL").touch()
        self.assertFails(self.speak(), "NoAudioReceived")
        self.assertEqual(list(self.scratch.iterdir()), [])

    def impatient(self):
        """The real `timeout`, with every limit cut to one second. Notes what was asked."""
        self.executable(self.base / "bin" / "timeout", f'''#!/bin/bash
echo "$1 $2 $3" >> "@BASE@/limits"
shift 3
exec {shutil.which("timeout")} 1 "$@"
''')

    def test_a_tool_that_hangs_is_a_failure_that_says_so(self):
        self.interpreter("3.14.9+1")
        self.impatient()
        for what in ("edge-tts", "ffmpeg"):
            with self.subTest(what):
                (self.base / f"HANG-{what}").touch()
                began = time.monotonic()
                self.assertFails(self.speak(), f"{what} gave no answer in 60 s")
                self.assertLess(time.monotonic() - began, 7)
                self.assertEqual(list(self.scratch.iterdir()), [])
                (self.base / f"HANG-{what}").unlink()
        self.assertEqual(set((self.base / "limits").read_text().splitlines()), {"-k 5 20", "-k 5 60"})

    def test_an_interpreter_that_hangs_is_skipped(self):
        self.interpreter("3.14.9+1")
        self.interpreter("3.15.0+1")
        (self.base / "HANG-3.15.0+1").touch()
        self.impatient()
        self.assertEqual(self.speak().returncode, 0)
        self.assertIn("3.14.9+1 -m edge_tts", (self.base / "calls").read_text())

    def test_missing_audio_or_text_is_a_failure(self):
        self.interpreter("3.14.9+1")
        (self.base / "EMPTY").touch()
        self.assertFails(self.speak(), "ffmpeg")
        self.assertFails(self.run_script("brief-speak.sh", self.base / "nope.txt"), "nope.txt")

    def test_stale_text_is_refused(self):
        self.interpreter("3.14.9+1")
        self.text.write_text("Ciao.")
        os.utime(self.text, (time.time() - DAY,) * 2)
        self.assertFails(self.run_script("brief-speak.sh", self.text), "not today")

    def test_amounts_become_words(self):
        self.interpreter("3.14.9+1")
        for written, said in (
            ("€ 1.234,56", "1234 euro e 56 centesimi"),
            ("1.234,56 €", "1234 euro e 56 centesimi"),
            ("€ 1.234.567", "1234567 euro"),
            ("12,50 €", "12 euro e 50 centesimi"),
            ("€22.50", "22 euro e 50 centesimi"),
            ("€ 22", "22 euro"),
            ("22€", "22 euro"),
            ("€ 12,00", "12 euro"),
            ("€ 3,05", "3 euro e 5 centesimi"),
            ("€ 12 € 15", "12 euro 15 euro"),
            ("alle 09:30 € 15", "alle 9 e 30 15 euro"),
            ("€ 1,759", "€ 1,759"),  # a fuel price: better unread than read wrong
        ):
            with self.subTest(written):
                self.assertEqual(self.spoken(f"Paghi {written}."), f"Paghi {said}.")


if __name__ == "__main__":
    unittest.main()
