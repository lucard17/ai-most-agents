"""aia forget — removing names from the panel's known-agents registry (the tree stops showing them as «не запущен»)."""

import io
import os
import sqlite3
import unittest
from contextlib import redirect_stdout

from helpers import Isolated

from aia import cli_forget, recipe


def run(argv):
    out = io.StringIO()
    with redirect_stdout(out):
        rc = cli_forget.main(list(argv))
    return rc, out.getvalue()


class T(Isolated):
    def setUp(self):
        super().setUp()
        self.db = os.path.join(self.tmp, "panel.db")
        os.environ["AIA_PANEL_DB"] = self.db
        self.addCleanup(os.environ.pop, "AIA_PANEL_DB", None)
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE agents(name TEXT PRIMARY KEY, seen INTEGER NOT NULL DEFAULT 0, category TEXT, pos INTEGER)")
        con.executemany("INSERT INTO agents(name,seen) VALUES(?,1)",
                        [("mp-harness-worker-40",), ("mp-harness-worker-41",), ("deployer",)])
        con.commit()
        con.close()

    def names(self):
        con = sqlite3.connect(self.db)
        try:
            return sorted(n for (n,) in con.execute("SELECT name FROM agents"))
        finally:
            con.close()

    def test_forget_by_name_and_by_glob_with_dry_run(self):
        rc, out = run(["deployer"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.names(), ["mp-harness-worker-40", "mp-harness-worker-41"])
        rc, out = run(["--match", "mp-harness-worker-*", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("worker-40", out)
        self.assertEqual(len(self.names()), 2)                 # dry removes nothing
        rc, out = run(["--match", "mp-harness-worker-*"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.names(), [])

    def test_a_name_known_only_by_its_recipe_is_matched_too(self):
        recipe._write({"name": "mp-harness-worker-42", "session_id": "7f9c0e8e-2e1c-4b7d-8a1c-112233445566",
                       "cwd": self.project, "args": []})
        self.assertIn("mp-harness-worker-42", cli_forget.known(self.db))
        rc, out = run(["--match", "mp-harness-worker-4*", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("worker-42", out)

    def test_stopped_skips_a_live_session(self):
        self.world["agents"] = [{"id": "a1", "sessionId": "11111111-2222-3333-4444-555555555555",
                                 "name": "mp-harness-worker-41", "kind": "interactive", "status": "idle",
                                 "pid": 500, "cwd": self.project}]
        self.save_world()
        rc, out = run(["--match", "mp-harness-worker-*", "--stopped"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.names(), ["deployer", "mp-harness-worker-41"])

    def test_forget_keeps_the_recipe_and_an_empty_match_says_so(self):
        recipe._write({"name": "mp-harness-worker-40", "session_id": "7f9c0e8e-2e1c-4b7d-8a1c-112233445566",
                       "cwd": self.project, "args": []})
        run(["mp-harness-worker-40"])
        self.assertTrue(os.path.exists(recipe.path("mp-harness-worker-40")))   # the recipe stays for history/usage
        rc, out = run(["--match", "no-such-*"])
        self.assertEqual(rc, 1)
        self.assertIn("nothing to forget", out)
