"""The /sleep skill: its texts for Claude Code and mcode, the mcode installer, and the project extra steps."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT, Isolated

from aia import cli_steps

SKILL = os.path.join(ROOT, "skills", "sleep", "SKILL.md")
MCODESKILL = os.path.join(ROOT, "mcode", "skills", "sleep", "SKILL.md")


class Texts(unittest.TestCase):
    def read(self, p):
        with open(p, encoding="utf-8") as f:
            return f.read()

    def test_both_texts_carry_the_skill_frontmatter(self):
        for p in (SKILL, MCODESKILL):
            text = self.read(p)
            self.assertTrue(text.startswith("---\nname: sleep\ndescription: "), p)
            self.assertIn("work home", text, p)
            self.assertIn("memory", text, p)

    def test_the_rules_of_the_sleep_are_in_the_skill(self):
        for p in (SKILL, MCODESKILL):
            text = self.read(p)
            for needed in ("aia home show", "context.md", "rewrite it in place", "left in doubt",
                           "CLAUDE.md", "AGENTS.md", "aia steps sleep", "## Sleep <YYYY-MM-DD HH:MM>",
                           "End the turn", "Secrets", "Sort by class", "no size limits, by importance",
                           "leaves `focus.md` (A) and `context.md` (B)", "(C —", "(D —",
                           "Never keep secrets in the home", "confirms the copy by comparing hashes",
                           "`mv`, not `rm`", "pointer line"):
                self.assertIn(needed, text, "%s lacks %r" % (p, needed))

    def test_the_mcode_text_points_at_the_plain_aia_on_path(self):
        self.assertIn("`aia` is on `PATH`", self.read(MCODESKILL))


class McodeInstaller(unittest.TestCase):
    def test_sleep_is_installed_as_a_link_like_the_other_mcode_skills(self):
        dst = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dst, True)
        env = dict(os.environ, AIA_MCODE_SKILLS_DIR=dst)
        r = subprocess.run([os.path.join(ROOT, "bin", "aia-mcode-skills"), "install"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        link = os.path.join(dst, "sleep")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(link), os.path.realpath(os.path.join(ROOT, "mcode", "skills", "sleep")))
        st = subprocess.run([os.path.join(ROOT, "bin", "aia-mcode-skills"), "status"], capture_output=True, text=True, env=env)
        self.assertIn("sleep", st.stdout)
        self.assertIn("linked", st.stdout.split("sleep", 1)[1].splitlines()[0])


class ExtraSteps(Isolated):
    def run_steps(self, name):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli_steps.main([name])
        return rc, out.getvalue()

    def test_sleep_extra_steps_are_printed_when_the_project_lists_them(self):
        self.config({"extra_steps": {"sleep": ".claude/sessions/sleep.md"}})
        self.write(os.path.join(self.project, ".claude", "sessions", "sleep.md"), "check the tasks folder first\n")
        rc, out = self.run_steps("sleep")
        self.assertEqual(rc, 0)
        self.assertIn("check the tasks folder first", out)

    def test_sleep_extra_steps_are_read_by_default_without_any_config(self):
        """The default `extra_steps.sleep` is `.claude/sessions/sleep.md`, as for pre-compact and wake-up."""
        self.write(os.path.join(self.project, ".claude", "sessions", "sleep.md"), "clean the tasks folder\n")
        rc, out = self.run_steps("sleep")
        self.assertEqual(rc, 0)
        self.assertIn("clean the tasks folder", out)

    def test_a_project_without_sleep_steps_prints_nothing(self):
        rc, out = self.run_steps("sleep")
        self.assertEqual((rc, out), (0, ""))


if __name__ == "__main__":
    unittest.main()
