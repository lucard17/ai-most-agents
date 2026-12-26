"""A session continued in another live process is marked superseded and left alone by actions."""

from __future__ import annotations

import datetime
import io
import json
import os
import textwrap
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import claude, compact, config as aia_config, deliver, idle, recipe, restart, sleep, tab

OLD = "11111111-2222-4333-8444-555555555555"
NEW = "22222222-3333-4444-8555-666666666666"

FAKE_AIMOST = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    T = os.environ["AIA_TEST_DIR"]
    with open(os.path.join(T, "calls"), "a") as f:
        f.write(json.dumps(["aimost"] + sys.argv[1:]) + "\\n")
    sys.exit(0)
''')


def run(main, *argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class World(Isolated):
    def setUp(self):
        super().setUp()
        self.with_rows()

    def with_rows(self, *rows):
        rows = rows or (
            {"kind": "interactive", "name": "worker", "status": "idle", "pid": 100, "sessionId": OLD,
             "cwd": self.project},
            {"kind": "background", "id": NEW[:8], "name": "worker", "status": "busy", "state": "working",
             "pid": 101, "sessionId": NEW, "cwd": self.project},
        )
        self.load_world()
        self.world["agents"] = [dict(r) for r in rows]
        self.save_world()

    def continued(self, old=OLD, new=NEW):
        self.transcript(old, [{"type": "continued-in", "timestamp": "2026-12-25T21:50:10.223Z",
                               "sessionId": old, "continuedInSessionId": new}])

    def usage(self, sid=OLD, tokens=150000, ago=3300):
        at = datetime.datetime.fromtimestamp(time.time() - ago, datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        self.transcript(sid, [{"timestamp": at, "message": {"model": "claude-sonnet-5", "usage": {
            "input_tokens": 2, "cache_read_input_tokens": tokens - 12, "cache_creation_input_tokens": 10,
            "cache_creation": {"ephemeral_1h_input_tokens": 10}}}}])

    def aimost(self):
        p = os.path.join(self.tmp, "aimost")
        with open(p, "w") as f:
            f.write(FAKE_AIMOST)
        os.chmod(p, 0o755)
        os.environ["AIA_AIMOST"] = p

    def aimost_calls(self):
        return [c for c in self.calls() if c[0] == "aimost"]


class ContinuedIn(World):
    def test_a_live_continued_in_marks_the_old_row_and_by_name_returns_the_new_one(self):
        self.continued()
        rows = claude.agents()
        old = next(r for r in rows if r["sessionId"] == OLD)
        new = next(r for r in rows if r["sessionId"] == NEW)
        self.assertEqual(old.get("superseded_in"), NEW)
        self.assertNotIn("superseded_in", new)
        self.assertEqual([r["sessionId"] for r in claude.by_name("worker")], [NEW])
        self.assertEqual(len(claude.by_name("worker", include_superseded=True)), 2)

    def test_without_the_record_nothing_is_marked(self):
        self.usage()
        rows = claude.agents()
        self.assertFalse(any(r.get("superseded_in") for r in rows))
        self.assertEqual(sorted(r["sessionId"] for r in claude.by_name("worker")), [OLD, NEW])

    def test_new_not_live_shows_the_old_one_as_usual(self):
        self.continued()
        self.with_rows({"kind": "interactive", "name": "worker", "status": "idle", "pid": 100, "sessionId": OLD,
                        "cwd": self.project})
        rows = claude.agents()
        self.assertEqual(claude.continued_in(OLD), NEW)
        self.assertFalse(rows[0].get("superseded_in"))
        self.assertEqual([r["sessionId"] for r in claude.by_name("worker")], [OLD])

    def test_tail_read_finds_a_record_at_the_end_of_a_big_transcript(self):
        path = os.path.join(self.tmp, "projects", "p", OLD + ".jsonl")
        filler = json.dumps({"type": "user", "text": "x" * (2 * 1024 * 1024)}) + "\n"
        self.write(path, filler + json.dumps({"type": "continued-in", "sessionId": OLD,
                                               "continuedInSessionId": NEW}) + "\n")
        self.assertEqual(claude.continued_in(OLD), NEW)

    def test_tail_read_does_not_scan_the_whole_big_transcript(self):
        path = os.path.join(self.tmp, "projects", "p", OLD + ".jsonl")
        filler = json.dumps({"type": "user", "text": "x" * (2 * 1024 * 1024)}) + "\n"
        self.write(path, json.dumps({"type": "continued-in", "sessionId": OLD,
                                      "continuedInSessionId": NEW}) + "\n" + filler)
        self.assertEqual(claude.continued_in(OLD), "")


class LiveLists(World):
    def test_restart_ls_marks_the_old_row(self):
        self.continued()
        rc, out, err = run(restart.main, "ls")
        self.assertEqual(rc, 0, err)
        lines = out.splitlines()
        self.assertEqual(len([l for l in lines if l.startswith("worker")]), 2, out)
        old = next(l for l in lines if "superseded" in l)
        self.assertIn("superseded → %s" % NEW, old)

    def test_restart_run_refuses_a_superseded_session(self):
        self.continued()
        self.with_rows(
            {"kind": "interactive", "name": "old-role", "status": "idle", "pid": 100, "sessionId": OLD,
             "cwd": self.project},
            {"kind": "interactive", "name": "next", "status": "idle", "pid": 101, "sessionId": NEW,
             "cwd": self.project},
        )
        rc, out, err = run(restart.main, "run", "old-role")
        self.assertEqual(rc, 1)
        self.assertIn("continued in %s" % NEW, err)
        self.assertIn("superseded", err)
        self.assertFalse(any("send-keys" in c for c in self.calls("tmux")))
        self.assertFalse(any("--bg" in c or "--resume" in c for c in self.calls("claude")))

    def test_tab_ls_marks_the_old_row(self):
        self.config({"terminal": {"adapter": "tmux"}})
        self.continued()
        self.load_world()
        self.world["tmux"] = {"agents": {"panes": [], "windows": ["worker"]}}
        self.save_world()
        rc, out, err = run(tab.main, "ls")
        self.assertEqual(rc, 0, err)
        old = next(l for l in out.splitlines() if "superseded" in l)
        self.assertIn("worker", old)
        self.assertIn("100", old)
        self.assertIn("superseded → %s" % NEW, old)

    def test_idle_ls_marks_the_old_row_and_once_skips_it(self):
        self.usage(OLD)
        self.continued()
        self.with_rows(
            {"kind": "interactive", "name": "worker", "status": "idle", "pid": 100, "sessionId": OLD,
             "cwd": self.project},
            {"kind": "background", "id": NEW[:8], "name": "next", "status": "idle", "state": "done",
             "pid": 101, "sessionId": NEW, "cwd": self.project},
        )
        self.aimost()
        rc, out, err = run(idle.main, "ls")
        self.assertEqual(rc, 0, err)
        old = next(l for l in out.splitlines() if l.startswith("worker"))
        self.assertIn("superseded → %s" % NEW, old)
        rc, out, err = run(idle.main, "once")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.aimost_calls(), [])
        self.assertIn("skip worker: superseded → %s" % NEW, self.log("idle"))

    def test_idle_once_acts_as_usual_without_the_record(self):
        self.usage(OLD)
        self.aimost()
        rc, out, err = run(idle.main, "once")
        self.assertEqual(rc, 0, err)
        calls = self.aimost_calls()
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0][:4], ["aimost", "inbox", "put", "worker"])

    def test_idle_once_acts_on_the_old_one_when_the_new_is_not_live(self):
        self.usage(OLD)
        self.continued()
        self.with_rows({"kind": "interactive", "name": "worker", "status": "idle", "pid": 100, "sessionId": OLD,
                        "cwd": self.project})
        self.aimost()
        rc, out, err = run(idle.main, "ls")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("superseded", out)
        rc, out, err = run(idle.main, "once")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.aimost_calls()), 1)


class Actions(World):
    def test_delivery_and_pane_typing_do_not_touch_a_superseded_row(self):
        self.continued()
        self.aimost()
        old = next(r for r in claude.live() if r["sessionId"] == OLD)
        self.assertEqual(old.get("superseded_in"), NEW)
        cfg = aia_config.load()
        self.assertEqual(deliver.deliver(cfg, old, "hello", lambda m: None), "")
        self.assertFalse(deliver.type_into(cfg, old, ["/compact focus"], lambda m: None))
        self.assertEqual(self.aimost_calls(), [])
        self.assertFalse(any("send-keys" in c for c in self.calls("tmux")))

    def test_sleep_skips_a_superseded_role(self):
        self.pin(OLD)
        self.named(OLD, "worker")
        self.continued()
        recipe.record(aia_config.load(), OLD, self.project, None, "background", {})
        self.with_rows(
            {"kind": "interactive", "name": "worker", "status": "idle", "pid": 100, "sessionId": OLD,
             "cwd": self.project},
            {"kind": "interactive", "name": "next", "status": "busy", "pid": 101, "sessionId": NEW,
             "cwd": self.project},
        )
        self.aimost()
        os.environ["AIA_NOW"] = str(time.mktime((2026, 12, 26, 3, 30, 0, 0, 0, -1)))
        rc, out, err = run(sleep.main, "ls")
        self.assertEqual(rc, 0, err)
        line = next(l for l in out.splitlines() if l.startswith("worker"))
        self.assertIn("superseded → %s" % NEW, line)
        rc, out, err = run(sleep.main, "once")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.aimost_calls(), [])
        self.assertIn("skip worker: superseded → %s" % NEW, self.log("sleep"))

    def pin(self, sid):
        self.write(self.pins(sid), os.path.join(self.project, "worker") + "\n")

    def test_background_relaunch_refuses_a_superseded_session(self):
        self.continued()
        cfg = aia_config.load()
        logs = []
        self.assertEqual(compact.relaunch_bg(cfg, OLD, self.project, "worker", "/wake-up", logs.append), "")
        self.assertIn("superseded", " ".join(logs))
        self.assertFalse(any("--resume" in c and OLD in c for c in self.calls("claude")))


if __name__ == "__main__":
    unittest.main()
