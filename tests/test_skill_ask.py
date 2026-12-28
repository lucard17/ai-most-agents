"""The /ask skill of the Claude plugin: a question to the owner in the place the bridge chooses."""

from __future__ import annotations

import os
import unittest

from helpers import ROOT

SKILL = os.path.join(ROOT, "skills", "ask", "SKILL.md")


class Texts(unittest.TestCase):
    def test_the_ask_skill_names_both_places_and_the_card(self):
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: ask\ndescription: "))
        for needed in ("AskUserQuestion", "aimost post", "--ask", "aimost inbox mode", "aimost post --open-asks",
                       "answer", "End the turn", "The bridge mirrors the dialog", "\"rec\": 1"):
            self.assertIn(needed, text)

    def test_the_ask_skill_keeps_the_one_decision_rule(self):
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        for needed in ("One decision per question", "Do not ask what can be read", "(Recommended)",
                       "200 characters", "40 characters"):
            self.assertIn(needed, text)

    def test_the_ask_skill_asks_a_holding_decision_at_once(self):
        """A decision of the owner that holds a step is asked with a card as soon as the need is known, not written
        in a thread as 'waits for the owner's word' (owner's decision, 28.12.2026)."""
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        for needed in ("Ask as soon as the need is known", "lift", "waits for the owner's word",
                       "name when exactly it will be asked"):
            self.assertIn(needed, text)


if __name__ == "__main__":
    unittest.main()
