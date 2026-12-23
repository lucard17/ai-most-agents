"""session — the one domain of a named session: harness detection, the Session facade and `aia session move`."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import stat
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import cli, config, home, recipe, session, session_edit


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

    def test_name_of_sid_uses_the_recipe_then_the_harness_map_then_the_title(self):
        recipe._write({"name": "s1", "session_id": SID, "cwd": self.project, "launcher": "claude-pa"})
        self.assertEqual(session.name_of_sid(SID), "s1")
        self.assertEqual(session.of_sid(SID).name, "s1")
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"cx-role": "aa000000-0000-0000-0000-000000000001"}))
        self.assertEqual(session.name_of_sid("aa000000-0000-0000-0000-000000000001"), "cx-role")
        t = "bb000000-0000-0000-0000-000000000002"
        self.named(t, "by-title")
        self.assertEqual(session.name_of_sid(t), "by-title")
        self.assertEqual(session.name_of_sid(""), "")
        self.assertIsNone(session.of_sid("cc000000-0000-0000-0000-000000000003"))

    def test_roles_returns_each_harness_wake_list_and_nothing_for_claude(self):
        self.assertIn("mc-role", session.roles("mcode"))
        self.assertIn("cx-role", session.roles("codex"))
        self.assertIn("oc-role", session.roles("opencode"))
        self.assertEqual(session.roles("claude"), {})
        self.assertEqual(session.roles("nope"), {})

    def test_recipe_names_and_ephemeral_names_read_the_data_dir(self):
        recipe._write({"name": "s1", "session_id": SID, "cwd": self.project, "launcher": "claude-pa"})
        recipe._write({"name": "s2", "cwd": self.project, "ephemeral": True})
        self.assertIn("s1", session.recipe_names())
        self.assertIn("s2", session.recipe_names())
        self.assertIn("s2", session.ephemeral_names())
        self.assertNotIn("s1", session.ephemeral_names())

    def test_on_start_moves_the_home_pin_after_clear_and_pins_a_launcher_home(self):
        os.makedirs(os.path.dirname(self.pins(SID)), exist_ok=True)
        self.write(self.pins(SID), "work/home\n")
        recipe._write({"name": "s3", "session_id": SID, "cwd": self.project, "launcher": "claude-pa"})
        new = "dd000000-1111-2222-3333-444444444444"
        self.named(new, "s3")
        self.assertFalse(session.on_start(self.cfg, new, "clear", {}))
        self.assertTrue(os.path.exists(self.pins(new)))
        self.assertFalse(os.path.exists(self.pins(SID)))
        fresh = "ee000000-1111-2222-3333-444444444444"
        target = os.path.join(self.tmp, "launch-home")
        self.assertTrue(session.on_start(self.cfg, fresh, "", {"AIA_HOME_PIN": target}))
        self.assertEqual(home.home_of(self.cfg, fresh), target)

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
