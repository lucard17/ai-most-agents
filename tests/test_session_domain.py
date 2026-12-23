"""session — the one domain of a named session: harness detection, the Session facade and `aia session move`."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import stat
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import cli, config, recipe, session, session_edit


def out_of(fn, *a):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = fn(*a)
    return rc, o.getvalue() + e.getvalue()


MC_WAKE = """\
[[entry]]
name = "mc-role"
adapter = "mcode"
args = ["--cwd", "{cwd}"]
"""

CX_WAKE = """\
[[entry]]
name = "cx-role"
adapter = "codex"
args = ["-C", "{cwd}"]
"""

OC_WAKE = """\
[[entry]]
name = "oc-role"
adapter = "opencode"
args = ["--cwd", "{cwd}"]
"""


class T(Isolated):
    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], MC_WAKE.format(cwd=self.project))
        self.write(os.environ["AIA_CODEX_WAKE_LIST"], CX_WAKE.format(cwd=self.project))
        self.write(os.environ["AIA_OPENCODE_WAKE_LIST"], OC_WAKE.format(cwd=self.project))
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        for n in ("claude-pa", "claude-pb"):
            p = os.path.join(self.bin, n)
            self.write(p, "#!/bin/sh\nexit 0\n")
            os.chmod(p, stat.S_IRWXU)
        old = os.environ["PATH"]
        os.environ["PATH"] = self.bin + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        self.config({"providers": {"pa": "claude-pa", "pb": "claude-pb"}}, user=True)
        self.cfg = config.load()

    def test_role_harness_names_the_adapter_of_each_wake_list_entry(self):
        self.assertEqual(session.role_harness(self.cfg, "mc-role"), "mcode")
        self.assertEqual(session.role_harness(self.cfg, "cx-role"), "codex")
        self.assertEqual(session.role_harness(self.cfg, "oc-role"), "opencode")
        self.assertEqual(session.role_harness(self.cfg, "no-such-role"), "")

    def test_harness_prefers_a_live_claude_row_over_a_role_entry(self):
        self.world["agents"] = [{"id": SID[:8], "sessionId": SID, "name": "mc-role", "kind": "interactive",
                                 "status": "idle", "pid": 100, "cwd": self.project}]
        self.save_world()
        self.assertEqual(session.live_harness(self.cfg, "mc-role"), "claude")
        self.assertEqual(session.harness(self.cfg, "mc-role"), "claude")
        self.assertEqual(session.harness(self.cfg, "cx-role"), "codex")
        self.assertEqual(session.harness(self.cfg, "nothing"), "")

    def test_session_facade_reads_the_recipe_and_live_state(self):
        recipe._write({"name": "s1", "session_id": SID, "cwd": self.project, "launcher": "claude-pa"})
        s = session.get("s1", self.cfg)
        self.assertEqual(s.recipe["name"], "s1")
        self.assertTrue(s.exists)
        self.assertIsNone(s.live)
        self.assertFalse(session.get("ghost", self.cfg).exists)

    def test_move_validates_and_dry_runs_like_set_provider_model(self):
        recipe._write({"name": "s1", "session_id": SID, "cwd": self.project, "launcher": "claude-pa",
                       "settings": {"model": "m-a"}})
        res = session.get("s1", self.cfg).move("pb", dry=True)
        self.assertEqual(res["errors"], {})
        self.assertEqual(res["applied"], {"provider": "pb", "model": None})
        self.assertIn("provider", res["restart"])
        self.assertEqual(recipe.read("s1")["launcher"], "claude-pa")        # dry: nothing written
        res = session.get("s1", self.cfg).move("nope", dry=True)
        self.assertIn("provider", res["errors"])
        self.assertEqual(res["applied"], {})

    def test_cli_session_move_prints_the_set_result(self):
        recipe._write({"name": "s1", "session_id": SID, "cwd": self.project, "launcher": "claude-pa"})
        rc, out = out_of(cli.main, ["session", "move", "s1", "pb", "--dry", "--json"])
        self.assertEqual(rc, 0, out)
        d = json.loads(out)
        self.assertEqual(d["applied"], {"provider": "pb", "model": None})
        rc, out = out_of(cli.main, ["session", "move", "s1", "pb", "--model", "m-x", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("(dry) provider = pb", out)
        self.assertIn("(dry) model = m-x", out)
        rc, out = out_of(cli.main, ["session", "move", "s1"])
        self.assertEqual(rc, 2)
        rc, out = out_of(cli.main, ["session", "move", "s1", "pb", "--model"])
        self.assertEqual(rc, 2)
        rc, out = out_of(cli.main, ["session", "move", "ghost", "pb"])
        self.assertEqual(rc, 1)
        self.assertIn("recipe", out)

    def test_session_forget_removes_the_name_from_the_panel_registry(self):
        db = os.path.join(self.tmp, "panel.db")
        os.environ["AIA_PANEL_DB"] = db
        self.addCleanup(os.environ.pop, "AIA_PANEL_DB", None)
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE agents(name TEXT PRIMARY KEY, seen INTEGER NOT NULL DEFAULT 0, category TEXT, pos INTEGER)")
        con.execute("INSERT INTO agents(name, seen) VALUES('s9', 1)")
        con.commit()
        con.close()
        self.assertEqual(session.get("s9", self.cfg).forget(), 1)
        con = sqlite3.connect(db)
        try:
            self.assertEqual(con.execute("SELECT count(*) FROM agents WHERE name='s9'").fetchone()[0], 0)
        finally:
            con.close()
