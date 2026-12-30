"""Moving a session to another provider: choosing the provider records the desired state (the recipe); the files follow
at the session's start (`session_move.reconcile`): transcript + sidecar, trust, usage.db paths, model of another family."""

from __future__ import annotations

import json
import os
import sqlite3
import unittest

from helpers import Isolated

from aia import providers, recipe, session_move, session_settings, usage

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
        # the recipe of the session: the provider was chosen (claude-pb), the files have not moved yet
        self.write(os.path.join(os.environ["AIA_DATA_DIR"], "recipes", "s1.json"), json.dumps({
            "name": "s1", "session_id": SID, "cwd": CWD, "launcher": "claude-pa", "settings": {"model": "m-a"},
            "env_read": True}))                                    # the hook saw the session in the main dir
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

    def apply(self, alias="pb", dry=False):
        said = []
        rc = providers.apply(self.cfg, "s1", alias, dry, said.append)
        return rc, " ".join(said)

    def reconcile(self, dry=False, launcher="claude-pb"):
        said = []
        rb = session_move.reconcile(self.cfg, "s1", launcher, dry, said.append)
        return rb, " ".join(said)

    def dst(self):
        return os.path.join(self.pb, "projects", "-home-u-project", SID + ".jsonl")

    def test_choosing_a_provider_only_records_the_recipe_and_moves_nothing(self):
        rc, said = self.apply()
        self.assertEqual(rc, 0, said)
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pb")
        self.assertTrue(os.path.isfile(self.src))                 # the transcript stays until the start
        self.assertFalse(os.path.exists(os.path.join(self.pb, "projects")))
        self.assertEqual(session_settings.model_of("s1"), "m-a")
        self.assertIn("the files follow at the next start", said)

    def test_choosing_a_provider_never_refuses_a_copy_in_the_target(self):
        # an older copy in the target (the live incident) or a newer one — choosing the provider still succeeds
        self.write(self.dst(), '{"old":1}\n')
        rc, said = self.apply()
        self.assertEqual(rc, 0, said)
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pb")
        self.write(self.dst(), '{"newer":1}\n')
        os.utime(self.dst(), (2e9, 2e9))
        rc, said = self.apply()
        self.assertEqual(rc, 0, said)

    def test_apply_dry_previews_the_start_work_and_writes_nothing(self):
        rc, said = self.apply(dry=True)
        self.assertEqual(rc, 0, said)
        self.assertIn("would move the transcript", said)
        self.assertIn("would reset session model", said)
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pa")
        self.assertTrue(os.path.isfile(self.src))
        self.assertFalse(os.path.exists(os.path.join(self.pb, "projects")))

    def test_reconcile_moves_transcript_sidecar_trust_usage_and_resets_the_model(self):
        rb, said = self.reconcile()
        dst = self.dst()
        self.assertTrue(os.path.isfile(dst))
        self.assertFalse(os.path.exists(self.src))                       # moved, not copied: no stale duplicate
        self.assertTrue(os.path.isfile(os.path.join(dst[:-6], "subagents", "a1.jsonl")))
        self.assertFalse(os.path.exists(self.side))
        with open(os.path.join(self.pb, ".claude.json")) as f:
            self.assertEqual(json.load(f)["projects"][CWD], {"hasTrustDialogAccepted": True})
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

    def test_reconcile_dry_reports_the_move_and_changes_nothing(self):
        rb, said = self.reconcile(dry=True)
        self.assertEqual(rb, {})
        self.assertIn("would move the transcript", said)
        self.assertIn("would reset session model", said)
        self.assertTrue(os.path.isfile(self.src))
        self.assertFalse(os.path.exists(os.path.join(self.pb, "projects")))
        self.assertEqual(session_settings.model_of("s1"), "m-a")

    def test_reconciling_twice_moves_once(self):
        self.reconcile()
        dst = self.dst()
        before = self.read(dst)
        rb, said = self.reconcile()
        self.assertEqual(rb["moves"], [])
        self.assertNotIn("transcript moved", said)
        self.assertEqual(self.read(dst), before)

    def test_a_same_family_model_stays(self):
        self.cfg["pb"]["family"] = "fam-a"
        self.config(self.cfg, user=True)
        self.reconcile()
        self.assertEqual(session_settings.model_of("s1"), "m-a")

    def test_an_older_copy_in_the_target_is_renamed_stale_and_the_move_goes_on(self):
        dst = self.dst()
        self.write(dst, '{"old":1}\n')
        self.write(os.path.join(dst[:-6], "subagents", "old.jsonl"), '{"old":1}\n')
        old = os.path.getmtime(self.src) - 100
        os.utime(dst, (old, old))
        rb, said = self.reconcile()
        self.assertIn('{"type":"user"', self.read(dst))          # the source content arrived
        self.assertFalse(os.path.exists(self.src))
        files = os.listdir(os.path.dirname(dst))
        stale_files = [f for f in files if f.startswith(SID + ".jsonl.stale-")]
        self.assertEqual(len(stale_files), 1, files)
        self.assertRegex(stale_files[0], r"^%s\.jsonl\.stale-\d{8}-\d{6}$" % SID)
        self.assertEqual(self.read(os.path.join(os.path.dirname(dst), stale_files[0])), '{"old":1}\n')
        stale_dirs = [f for f in files if f.startswith(SID + ".stale-")]
        self.assertEqual(len(stale_dirs), 1, files)                # the older sidecar too
        self.assertTrue(os.path.isfile(os.path.join(dst[:-6], "subagents", "a1.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(dst[:-6], "subagents", "old.jsonl")))

    def test_a_newer_or_same_age_copy_in_the_target_refuses_the_start(self):
        dst = self.dst()
        self.write(dst, '{"newer":1}\n')
        t = os.path.getmtime(self.src)
        os.utime(dst, (t + 10, t + 10))
        with self.assertRaises(session_move.MoveError) as cm:
            self.reconcile()
        self.assertIn("target already has", str(cm.exception))
        self.assertTrue(os.path.isfile(self.src))
        self.assertEqual(self.read(dst), '{"newer":1}\n')
        self.assertEqual(os.listdir(os.path.dirname(dst)), [SID + ".jsonl"])
        os.utime(dst, (t, t))                                      # the same age: refused too
        with self.assertRaises(session_move.MoveError):
            self.reconcile()
        self.assertTrue(os.path.isfile(self.src))

    def test_dry_reports_the_refusal_and_raises_nothing(self):
        dst = self.dst()
        self.write(dst, '{"newer":1}\n')
        t = os.path.getmtime(self.src)
        os.utime(dst, (t + 10, t + 10))
        rb, said = self.reconcile(dry=True)
        self.assertEqual(rb, {})
        self.assertIn("will refuse", said)
        self.assertTrue(os.path.isfile(self.src))

    def test_a_transcript_already_in_the_target_is_left_alone(self):
        dst = self.dst()
        self.write(dst, '{"live":1}\n')
        old = os.path.getmtime(dst) - 100
        os.utime(self.src, (old, old))                             # an older leftover copy elsewhere
        rec = recipe.read("s1")
        rec["claude_dir"] = self.pb                                # the session actually ran in the target dir
        recipe._write(rec)
        rb, said = self.reconcile()
        self.assertEqual(self.read(dst), '{"live":1}\n')
        self.assertTrue(os.path.isfile(self.src))                  # the leftover is not touched
        self.assertNotIn("transcript moved", said)

    def test_the_recorded_claude_dir_is_the_source(self):
        # the session actually ran in pa (recipe claude_dir); a copy in the target newer than pa's copy is a conflict —
        # refused, never guessed, even when a third copy in the main dir is newer still
        pa_copy = os.path.join(self.pa, "projects", "-home-u-project", SID + ".jsonl")
        self.write(pa_copy, '{"live":1}\n')
        t = os.path.getmtime(self.src)
        os.utime(pa_copy, (t - 10, t - 10))
        os.utime(self.src, (t + 100, t + 100))
        rec = recipe.read("s1")
        rec["claude_dir"] = self.pa
        recipe._write(rec)
        dst = self.dst()
        self.write(dst, '{"target-newer":1}\n')
        os.utime(dst, (t - 5, t - 5))
        with self.assertRaises(session_move.MoveError):
            self.reconcile()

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
        rc, said = self.apply(alias="ps", dry=True)
        self.assertEqual(rc, 0, said)
        self.assertNotIn("no known ceiling", said)
        self.assertNotIn("window:", said)

    def test_an_oauth_target_clamps_a_big_window_for_a_small_model(self):
        self.oauth_target()
        self.session_window(1000000, model="haiku")
        rc, said = self.apply(alias="ps", dry=True)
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

    def oauth_target(self):
        self.cfg["providers"]["ps"] = "claude-ps"
        self.cfg["ps"] = {"preset": "claude", "oauth": True}
        self.config(self.cfg, user=True)


if __name__ == "__main__":
    unittest.main()
