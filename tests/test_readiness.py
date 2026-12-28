"""Readiness of a role's launch: a dead launcher, a missing key, a model or window the provider does not have."""

from __future__ import annotations

import json
import os
import unittest

from helpers import SID, Isolated

from aia import config, readiness, recipe


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.bindir = os.path.join(self.tmp, "pbin")
        os.makedirs(self.bindir)
        p = os.path.join(self.bindir, "claude-go-c")
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(p, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = self.bindir + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        self.config({"providers": {"go-c": "claude-go-c"},
                     "go-c": {"model": "m-flash", "base_url": "https://x.example"}}, user=True)
        self.provider("go-c", model="m-flash")

    def rec(self, name="probe", **kw):
        d = {"name": name, "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
             "args": [], "user_set": ["launcher"], "settings": {}}
        d.update(kw)
        with open(recipe.path(name), "w", encoding="utf-8") as f:
            json.dump(d, f)
        return d

    def key(self, provider="go-c"):
        d = os.path.join(os.environ["AIA_PROVIDERS_DIR"], provider)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "key"), "w") as f:
            f.write("k-test\n")

    def probs(self, name="probe"):
        return readiness.problems(config.load(), name)


class Problems(Base):
    def test_a_dead_provider_launcher_is_an_error(self):
        self.rec(launcher="claude-claude-ams2")
        got = self.probs()
        self.assertEqual(len(got), 1)
        self.assertIn("provider claude-ams2 is not in config providers", got[0])

    def test_a_live_provider_without_key_is_an_error(self):
        self.rec(launcher="claude-go-c")
        got = self.probs()
        self.assertEqual(len(got), 1)
        self.assertIn("provider go-c has no key", got[0])

    def test_the_key_in_the_provider_folder_makes_it_ready(self):
        self.rec(launcher="claude-go-c")
        self.key()
        self.assertEqual(self.probs(), [])

    def test_a_foreign_model_and_an_oversized_window_are_warnings(self):
        self.rec(launcher="claude-go-c", settings={"model": "m-small", "window": 500000})
        self.key()
        self.config({"go-c": {"window": 100000}}, user=True)
        got = self.probs()
        self.assertTrue(any(p.startswith("warning: model m-small is not one of provider go-c models") for p in got), got)
        self.assertTrue(any(p.startswith("warning: window 500000 is larger than provider go-c ceiling 100000") for p in got), got)
        self.assertFalse(any(p.startswith("error:") for p in got), got)

    def test_a_claude_alias_model_is_fine_for_a_provider(self):
        self.rec(launcher="claude-go-c", settings={"model": "opus"})
        self.key()
        self.assertEqual(self.probs(), [])

    def test_a_plain_claude_role_and_no_recipe_are_not_checked(self):
        self.rec(launcher="claude")
        self.assertEqual(self.probs(), [])
        self.assertEqual(self.probs("no-such-role"), [])


class Pass(Base):
    def setUp(self):
        super().setUp()
        self.wl = os.path.join(self.tmp, "wake.list")
        with open(self.wl, "w") as f:
            f.write('version = 1\n\n[[entry]]\nname = "dead-role"\n\n[[entry]]\nname = "fine-role"\n\n'
                    '[[entry]]\nname = "codex-role"\nadapter = "codex"\n')
        self.config({"wake_list": self.wl}, user=True)

    def test_the_pass_reports_only_claude_roles_with_problems(self):
        self.rec("dead-role", launcher="claude-claude-ams2")
        self.rec("codex-role", launcher="claude-claude-ams2")      # not checked: its harness is codex
        self.rec("fine-role", launcher="claude-go-c")
        self.key()
        r = readiness.pass_once(config.load())
        self.assertEqual(r["count"], 1)
        with open(readiness.report_path()) as f:
            rep = json.load(f)
        self.assertEqual(list(rep["roles"]), ["dead-role"])
        self.assertIn("provider claude-ams2 is not in config providers", rep["roles"]["dead-role"][0])

    def test_dry_run_writes_no_report(self):
        self.rec("dead-role", launcher="claude-claude-ams2")
        r = readiness.pass_once(config.load(), dry=True)
        self.assertEqual(r["count"], 1)
        self.assertFalse(os.path.exists(readiness.report_path()))


if __name__ == "__main__":
    unittest.main()
