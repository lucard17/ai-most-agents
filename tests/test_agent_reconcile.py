"""The pass's `desired` step: `aia agent reconcile` = `aia dispatch once` + manifests (docs/agent.md, Reconcile)."""

import io
import json
import os
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import agent, cli_agent, config, dispatch, idle, limits, locks, recipe, session, sessions, sleep


def run(fn, *a):
    o = io.StringIO()
    with redirect_stdout(o), redirect_stderr(io.StringIO()):
        rc = fn(*a)
    return rc, o.getvalue()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        os.environ["HOME"] = os.path.join(self.tmp, "home")
        os.makedirs(os.environ["HOME"])
        self.dir = os.path.join(self.tmp, "agents")
        self.live = set()
        self.ups = []
        self.up_rc = 0

    def conf(self, **agent_cfg):
        self.config({"agent": dict(dirs=[self.dir], **agent_cfg)}, user=True)
        return config.load(self.project)

    def man(self, name, **kw):
        self.write(os.path.join(self.dir, name, "agent.json"), json.dumps(dict(version=1, **kw)))

    def patches(self):
        def fake_up(argv):
            self.ups.append(argv)
            return self.up_rc
        live = lambda n, cfg=None: type("S", (), {"live": ({"status": "idle"} if n in self.live else None)})()
        return (unittest.mock.patch.object(session, "Session", side_effect=live),
                unittest.mock.patch.object(sessions, "up", side_effect=fake_up),
                unittest.mock.patch.object(recipe, "read", side_effect=lambda n: {"cwd": "/x"} if n in self.recipes else None))

    recipes = ()

    def go(self, cfg, dry=False, now=1000.0):
        a, b, c = self.patches()
        with a, b, c:
            return run(agent.reconcile_pass, cfg, dry, now)


class Desired(Base):
    recipes = {"a", "b", "c", "d"}

    def test_report_mode_never_raises(self):
        cfg = self.conf()
        self.man("a", state="running")
        _rc, out = self.go(cfg)
        self.assertEqual(self.ups, [])
        self.assertIn("a: would raise", out)

    def test_apply_raises_a_stopped_running_agent_once(self):
        cfg = self.conf(reconcile="apply")
        self.man("a", state="running")
        rc, out = self.go(cfg)
        self.assertEqual(self.ups, [["a"]])
        self.assertIn("a: raised", out)

    def test_live_agent_is_left_alone(self):
        cfg = self.conf(reconcile="apply")
        self.man("a", state="running")
        self.live.add("a")
        self.go(cfg)
        self.assertEqual(self.ups, [])

    def test_no_recipe_is_reported_not_raised(self):
        cfg = self.conf(reconcile="apply")
        self.man("z", state="running")
        _rc, out = self.go(cfg)
        self.assertEqual(self.ups, [])
        self.assertIn("z: no recipe", out)

    def test_at_most_max_raises_per_pass(self):
        cfg = self.conf(reconcile="apply", reconcile_max=2)
        for n in "abc":
            self.man(n, state="running")
        _rc, out = self.go(cfg)
        self.assertEqual(len(self.ups), 2)
        self.assertIn("over agent.reconcile_max", out)

    def test_a_failed_raise_backs_off(self):
        cfg = self.conf(reconcile="apply", reconcile_backoff=600)
        self.man("a", state="running")
        self.up_rc = 1
        _rc, out = self.go(cfg, now=1000.0)
        self.assertIn("raise failed", out)
        self.go(cfg, now=1300.0)
        self.assertEqual(len(self.ups), 1)                      # still inside the pause
        _rc, out = self.go(cfg, now=1700.0)
        self.assertEqual(len(self.ups), 2)                      # pause over: tried again
        a, b, c = self.patches()
        with a, b, c:
            self.assertEqual(agent.reconcile_verdict(cfg, "a", False, 1800.0)["verdict"], "backoff")

    def test_a_busy_session_lock_skips_the_agent(self):
        cfg = self.conf(reconcile="apply")
        self.man("a", state="running")
        with unittest.mock.patch.object(locks, "session", side_effect=locks.Busy("session-a")):
            _rc, out = self.go(cfg)
        self.assertEqual(self.ups, [])
        self.assertIn("a: busy this pass", out)

    def test_another_place_is_not_here(self):
        cfg = self.conf(reconcile="apply")
        self.man("a", state="running", place="vm-1")
        _rc, out = self.go(cfg)
        self.assertEqual(self.ups, [])
        self.assertIn("a: not here", out)

    def test_state_off_and_live_is_reported_never_closed(self):
        cfg = self.conf(reconcile="apply")
        self.man("a", state="off")
        self.live.add("a")
        with unittest.mock.patch.object(sessions, "close") as closed:
            _rc, out = self.go(cfg)
        closed.assert_not_called()
        self.assertIn("a: should be off", out)

    def test_dry_run_never_raises_even_in_apply_mode(self):
        cfg = self.conf(reconcile="apply")
        self.man("a", state="running")
        _rc, out = self.go(cfg, dry=True)
        self.assertEqual(self.ups, [])
        self.assertIn("a: would raise", out)

    def test_an_agent_without_state_is_not_managed(self):
        cfg = self.conf(reconcile="apply")
        self.man("a")
        self.go(cfg)
        self.assertEqual(self.ups, [])
        self.assertEqual(agent._reconcile_line(cfg, "a", False), "not managed")


class Sleep(Base):
    def test_sleep_false_skips_that_agent_only(self):
        cfg = self.conf()
        self.man("quiet", sleep=False)
        self.man("loud", sleep=True)
        rows = [{"name": n} for n in ("quiet", "loud", "plain")]
        h = unittest.mock.MagicMock()
        h.supports.return_value = True
        h.name = "claude"
        h.sleep_roles.return_value = rows
        with unittest.mock.patch.dict(sleep.harness.REGISTRY, {"claude": h}, clear=True):
            names = [r["name"] for r in sleep.roles(cfg)]
        self.assertEqual(names, ["loud", "plain"])


class Entry(Base):
    def test_dispatch_once_and_agent_reconcile_run_the_same_steps(self):
        self.conf()
        outs = []
        for fn in (lambda: dispatch.main(["once", "--dry-run", "--json"]),
                   lambda: cli_agent.main(["reconcile", "--dry-run", "--json"])):
            with unittest.mock.patch.object(idle, "_pass", return_value=0), \
                 unittest.mock.patch.object(sleep, "_pass", return_value=0):
                _rc, out = run(fn)
            outs.append(list(json.loads(out)["steps"]))
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(outs[0], ["limits", "idle", "sleep", "ask", "fallback", "desired", "ready", "tasks"])
        self.assertEqual(dispatch.STEPS[-1], "tasks")

    def test_ls_and_show_carry_the_desired_state(self):
        cfg = self.conf()
        self.man("a", state="running")
        with unittest.mock.patch.object(session, "Session", side_effect=lambda n, cfg=None: type("S", (), {"live": None})()):
            rows = {r["name"]: r for r in (agent.row(cfg, n, set()) for n in agent.names(cfg)) if r}
            self.assertEqual(rows["a"]["desired"], "running")
            self.assertIn(agent._reconcile_line(cfg, "a", False), ("no recipe", "would raise"))
