"""The /pre-compact skill: its texts for Claude Code and mcode, and the class order of the work home (A–D)."""

from __future__ import annotations

import os
import unittest

from helpers import ROOT

SKILLS = (os.path.join(ROOT, "skills", "pre-compact", "SKILL.md"),
          os.path.join(ROOT, "mcode", "skills", "pre-compact", "SKILL.md"))


class Texts(unittest.TestCase):
    def test_both_texts_carry_the_frontmatter_and_the_checklist(self):
        for p in SKILLS:
            with open(p, encoding="utf-8") as f:
                text = f.read()
            self.assertTrue(text.startswith("---\nname: pre-compact\ndescription: "), p)
            for needed in ("aia home show", "focus.md", "context.md", "log.md", "aia steps pre-compact"):
                self.assertIn(needed, text, "%s lacks %r" % (p, needed))

    def test_the_home_files_are_written_by_class_without_size_limits(self):
        for p in SKILLS:
            with open(p, encoding="utf-8") as f:
                text = f.read()
            for needed in ("sorted by class", "no size limits, by importance", "**A — the turn's entry**",
                           "**B — the state**", "**C — on demand**", "**D — not in the home**"):
                self.assertIn(needed, text, "%s lacks %r" % (p, needed))


if __name__ == "__main__":
    unittest.main()
