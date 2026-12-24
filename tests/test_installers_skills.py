"""A skill edited on the box is never overwritten silently."""

import shutil
import unittest

from installers.box import SKILLS, Box

SKILLS_OF = {"install-finance": ("finance", "intake"), "install-reminders": ("reminders", "voice-brief")}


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


if __name__ == "__main__":
    unittest.main()
