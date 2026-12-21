"""The OpenCode skills installer: shared mcode skills linked into ~/.config/opencode/skills, own opencode/skills override."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT

INSTALLER = os.path.join(ROOT, "bin", "aia-opencode-skills")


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
        for name in ("home", "pre-compact", "sleep", "wake-up"):
            p = os.path.join(self.dst, name)
            self.assertTrue(os.path.islink(p), name)
            self.assertEqual(os.path.realpath(p), os.path.realpath(os.path.join(ROOT, "mcode", "skills", name)))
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
