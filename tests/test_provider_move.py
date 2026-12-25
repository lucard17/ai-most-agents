"""Moving a session to another provider: transcript + sidecar, trust, usage.db paths, model of another family."""

from __future__ import annotations

import json
import os
import sqlite3
import unittest

from helpers import Isolated

from aia import providers, recipe, session_settings, usage

SID = "33333333-3333-4333-8333-333333333333"
CWD = "/home/u/project"


class Move(Isolated):
    def setUp(self):
        super().setUp()
        os.environ.pop("AIA_PROJECTS", None)
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        for n in ("claude-pa", "claude-pb"):
            b = os.path.join(bindir, n)
            with open(b, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(b, 0o755)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = bindir + os.pathsep + old_path
        self.addCleanup(os.environ.__setitem__, "PATH", old_path)
        self.main = os.environ["AIA_MAIN_CLAUDE_DIR"]
        self.pa = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "pa", "claude")
        self.pb = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "pb", "claude")
        for d in (self.main, self.pa, self.pb):
            os.makedirs(d, exist_ok=True)
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([self.main, self.pa, self.pb])
        with open(os.environ["AIA_MAIN_CLAUDE_JSON"], "w") as f:
            json.dump({"projects": {}}, f)
        self.cfg = {
            "providers": {"pa": "claude-pa", "pb": "claude-pb"},
            "pa": {"base_url": "https://pa.example/anthropic", "model": "m-a", "family": "fam-a", "window": 1000000},
            "pb": {"base_url": "https://pb.example/anthropic", "model": "m-b", "family": "fam-b", "window": 1000000},
            "usage": {"model_providers": {"m-a": "pa", "m-b": "pb"}},
        }
        self.config(self.cfg, user=True)
        # the recipe of the session that is about to move
        self.write(os.path.join(os.environ["AIA_DATA_DIR"], "recipes", "s1.json"), json.dumps({
            "name": "s1", "session_id": SID, "cwd": CWD, "launcher": "claude-pa", "settings": {"model": "m-a"}}))
        # its transcript + sidecar in the main config dir
        self.src = os.path.join(self.main, "projects", "-home-u-project", SID + ".jsonl")
        self.write(self.src, '{"type":"user","message":{"content":"hi"}}\n')
        self.side = self.src[:-6]
        self.write(os.path.join(self.side, "subagents", "a1.jsonl"), '{"x":1}\n')
        # accounting rows of that transcript and of a sub-agent file
        con = usage.connect()
        sub = os.path.join(self.side, "subagents", "a1.jsonl")
        con.execute("INSERT INTO files(path,sid,side,size,mtime,offset) VALUES(?,?,?,?,?,?)",
                    (self.src, SID, 0, 10, 1, 10))
        con.execute("INSERT INTO files(path,sid,side,size,mtime,offset) VALUES(?,?,?,?,?,?)",
                    (sub, SID, 1, 10, 1, 10))
        con.execute("INSERT INTO events(mid,file,sid,side,ts,inp,out,model,provider,family) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("m1", self.src, SID, 0, 100, 10, 5, "m-a", "pa", "fam-a"))
        con.execute("INSERT INTO toolcalls(tid,file,sid,side,ts,name) VALUES(?,?,?,?,?,?)",
                    ("t1", self.src, SID, 0, 100, "Bash"))
        con.commit(); con.close()

    def apply(self, dry=False):
        said = []
        rc = providers.apply(self.cfg, "s1", "pb", dry, said.append)
        return rc, " ".join(said)

    def apply_to(self, alias, dry=False):
        said = []
        rc = providers.apply(self.cfg, "s1", alias, dry, said.append)
        return rc, " ".join(said)

    def oauth_target(self):
        self.cfg["providers"]["ps"] = "claude-ps"
        self.cfg["ps"] = {"preset": "claude", "oauth": True}
        self.config(self.cfg, user=True)

    def test_transcript_sidecar_trust_usage_and_model_follow_the_provider(self):
        rc, said = self.apply()
        self.assertEqual(rc, 0, said)
        dst = os.path.join(self.pb, "projects", "-home-u-project", SID + ".jsonl")
        self.assertTrue(os.path.isfile(dst))
        self.assertFalse(os.path.exists(self.src))                       # moved, not copied: no stale duplicate
        self.assertTrue(os.path.isfile(os.path.join(dst[:-6], "subagents", "a1.jsonl")))
        self.assertFalse(os.path.exists(self.side))
        with open(os.path.join(self.pb, ".claude.json")) as f:
            self.assertEqual(json.load(f)["projects"][CWD], {"hasTrustDialogAccepted": True})
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pb")
        self.assertEqual(session_settings.model_of("s1"), "m-b")         # m-a belongs to fam-a, pb is fam-b
        con = sqlite3.connect(usage.db_path())
        try:
            self.assertEqual(con.execute("SELECT path FROM files ORDER BY side").fetchall(),
                             [(dst,), (os.path.join(dst[:-6], "subagents", "a1.jsonl"),)])
            self.assertEqual(con.execute("SELECT file FROM events WHERE mid='m1'").fetchone()[0], dst)
            self.assertEqual(con.execute("SELECT file FROM toolcalls WHERE tid='t1'").fetchone()[0], dst)
            self.assertEqual(con.execute("SELECT provider FROM events WHERE mid='m1'").fetchone()[0], "pa")
        finally:
            con.close()

    def test_dry_reports_the_move_and_changes_nothing(self):
        rc, said = self.apply(dry=True)
        self.assertEqual(rc, 0)
        self.assertIn("would move the transcript", said)
        self.assertIn("would reset session model", said)
        self.assertTrue(os.path.isfile(self.src))
        self.assertFalse(os.path.exists(os.path.join(self.pb, "projects")))
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pa")
        self.assertEqual(session_settings.model_of("s1"), "m-a")

    def test_a_same_family_model_stays(self):
        self.cfg["pb"]["family"] = "fam-a"
        self.config(self.cfg, user=True)
        rc, said = self.apply()
        self.assertEqual(rc, 0, said)
        self.assertEqual(session_settings.model_of("s1"), "m-a")

    def profile(self, name, data, aia=None):
        d = os.environ["AI_DELEGATE_PROVIDERS_DIR"]
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name + ".json"), "w") as f:
            json.dump(data, f)
        if aia is not None:
            with open(os.path.join(d, name + ".aia.json"), "w") as f:
                json.dump(aia, f)

    def session_window(self, window=None, model="m-a"):
        s = {"model": model}
        if window:
            s["window"] = window
        self.write(os.path.join(os.environ["AIA_DATA_DIR"], "recipes", "s1.json"), json.dumps({
            "name": "s1", "session_id": SID, "cwd": CWD, "launcher": "claude-pa", "settings": s}))

    def test_a_stale_profile_window_is_reported_before_the_switch(self):
        self.profile("pb", {"model": "m-b", "env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"}},
                     {"max_context": {"m-b": 1000000}})
        rc, said = self.apply(dry=True)
        self.assertEqual(rc, 0)
        self.assertIn("profile env CLAUDE_CODE_MAX_CONTEXT_TOKENS=200000 disagrees with the ceiling 1000000", said)
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pa")

    def test_a_session_window_differs_or_exceeds_the_target_ceiling(self):
        self.profile("pb", {"model": "m-b", "env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1000000"}},
                     {"max_context": {"m-b": 1000000}})
        self.session_window(2000000)
        rc, said = self.apply(dry=True)
        self.assertEqual(rc, 0)
        self.assertIn("window: claude-pb session window 2000000 (session) exceeds the ceiling 1000000 of m-b", said)
        self.assertIn("clamp it to 1000000", said)
        self.session_window(200000)
        rc, said = self.apply(dry=True)
        self.assertIn("window: claude-pb session window 200000 differs from the provider's 1000000", said)

    def test_a_matching_window_is_quiet(self):
        self.profile("pb", {"model": "m-b", "env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1000000"}},
                     {"max_context": {"m-b": 1000000}})
        self.session_window(1000000)
        rc, said = self.apply(dry=True)
        self.assertEqual(rc, 0)
        self.assertNotIn("window:", said)

    def test_an_oauth_target_takes_the_rule_ceiling_and_is_quiet_for_opus(self):
        self.oauth_target()
        self.session_window(1000000, model="opus[1m]")
        rc, said = self.apply_to("ps", dry=True)
        self.assertEqual(rc, 0, said)
        self.assertNotIn("no known ceiling", said)
        self.assertNotIn("window:", said)

    def test_an_oauth_target_clamps_a_big_window_for_a_small_model(self):
        self.oauth_target()
        self.session_window(1000000, model="haiku")
        rc, said = self.apply_to("ps", dry=True)
        self.assertEqual(rc, 0, said)
        self.assertIn("exceeds the ceiling 200000 of haiku", said)
        self.assertIn("clamp it to 200000", said)

    def test_a_key_provider_with_an_unknown_model_warns_only_when_a_window_is_set(self):
        self.profile("pb", {"model": "m-b", "env": {}})
        rc, said = self.apply(dry=True)
        self.assertEqual(rc, 0)
        self.assertNotIn("no known ceiling", said)
        self.session_window(500000, model="m-b")
        rc, said = self.apply(dry=True)
        self.assertIn("has no known ceiling (aia.max_context) for model m-b", said)


if __name__ == "__main__":
    unittest.main()
