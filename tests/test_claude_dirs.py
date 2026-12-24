"""Several Claude Code config dirs (main `~/.claude` + provider dirs): transcripts, sessions, stop, last session."""

from __future__ import annotations

import json
import os
import re
import stat
import textwrap
import unittest

from helpers import Isolated

from aia import claude, tab

SID1 = "11111111-1111-4111-8111-111111111111"
SID2 = "22222222-2222-4222-8222-222222222222"

FAKE = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    args = sys.argv[1:]
    with open(os.environ["CC_LOG"], "a") as f:
        f.write(json.dumps({"args": args, "dir": os.environ.get("CLAUDE_CONFIG_DIR")}) + "\\n")
    if args[:2] == ["agents", "--json"]:
        d = os.environ.get("CLAUDE_CONFIG_DIR")
        if not d:
            print(json.dumps([{"id": "m1", "name": "main-one", "sessionId": "%s", "status": "idle"}]))
        else:
            print(json.dumps([{"id": "p1", "name": "prov-one", "sessionId": "%s", "status": "idle"}]))
    sys.exit(0)
''' % (SID1, SID2))


class Dirs(Isolated):
    def setUp(self):
        super().setUp()
        self.main = os.path.expanduser("~/.claude")
        self.prov = os.path.join(self.tmp, "prov", "claude")
        os.makedirs(self.prov)
        self.log = os.path.join(self.tmp, "cc-log")
        os.environ["CC_LOG"] = self.log
        fake = os.path.join(self.tmp, "fake-cc")
        with open(fake, "w") as f:
            f.write(FAKE)
        os.chmod(fake, stat.S_IRWXU)
        os.environ["AIA_CLAUDE"] = fake
        os.environ["CLAUDE_CONFIG_DIR"] = "/stale/dir"  # a caller's own provider dir must not leak into the main dir
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([self.main, self.prov])

    def calls(self):
        with open(self.log) as f:
            return [json.loads(l) for l in f if l.strip()]

    def temp_main(self):
        """A temp 'main' config dir for the transcript tests: never write test transcripts into the real ~/.claude."""
        m = os.path.join(self.tmp, "temp-main-claude")
        os.makedirs(m, exist_ok=True)
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([m, self.prov])
        os.environ.pop("AIA_PROJECTS", None)
        return m

    def test_agents_are_merged_from_every_config_dir_with_their_dir(self):
        rows = claude.agents()
        self.assertEqual([(r["name"], r["_dir"]) for r in rows],
                         [("main-one", self.main), ("prov-one", self.prov)])
        calls = self.calls()
        self.assertEqual([c["args"] for c in calls], [["agents", "--json"], ["agents", "--json"]])
        self.assertEqual(calls[0]["dir"], None)          # main: the variable is dropped
        self.assertEqual(calls[1]["dir"], self.prov)     # provider: its own dir

    def test_a_fresh_interactive_session_not_in_agents_json_comes_from_the_registry(self):
        d = os.path.join(self.tmp, "prov2", "claude")
        os.makedirs(os.path.join(d, "sessions"))
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([self.main, d])
        fresh = "33333333-3333-4333-8333-333333333333"
        self.proc(4242, 1, ["claude", "-n", "fresh"], start="1000")
        self.write(os.path.join(d, "sessions", "4242.json"), json.dumps({
            "pid": 4242, "sessionId": fresh, "name": "fresh", "cwd": self.project, "kind": "interactive",
            "status": "idle", "startedAt": 123, "procStart": "1000"}))
        # a dead pid, a reused pid (other process start), a background spare and a non-uuid record are skipped
        self.write(os.path.join(d, "sessions", "4243.json"), json.dumps({
            "pid": 4243, "sessionId": "44444444-4444-4444-8444-444444444444", "name": "dead", "kind": "interactive",
            "status": "idle", "procStart": "1000"}))
        self.proc(4244, 1, ["claude"], start="2000")
        self.write(os.path.join(d, "sessions", "4244.json"), json.dumps({
            "pid": 4244, "sessionId": "55555555-5555-4555-8555-555555555555", "name": "reused", "kind": "interactive",
            "status": "idle", "procStart": "1000"}))
        self.proc(4245, 1, ["claude", "bg-spare"], start="1000")
        self.write(os.path.join(d, "sessions", "4245.json"), json.dumps({
            "pid": 4245, "sessionId": "66666666-6666-4666-8666-666666666666", "name": "spare", "kind": "bg",
            "status": "idle", "procStart": "1000"}))
        names = [(r["name"], r["_dir"]) for r in claude.agents()]
        self.assertIn(("fresh", d), names)
        self.assertNotIn("dead", [n for n, _ in names])
        self.assertNotIn("reused", [n for n, _ in names])
        self.assertNotIn("spare", [n for n, _ in names])
        row = claude.by_name("fresh")[0]
        self.assertTrue(row["_registry"])
        self.assertEqual((row["kind"], row["sessionId"], row["pid"]), ("interactive", fresh, 4242))

    def test_stop_runs_in_the_rows_config_dir(self):
        claude.stop({"id": "p1", "sessionId": SID2, "_dir": self.prov})
        claude.stop({"id": "m1", "sessionId": SID1, "_dir": self.main})
        claude.stop(SID1[:8])
        calls = self.calls()
        self.assertEqual([c["args"] for c in calls], [["stop", "p1"], ["stop", "m1"], ["stop", SID1[:8]]])
        self.assertEqual(calls[0]["dir"], self.prov)
        self.assertEqual(calls[1]["dir"], None)
        self.assertEqual(calls[2]["dir"], None)

    def test_transcript_picks_the_most_recent_copy_across_config_dirs(self):
        main = self.temp_main()
        old_dir = os.path.join(main, "projects", "slug")
        new_dir = os.path.join(self.prov, "projects", "slug")
        os.makedirs(old_dir); os.makedirs(new_dir)
        old = os.path.join(old_dir, SID2 + ".jsonl")
        new = os.path.join(new_dir, SID2 + ".jsonl")
        with open(old, "w") as f:
            f.write("{}\n")
        with open(new, "w") as f:
            f.write("{}\n")
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        self.assertEqual(claude.transcript(SID2), new)      # the copy the moved session keeps appending to
        os.utime(old, (3000, 3000))
        self.assertEqual(claude.transcript(SID2), old)

    def test_transcript_is_found_in_the_provider_dir(self):
        self.temp_main()
        pdir = os.path.join(self.prov, "projects", "slug")
        os.makedirs(pdir)
        path = os.path.join(pdir, SID2 + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"type": "custom-title", "customTitle": "worker-b"}) + "\n")
            f.write(json.dumps({"type": "assistant", "cwd": self.project}) + "\n")
        self.assertEqual(claude.transcript(SID2), path)
        self.assertEqual(claude.transcripts(SID2), [(path, self.prov)])
        self.assertEqual(claude.session_title(SID2), "worker-b")
        self.assertEqual(tab.transcript_cwd(SID2), self.project)

    def test_last_session_searches_every_config_dir(self):
        main = self.temp_main()
        pdir = os.path.join(self.prov, "projects", re.sub(r"[/.]", "-", os.path.abspath(self.project)))
        os.makedirs(pdir)
        with open(os.path.join(pdir, SID2 + ".jsonl"), "w") as f:
            f.write(json.dumps({"type": "custom-title", "customTitle": "worker-b"}) + "\n")
        mdir = os.path.join(main, "projects", re.sub(r"[/.]", "-", os.path.abspath(self.project)))
        os.makedirs(mdir, exist_ok=True)
        with open(os.path.join(mdir, SID1 + ".jsonl"), "w") as f:
            f.write(json.dumps({"type": "custom-title", "customTitle": "worker-main"}) + "\n")
        self.assertEqual(tab.last_session("worker-b", self.project), SID2)
        self.assertEqual(tab.last_session("worker-main", self.project), SID1)
        self.assertEqual(tab.last_session("nobody", self.project), "")


if __name__ == "__main__":
    unittest.main()
