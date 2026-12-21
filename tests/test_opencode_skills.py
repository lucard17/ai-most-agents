"""The OpenCode skills installer: shared mcode skills linked into ~/.config/opencode/skills, own opencode/skills override."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT

INSTALLER = os.path.join(ROOT, "bin", "aia-opencode-skills")


class Texts(unittest.TestCase):
    def test_self_compact_skill_describes_the_api_flow(self):
        with open(os.path.join(ROOT, "opencode", "skills", "self-compact", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: self-compact\ndescription: "))
        for needed in ("context.md", "in place", "focus.md", "cleared and written anew", "aia compact request",
                       "POST /api/session/<id>/compact", "compactionCount", "wake-up", "`aia` is on `PATH`",
                       "End the turn", "No secrets"):
            self.assertIn(needed, text)

    def test_wake_up_skill_is_the_shared_one_with_an_opencode_intro(self):
        with open(os.path.join(ROOT, "opencode", "skills", "wake-up", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: wake-up\ndescription: "))
        for needed in ("focus.md", "context.md", "OpenCode", "aia steps wake-up", "wake-up"):
            self.assertIn(needed, text)

    def test_session_config_skill_names_the_engine_command(self):
        with open(os.path.join(ROOT, "opencode", "skills", "session-config", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: session-config\ndescription: "))
        for needed in ("aia session-config", "opencode-settings", "tiers", "window", "model", "Relay the command's answer"):
            self.assertIn(needed, text)


class Installer(unittest.TestCase):
    def setUp(self):
        self.dst = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dst, True)
        self.env = dict(os.environ, AIA_OPENCODE_SKILLS_DIR=self.dst)

    def run_installer(self, *args):
        return subprocess.run([INSTALLER] + list(args), capture_output=True, text=True, env=self.env)

    def test_install_links_the_shared_skills(self):
        r = self.run_installer("install")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name, src in (("home", "mcode/skills/home"), ("pre-compact", "mcode/skills/pre-compact"),
                          ("sleep", "mcode/skills/sleep"), ("wake-up", "opencode/skills/wake-up"),
                          ("self-compact", "opencode/skills/self-compact"),
                          ("session-config", "opencode/skills/session-config")):
            p = os.path.join(self.dst, name)
            self.assertTrue(os.path.islink(p), name)
            self.assertEqual(os.path.realpath(p), os.path.realpath(os.path.join(ROOT, src)), name)
        st = self.run_installer("status")
        self.assertEqual(st.returncode, 0, st.stderr)
        self.assertIn("linked", next(l for l in st.stdout.splitlines() if l.startswith("wake-up")))

    def test_a_foreign_name_is_kept(self):
        with open(os.path.join(self.dst, "wake-up"), "w") as f:
            f.write("mine")
        r = self.run_installer("install")
        self.assertEqual(r.returncode, 1)
        self.assertIn("skip wake-up", r.stderr)
        self.assertFalse(os.path.islink(os.path.join(self.dst, "wake-up")))
        self.assertTrue(os.path.islink(os.path.join(self.dst, "home")))

    def test_remove_unlinks_only_our_links(self):
        self.assertEqual(self.run_installer("install").returncode, 0)
        os.unlink(os.path.join(self.dst, "sleep"))
        r = self.run_installer("remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("home", "pre-compact", "wake-up"):
            self.assertFalse(os.path.lexists(os.path.join(self.dst, name)), name)

    def test_xdg_config_home_is_the_default_target(self):
        env = dict(self.env)
        env.pop("AIA_OPENCODE_SKILLS_DIR", None)
        env["XDG_CONFIG_HOME"] = os.path.join(self.dst, "xdg")
        r = subprocess.run([INSTALLER, "install"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.islink(os.path.join(self.dst, "xdg", "opencode", "skills", "home")))


if __name__ == "__main__":
    unittest.main()
