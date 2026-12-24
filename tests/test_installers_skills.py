"""A skill edited on the box is never overwritten silently."""

import os
import shutil
import unittest

from installers.box import SKILLS, Box

SKILLS_OF = {"install-finance": ("finance", "intake", "link-librarian"),
             "install-reminders": ("reminders", "voice-brief"), "install-google": ("google-workspace",)}
GOOGLE = f"{SKILLS}/google-workspace"


class SkillGuard(unittest.TestCase):
    def box(self, installer, installed):
        """A clone where every skill has an old and a current version, and `installed` on the box."""
        box = Box(self)
        for skill in SKILLS_OF[installer]:
            (box.clone / f"skills/{skill}/SKILL.md").write_text(f"{skill} v1\n")
        box.commit("v1")
        for skill in SKILLS_OF[installer]:
            (box.clone / f"skills/{skill}/SKILL.md").write_text(f"{skill} v2\n")
        box.commit("v2")
        for skill, text in installed.items():
            self.skill(box, skill).parent.mkdir(parents=True)
            self.skill(box, skill).write_text(text)
        return box

    @staticmethod
    def skill(box, name):
        return box.at(f"{SKILLS}/{name}/SKILL.md")

    def assert_updated(self, box, installer, done):
        self.assertEqual(done.returncode, 0, done.stderr)
        for skill in SKILLS_OF[installer]:
            self.assertEqual(self.skill(box, skill).read_text(), f"{skill} v2\n")

    def assert_refused(self, box, before, done, skill):
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(box.files(), before, "something was written before the refusal")
        self.assertIn(str(self.skill(box, skill)), done.stderr)
        self.assertIn("diff -u", done.stderr)

    def test_not_installed_yet(self):
        for installer in SKILLS_OF:
            with self.subTest(installer):
                box = self.box(installer, {})
                self.assert_updated(box, installer, box.render(installer))

    def test_same_as_the_repo(self):
        for installer, skills in SKILLS_OF.items():
            with self.subTest(installer):
                box = self.box(installer, {s: f"{s} v2\n" for s in skills})
                self.assert_updated(box, installer, box.render(installer))

    def test_earlier_repo_version_is_updated(self):
        for installer, skills in SKILLS_OF.items():
            with self.subTest(installer):
                box = self.box(installer, {s: f"{s} v1\n" for s in skills})
                self.assert_updated(box, installer, box.render(installer))

    def test_local_edit_stops_before_any_write(self):
        # Every skill in turn, so the last one is checked before the first is written.
        for installer, skills in SKILLS_OF.items():
            for edited in skills:
                with self.subTest(f"{installer} {edited}"):
                    box = self.box(installer, {s: f"{s} v1\n" for s in skills})
                    self.skill(box, edited).write_text(f"{edited} v1\nadded on the box\n")
                    before = box.files()
                    self.assert_refused(box, before, box.render(installer), edited)

    def test_force_overwrites_and_says_so(self):
        box = self.box("install-finance", {"finance": "edited on the box\n"})
        done = box.render("install-finance", FORCE="1")
        self.assert_updated(box, "install-finance", done)
        self.assertIn(str(self.skill(box, "finance")), done.stderr)

    def test_version_of_another_skill_is_an_edit(self):
        box = self.box("install-finance", {"finance": "intake v1\n"})
        self.assert_refused(box, box.files(), box.render("install-finance"), "finance")

    def test_version_merged_from_a_side_branch_is_known(self):
        box = self.box("install-finance", {"finance": "finance side\n"})
        path = box.clone / "skills/finance/SKILL.md"
        box.git("checkout", "-qb", "side")
        path.write_text("finance side\n")
        box.commit("side")
        box.git("checkout", "-q", "-")
        box.git("merge", "-q", "--no-ff", "-s", "ours", "-m", "merge", "side")
        self.assert_updated(box, "install-finance", box.render("install-finance"))

    def test_without_git_metadata_a_difference_is_an_edit(self):
        box = self.box("install-finance", {"finance": "finance v1\n"})
        shutil.rmtree(box.clone / ".git")
        done = box.render("install-finance")
        self.assert_refused(box, box.files(), done, "finance")
        self.assertIn("no usable git history", done.stderr)

    def test_without_git_metadata_an_identical_skill_is_fine(self):
        box = self.box("install-finance", {"finance": "finance v2\n"})
        shutil.rmtree(box.clone / ".git")
        self.assert_updated(box, "install-finance", box.render("install-finance"))


class GoogleSkill(unittest.TestCase):
    """The one skill made of several files: all are guarded, and nothing else there is touched."""

    def setUp(self):
        self.box = Box(self)
        self.box.commit("first")
        self.assertEqual(self.box.render("install-google").returncode, 0)

    def test_every_file_of_the_repo_is_installed(self):
        skill = self.box.clone / "skills/google-workspace"
        self.assertEqual({p.removeprefix(GOOGLE) for p in self.box.files()}, set(self.box.files(skill)))

    def test_an_edit_to_any_file_stops_before_any_write(self):
        for path in list(self.box.files()):
            with self.subTest(path):
                target = self.box.at(path)
                original = target.read_bytes()
                target.write_bytes(original + b"# added on the box\n")
                before = self.box.files()
                done = self.box.render("install-google")
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(self.box.files(), before)
                self.assertIn(f"edited on the box: {target}", done.stderr)
                target.write_bytes(original)

    def test_an_earlier_version_of_a_script_is_updated(self):
        new = self.box.clone / "skills/google-workspace/scripts/setup.py"
        new.write_text(new.read_text() + "# next version\n")
        self.box.commit("second")
        done = self.box.render("install-google")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.box.at(f"{GOOGLE}/scripts/setup.py").read_text().endswith("# next version\n"))

    def test_bytecode_in_the_clone_is_neither_checked_nor_installed(self):
        for tree in (self.box.clone / "skills/google-workspace", self.box.at(GOOGLE)):
            (tree / "scripts/__pycache__").mkdir()
            (tree / "scripts/__pycache__/setup.cpython-313.pyc").write_text(str(tree))
        before = self.box.files()
        done = self.box.render("install-google")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.box.files(), before)

    def test_personal_rules_backups_and_credentials_beside_it_stay_as_they_are(self):
        kept = [self.box.at(p) for p in (
            f"{GOOGLE}/references/personal.md",  # the owner's rules, never in the repo
            f"{GOOGLE}/SKILL.md.bak", f"{GOOGLE}/scripts/google_api.py.bak.1",
            f"{SKILLS}/../../google_token.json", f"{SKILLS}/../../google_client_secret.json")]
        for path in kept:
            path.write_text(path.name)
            path.chmod(0o600)
            os.utime(path, (1, 1))
        for force in ("", "1"):
            self.assertEqual(self.box.render("install-google", FORCE=force).returncode, 0)
        for path in kept:
            found = path.stat()
            self.assertEqual((path.read_text(), found.st_mode & 0o777, found.st_mtime), (path.name, 0o600, 1))

    def test_a_second_run_changes_nothing(self):
        before = self.box.files()
        self.assertEqual(self.box.render("install-google").returncode, 0)
        self.assertEqual(self.box.files(), before)

    def test_a_skill_missing_from_the_repo_is_not_a_pass(self):
        shutil.rmtree(self.box.clone / "skills/google-workspace")
        self.assertNotEqual(self.box.render("install-google").returncode, 0)


if __name__ == "__main__":
    unittest.main()
