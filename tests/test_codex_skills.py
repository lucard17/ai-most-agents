"""The Codex skills: the self-compact text and the installer of ~/.codex/skills."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT

SKILL = os.path.join(ROOT, "codex", "skills", "self-compact", "SKILL.md")
INSTALLER = os.path.join(ROOT, "bin", "aia-codex-skills")


class Texts(unittest.TestCase):
    def test_self_compact_skill_describes_the_automatic_flow(self):
        with open(SKILL, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: self-compact\ndescription: "))
        for needed in ("context.md", "in place", "focus.md", "cleared and written anew", "aia compact request", '"type":"compacted"',
                       "$ai-most-agents:wake-up", "`aia` is on `PATH`", "End the turn", "No secrets"):
            self.assertIn(needed, text)

    def test_self_restart_skill_names_the_codex_flow(self):
        with open(os.path.join(ROOT, "codex", "skills", "self-restart", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: self-restart\ndescription: "))
        for needed in ("aia restart self", "AIMOST_ROLE", "aia codex-hooks check", "$ai-most-agents:wake-up",
                       "End the turn", "aia restart run"):
            self.assertIn(needed, text)

    def test_session_config_skill_names_the_codex_flow(self):
        with open(os.path.join(ROOT, "codex", "skills", "session-config", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: session-config\ndescription: "))
        for needed in ("aia session-config", "AIMOST_ROLE", "tiers", "window", "self-restart", "reply-shape",
                       "codex-settings", "Relay the command's answer"):
            self.assertIn(needed, text)

    def test_ask_skill_sends_the_question_as_a_chat_card(self):
        with open(os.path.join(ROOT, "codex", "skills", "ask", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: ask\ndescription: "))
        for needed in ("aimost post --ask", "the owner's direct message", "--sink plan", "plan ask", "question id", "answer",
                       "End the turn", "request_user_input", "relay", "Ask as soon as the need is known",
                       "waits for the owner's word", "name when exactly"):
            self.assertIn(needed, text)


class Installer(unittest.TestCase):
    def setUp(self):
        self.dst = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dst, True)
        self.env = dict(os.environ, AIA_CODEX_SKILLS_DIR=self.dst)
        self.env.pop("CODEX_HOME", None)

    def run_installer(self, *args):
        return subprocess.run([INSTALLER] + list(args), capture_output=True, text=True, env=self.env)

    def test_install_links_the_codex_skills(self):
        r = self.run_installer("install")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name, src in (("home", "mcode/skills/home"), ("pre-compact", "mcode/skills/pre-compact"),
                          ("sleep", "mcode/skills/sleep"), ("wake-up", "mcode/skills/wake-up"),
                          ("self-compact", "codex/skills/self-compact"), ("self-restart", "codex/skills/self-restart"),
                          ("session-config", "codex/skills/session-config"), ("ask", "codex/skills/ask")):
            p = os.path.join(self.dst, name)
            self.assertTrue(os.path.islink(p), name)
            self.assertEqual(os.path.realpath(p), os.path.realpath(os.path.join(ROOT, src)), name)
        st = self.run_installer("status")
        self.assertEqual(st.returncode, 0, st.stderr)
        for name in ("home", "self-compact", "wake-up"):
            line = next(l for l in st.stdout.splitlines() if l.startswith(name))
            self.assertIn("linked", line)

    def test_a_foreign_name_is_kept(self):
        with open(os.path.join(self.dst, "wake-up"), "w") as f:
            f.write("mine")
        r = self.run_installer("install")
        self.assertEqual(r.returncode, 1)
        self.assertIn("skip wake-up", r.stderr)
        self.assertFalse(os.path.islink(os.path.join(self.dst, "wake-up")))
        self.assertTrue(os.path.islink(os.path.join(self.dst, "self-compact")))

    def test_remove_unlinks_only_our_links(self):
        self.assertEqual(self.run_installer("install").returncode, 0)
        os.unlink(os.path.join(self.dst, "sleep"))
        with open(os.path.join(self.dst, "sleep"), "w") as f:
            f.write("mine")
        r = self.run_installer("remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("kept sleep", r.stderr)
        with open(os.path.join(self.dst, "sleep")) as f:
            self.assertEqual(f.read(), "mine")
        self.assertFalse(os.path.lexists(os.path.join(self.dst, "self-compact")))


if __name__ == "__main__":
    unittest.main()
