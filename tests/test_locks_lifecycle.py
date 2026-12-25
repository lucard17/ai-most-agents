"""Locks on the lifecycle commands (restart, up, close) and the recipe / session-settings read-modify-write."""

import contextlib
import io
import os

from helpers import Isolated

from aia import locks, recipe, restart, session_settings, sessions
from test_locks import HOLD, child


class Commands(Isolated):
    def setUp(self):
        super().setUp()
        for m in (restart, sessions):
            self.addCleanup(setattr, m, "LOCK_WAIT", m.LOCK_WAIT)
            m.LOCK_WAIT = 0.3

    def hold(self, name):
        p = child(HOLD, "session-" + name, "30")
        self.assertEqual(p.stdout.readline().strip(), "ready")

        def done():
            p.kill()
            p.wait()
            p.stdout.close()
            p.stderr.close()
        self.addCleanup(done)

    def call(self, fn, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = fn(*args)
        return rc, err.getvalue()

    def test_restart_run_of_a_held_session_exits_3_with_the_holder(self):
        self.hold("x")
        rc, err = self.call(restart.main, ["run", "x"])
        self.assertEqual(rc, 3)
        self.assertIn("busy", err)
        self.assertIn("restart of X", err)

    def test_restart_run_with_provider_of_a_held_session_exits_3(self):
        self.hold("x")
        rc, err = self.call(restart.main, ["run", "x", "--provider", "go"])
        self.assertEqual(rc, 3)
        self.assertIn("restart of X", err)

    def test_up_of_a_held_session_exits_3(self):
        self.hold("x")
        rc, err = self.call(sessions.up, ["x"])
        self.assertEqual(rc, 3)
        self.assertIn("restart of X", err)

    def test_close_of_a_held_session_exits_3(self):
        self.hold("x")
        rc, err = self.call(sessions.close, ["x", "--yes"])
        self.assertEqual(rc, 3)
        self.assertIn("restart of X", err)

    def test_another_session_is_not_blocked(self):
        self.hold("y")
        rc, err = self.call(sessions.close, ["x", "--yes"])
        self.assertNotEqual(rc, 3)

    def test_the_provider_path_holds_one_lock_across_the_nested_run(self):
        seen = []
        orig = restart._run
        restart._run = lambda *a, **k: (seen.append(locks.holder("session-x")), 0)[1]
        self.addCleanup(setattr, restart, "_run", orig)
        rc, _ = self.call(restart._run_with_provider, "x", False, 0, "", None, False)
        self.assertEqual(rc, 0)
        self.assertEqual(seen[0]["what"], "restart of x")


BUMP_RECIPE = """
import sys
from aia import recipe
from aia import locks
for i in range(15):
    with locks.held("recipe-r", 20):          # the same key the recipe writers take
        rec = recipe.read("r")
        rec["n"] = rec.get("n", 0) + 1
        recipe._write(rec)
"""


class Writes(Isolated):
    def test_parallel_recipe_updates_lose_nothing(self):
        recipe._write({"name": "r", "cwd": "/tmp", "session_id": "s"})
        ps = [child(BUMP_RECIPE, str(i)) for i in range(4)]
        for p in ps:
            p.wait()
            self.assertEqual(p.returncode, 0, p.stderr.read())
            p.stdout.close()
            p.stderr.close()
        self.assertEqual(recipe.read("r")["n"], 60)
        left = [f for f in os.listdir(os.path.dirname(recipe.path("r"))) if f.endswith(".tmp") or f.startswith(".aia-tmp")]
        self.assertEqual(left, [])

    def test_recipe_file_format_is_kept(self):
        p = recipe._write({"name": "r", "cwd": "/tmp", "session_id": "s", "note": "привет"})
        with open(p, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('\n "note": "привет"', text)
        self.assertTrue(text.endswith("}\n"))

    def test_set_field_waits_for_the_recipe_lock(self):
        recipe._write({"name": "r", "cwd": "/tmp", "session_id": "s"})
        p = child(HOLD, "recipe-r", "30")
        self.assertEqual(p.stdout.readline().strip(), "ready")
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close(), p.stderr.close()))
        orig = locks.held
        locks.held = lambda key, wait=30.0, what="": orig(key, 0.2, what)
        self.addCleanup(setattr, locks, "held", orig)
        with self.assertRaises(locks.Busy):
            recipe.set_field("r", "args", "--x")
