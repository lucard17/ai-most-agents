"""sleep-timer spec: the night pass over roles with a persistent work home (window, one run per night, nudge or rise)."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import Isolated

from aia import codex, config as aia_config, mcode, recipe, sleep

SID = "aaaaaaaa-1111-2222-3333-444444444444"
SID2 = "bbbbbbbb-1111-2222-3333-444444444444"
SID3 = "cccccccc-1111-2222-3333-444444444444"


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = sleep.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def at(h: int, m: int, day: int = 20) -> float:
    return time.mktime((2026, 12, day, h, m, 0, 0, 0, -1))


class Window(unittest.TestCase):
    def test_inside_and_before_the_window(self):
        win = sleep.parse_window("03:00-05:00")
        self.assertTrue(sleep.in_window(at(3, 0), win))
        self.assertTrue(sleep.in_window(at(4, 59), win))
        self.assertFalse(sleep.in_window(at(2, 59), win))
        self.assertFalse(sleep.in_window(at(5, 0), win))

    def test_a_window_crossing_midnight_keeps_the_start_date_as_the_night(self):
        win = sleep.parse_window("23:00-01:00")
        self.assertTrue(sleep.in_window(at(23, 30), win))
        self.assertTrue(sleep.in_window(at(0, 30), win))
        self.assertFalse(sleep.in_window(at(1, 0), win))
        self.assertEqual(sleep.night_key(at(0, 30, day=20), win), "2026-12-19")
        self.assertEqual(sleep.night_key(at(23, 30, day=20), win), "2026-12-20")

    def test_a_bad_window_is_refused(self):
        for bad in ("", "not a window", "25:00-05:00", "03:00-03:00"):
            with self.assertRaises(ValueError):
                sleep.parse_window(bad)


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self._path, self._aimost = os.environ.get("PATH"), os.environ.get("AIA_AIMOST")
        os.environ["PATH"] = os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"])
        os.environ["AIA_AIMOST"] = "-"
        os.environ["AIA_NOW"] = str(at(3, 30))
        self.night()

    def tearDown(self):
        for k, v in (("PATH", self._path), ("AIA_AIMOST", self._aimost)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def night(self, ts=None):
        os.environ["AIA_NOW"] = str(at(3, 30) if ts is None else ts)

    def pin(self, sid, name="home"):
        p = os.path.join(self.tmp, "data", "pins", sid)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(os.path.join(self.project, name) + "\n")
        return os.path.join(self.project, name)

    def live(self, name, sid, status="idle", kind="interactive"):
        self.load_world()
        rows = [r for r in self.world.get("agents", []) if r.get("name") != name]
        rows.append({"id": sid[:8], "sessionId": sid, "name": name, "kind": kind, "status": status,
                     "state": "done" if kind == "background" else None, "cwd": self.project})
        self.world["agents"] = rows
        self.save_world()

    def fake_aimost(self, rc=0):
        p = os.path.join(self.tmp, "fake-aimost")
        with open(p, "w") as f:
            f.write("#!%s\nimport json, os, sys\nT = os.environ['AIA_TEST_DIR']\n"
                    "open(os.path.join(T, 'aimost-calls'), 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                    "sys.exit(%d)\n" % (sys.executable, rc))
        os.chmod(p, 0o755)
        os.environ["AIA_AIMOST"] = p

    def _json(self, path):
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def aimost_calls(self):
        p = os.path.join(self.tmp, "aimost-calls")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(l) for l in f]

    def recipe_of(self, name, sid):
        self.named(sid, name)
        recipe.record(aia_config.load(), sid, self.project, None, "background", {})

    def done(self):
        return self._json(os.path.join(self.tmp, "data", "sleep", "done.json")) or {}

    def log(self):
        p = os.path.join(self.tmp, "state", "sleep.log")
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as f:
            return f.read()


class Pass(Base):
    def test_outside_the_window_nothing_happens(self):
        self.pin(SID)
        self.live("worker", SID)
        self.fake_aimost()
        self.night(at(21, 0))
        rc, out, _ = run("once")
        self.assertEqual((rc, out), (0, ""))
        self.assertEqual(self.aimost_calls(), [])
        self.assertEqual(self.done(), {})

    def test_a_live_idle_claude_role_is_nudged_through_the_dispatcher_once_a_night(self):
        self.pin(SID)
        self.live("worker", SID)
        self.fake_aimost()
        rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        calls = self.aimost_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], ["inbox", "put", "worker"])
        self.assertIn("/ai-most-agents:sleep", calls[0][3])
        self.assertIn(["--from", "aia-sleep", "--kind", "message"], [calls[0][4:8]])
        self.assertEqual(self.done(), {"worker": "2026-12-20"})
        self.assertIn("nudge via aimost", out)
        run("once")
        self.assertEqual(len(self.aimost_calls()), 1)                       # one run per night
        self.night(at(3, 30, day=21))                                        # next night — again
        run("once")
        self.assertEqual(len(self.aimost_calls()), 2)

    def test_a_busy_role_is_skipped_and_tried_again_when_idle(self):
        self.pin(SID)
        self.live("worker", SID, status="working")
        self.fake_aimost()
        run("once")
        self.assertEqual(self.aimost_calls(), [])
        self.assertEqual(self.done(), {})
        self.assertIn("skip worker", self.log())
        self.live("worker", SID, status="idle")
        run("once")
        self.assertEqual(len(self.aimost_calls()), 1)

    def test_a_closed_claude_role_is_resumed_with_the_sleep_skill(self):
        self.recipe_of("worker", SID)
        self.pin(SID)
        self.write(os.environ["AIA_MCODE_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "worker"\nadapter = "claude"\nrelaunch = "on"\n')
        self.load_world()
        self.world["agents"] = []
        self.save_world()
        rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual(len(resumes), 1)
        self.assertEqual(resumes[0][-1], "/ai-most-agents:sleep")
        self.assertIn("resumed", out)
        self.assertEqual(self.done(), {"worker": "2026-12-20"})

    def test_a_closed_claude_role_without_relaunch_on_is_not_raised(self):
        self.recipe_of("worker", SID)
        self.pin(SID)
        self.write(os.environ["AIA_MCODE_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "worker"\nadapter = "claude"\n')
        self.load_world()
        self.world["agents"] = []
        self.save_world()
        rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertEqual([c for c in self.calls("claude") if "--resume" in c], [])
        self.assertEqual(self.done(), {})
        self.assertIn("relaunch is not on", self.log())

    def test_a_role_without_a_home_pin_is_not_slept(self):
        self.named(SID, "worker")
        recipe.record(aia_config.load(), SID, self.project, None, "background", {})
        self.live("worker", SID)
        self.fake_aimost()
        run("once")
        self.assertEqual(self.aimost_calls(), [])

    def test_a_bad_window_configuration_is_a_usage_error(self):
        self.config({"sleep": {"window": "nightly"}})
        rc, out, _ = run("once")
        self.assertEqual(rc, 2)
        self.assertIn("sleep.window", out)

    def test_ls_lists_the_roles_with_a_persistent_home(self):
        self.pin(SID)
        self.live("worker", SID)
        rc, out, _ = run("ls")
        self.assertEqual(rc, 0)
        self.assertIn("worker", out)
        self.assertIn("live, idle", out)


class McodeRole(Base):
    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_MCODE_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "mc-role"\nadapter = "mcode"\nrelaunch = "on"\n'
                   'args = ["--cwd", "%s", "--no-ptc", "--permission", "full", "--model", "minimax/M"]\n' % self.project)
        self.write(os.environ["AIA_MCODE_SESSIONS"], json.dumps({"mc-role": SID2}))
        self.pin(SID2, "mc-home")
        self.bin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.bin)
        self.mcode_bin = os.path.join(self.bin, "mcode")
        self.write(self.mcode_bin, "#!%s\nimport json, os, sys\n"
                   "open(os.path.join(os.environ['AIA_TEST_DIR'], 'mcode-calls'), 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                   % sys.executable)
        os.chmod(self.mcode_bin, 0o755)
        os.environ["PATH"] = self.bin + os.pathsep + os.environ["PATH"]

    def mcode_calls(self, wait=2.0):
        p = os.path.join(self.tmp, "mcode-calls")
        end = time.time() + wait
        while time.time() < end:
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    return [json.loads(l) for l in f]
            time.sleep(0.02)
        return []

    def test_a_live_idle_mcode_role_is_nudged_through_the_dispatcher(self):
        self.fake_aimost()
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@1", "pid": 1}]), \
                mock.patch.object(mcode, "status", return_value=("idle", "stop")):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        calls = self.aimost_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], ["inbox", "put", "mc-role"])
        self.assertIn("/sleep", calls[0][3])
        self.assertEqual(self.done(), {"mc-role": "2026-12-20"})

    def test_a_busy_mcode_role_is_skipped(self):
        self.fake_aimost()
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@1", "pid": 1}]), \
                mock.patch.object(mcode, "status", return_value=("busy", "turn in progress")):
            run("once")
        self.assertEqual(self.aimost_calls(), [])
        self.assertEqual(self.done(), {})

    def test_a_closed_mcode_role_runs_mcode_exec_detached(self):
        with mock.patch.object(mcode, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        calls = self.mcode_calls()
        self.assertEqual(len(calls), 1)
        c = calls[0]
        self.assertEqual(c[:1], ["exec"])
        self.assertIn(["--cwd", self.project], [c[i:i + 2] for i in range(len(c) - 1)])
        self.assertIn(["--session", SID2], [c[i:i + 2] for i in range(len(c) - 1)])
        self.assertEqual(c[-1], "/sleep")
        self.assertIn("mcode exec", out)
        self.assertEqual(self.done(), {"mc-role": "2026-12-20"})

    def test_a_stale_claude_recipe_does_not_shadow_the_mcode_role(self):
        """A role moved from Claude to mcode still has an old Claude recipe: the wake list's adapter = mcode wins."""
        self.pin(SID3, "mc-home")
        self.recipe_of("mc-role", SID3)
        self.assertEqual([r["kind"] for r in sleep.roles(aia_config.load()) if r["name"] == "mc-role"], ["mcode"])
        with mock.patch.object(mcode, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.mcode_calls()), 1)
        self.assertEqual([c for c in self.calls("claude") if "--resume" in c], [])
        self.assertEqual(self.done(), {"mc-role": "2026-12-20"})

    def test_a_closed_role_with_relaunch_off_is_not_raised(self):
        self.write(os.environ["AIA_MCODE_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "mc-role"\nadapter = "mcode"\nargs = ["--cwd", "%s"]\n' % self.project)
        with mock.patch.object(mcode, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertEqual(self.mcode_calls(wait=0.2), [])
        self.assertEqual(self.done(), {})
        self.assertIn("relaunch is not on", self.log())


class CodexRole(Base):
    """A Codex role (`adapter = "codex"`): a live idle one is nudged in the inbox with `$ai-most-agents:sleep`; a
    closed one with `relaunch = "on"` runs `codex exec resume <id> $ai-most-agents:sleep` detached in its cwd."""

    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nrelaunch = "on"\n'
                   'args = ["-C", "%s", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox", '
                   '"-c", "model_context_window=872000"]\n' % self.project)
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"cx-role": SID3}))
        self.pin(SID3, "cx-home")
        self.bin = os.path.join(self.tmp, "fakebin")
        os.makedirs(self.bin)
        codex_bin = os.path.join(self.bin, "codex")
        self.write(codex_bin, "#!%s\nimport json, os, sys\n"
                   "open(os.path.join(os.environ['AIA_TEST_DIR'], 'codex-calls'), 'a').write("
                   "json.dumps({'argv': sys.argv[1:], 'role': os.environ.get('AIMOST_ROLE')}) + '\\n')\n"
                   % sys.executable)
        os.chmod(codex_bin, 0o755)
        os.environ["PATH"] = self.bin + os.pathsep + os.environ["PATH"]

    def codex_calls(self, wait=2.0):
        p = os.path.join(self.tmp, "codex-calls")
        end = time.time() + wait
        while time.time() < end:
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    return [json.loads(l) for l in f]
            time.sleep(0.02)
        return []

    def test_a_live_idle_codex_role_is_nudged_through_the_dispatcher(self):
        self.fake_aimost()
        with mock.patch.object(codex, "windows",
                               return_value=[{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}]), \
                mock.patch.object(codex, "status", return_value=("idle", "codex: idle 5 s")):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        calls = self.aimost_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], ["inbox", "put", "cx-role"])
        self.assertIn("$ai-most-agents:sleep", calls[0][3])
        self.assertEqual(calls[0][4:8], ["--from", "aia-sleep", "--kind", "message"])
        self.assertEqual(self.done(), {"cx-role": "2026-12-20"})
        self.assertIn("nudge via aimost", out)

    def test_a_busy_codex_role_is_skipped(self):
        self.fake_aimost()
        with mock.patch.object(codex, "windows",
                               return_value=[{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}]), \
                mock.patch.object(codex, "status", return_value=("busy", "codex: turn in progress")):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertEqual(self.aimost_calls(), [])
        self.assertEqual(self.done(), {})
        self.assertIn("skip cx-role", self.log())

    def test_a_closed_codex_role_runs_codex_exec_resume(self):
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        calls = self.codex_calls()
        self.assertEqual(len(calls), 1)
        c = calls[0]
        self.assertEqual(c["role"], "cx-role")
        argv = c["argv"]
        self.assertEqual(argv[:2], ["exec", "resume"])
        self.assertNotIn("--no-daemon", argv)
        self.assertNotIn("-C", argv)
        self.assertIn(["-c", "model_context_window=872000"], [argv[i:i + 2] for i in range(len(argv) - 1)])
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", argv)
        self.assertEqual(argv[-2:], [SID3, "$ai-most-agents:sleep"])
        self.assertIn("codex exec", out)
        self.assertEqual(self.done(), {"cx-role": "2026-12-20"})

    def test_a_closed_codex_role_with_relaunch_off_is_not_raised(self):
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s"]\n' % self.project)
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertEqual(self.codex_calls(wait=0.2), [])
        self.assertEqual(self.done(), {})
        self.assertIn("relaunch is not on", self.log())

    def test_a_codex_role_without_a_home_pin_is_not_slept(self):
        self.write(os.environ["AIA_CODEX_SESSIONS"], "{}")
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertEqual(self.codex_calls(wait=0.2), [])
        self.assertEqual(self.done(), {})

    def test_a_stale_claude_recipe_does_not_shadow_the_codex_role(self):
        """A role moved from Claude to Codex still has an old Claude recipe: the wake list's adapter = codex wins."""
        self.recipe_of("cx-role", SID3)
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.codex_calls()), 1)
        self.assertEqual([c for c in self.calls("claude") if "--resume" in c], [])
        self.assertEqual(self.done(), {"cx-role": "2026-12-20"})


class RegistryIterated(Base):
    """Roles and `ls` come from every harness of the registry that has the `sleep` capability."""

    def test_a_fake_harness_appears_in_roles_and_ls(self):
        from aia import harness

        class Fake(harness.Harness):
            name = "fake"
            caps = frozenset({"sleep"})

            def sleep_roles(self, cfg, exclude):
                return [{"name": "fk", "kind": "fake", "sid": "s", "cwd": "/", "home": "/fake-home"}]

            def sleep_state(self, cfg, r):
                return "fake-state"

            def sleep_act(self, cfg, r, dry, log):
                return True, "fake nudge"

        with mock.patch.dict(harness.REGISTRY, {"fake": Fake()}):
            cfg = aia_config.load()
            self.assertIn("fk", [r["name"] for r in sleep.roles(cfg)])
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                sleep.ls(cfg)
            self.assertIn("fake-state", out.getvalue())
            self.assertEqual(sleep._act(cfg, {"name": "fk", "kind": "fake"}, False, lambda m: None),
                             (True, "fake nudge"))
        self.assertNotIn("fk", [r["name"] for r in sleep.roles(aia_config.load())])

    def test_a_name_in_two_adapter_lists_follows_harness_of(self):
        from aia import harness
        seen = {}

        def roles_of(names):
            return lambda cfg: {n: {} for n in names}

        def sleep_roles_of(kind):
            def f(cfg, exclude):
                seen[kind] = set(exclude)
                return [] if "both" in exclude else [{"name": "both", "kind": kind}]
            return f

        with mock.patch.object(harness.REGISTRY["codex"], "roles", roles_of(["both"])), \
                mock.patch.object(harness.REGISTRY["opencode"], "roles", roles_of(["both"])), \
                mock.patch.object(harness.REGISTRY["mcode"], "roles", roles_of([])), \
                mock.patch.object(harness.REGISTRY["codex"], "sleep_roles", sleep_roles_of("codex")), \
                mock.patch.object(harness.REGISTRY["opencode"], "sleep_roles", sleep_roles_of("opencode")):
            kinds = [r["kind"] for r in sleep.roles(aia_config.load()) if r["name"] == "both"]
        self.assertEqual(kinds, ["codex"])                   # the earlier adapter wins, as harness.of decides


class ToolPath(unittest.TestCase):
    """The unit's bare PATH still has to find `claude`: the child's PATH gains the user tool dirs it lacks."""

    def test_ensure_path_appends_the_missing_existing_user_dirs(self):
        from aia import claude
        with mock.patch.object(claude, "user_path_dirs",
                               return_value=["/u/.local/bin", "/u/.local/share/mise/shims", "/u/absent"]), \
                mock.patch.object(os.path, "isdir", side_effect=lambda p: p != "/u/absent"):
            self.assertEqual(claude.ensure_path("/usr/bin:/u/.local/bin"),
                             "/usr/bin:/u/.local/bin:/u/.local/share/mise/shims")
            self.assertEqual(claude.ensure_path(""), "/u/.local/bin:/u/.local/share/mise/shims")

    def test_claude_run_gives_the_child_the_ensured_path(self):
        from aia import claude
        seen = {}

        def fake(argv, **kw):
            seen["env"] = kw.get("env") or {}
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(claude, "ensure_path", return_value="/usr/bin:/u/shims"), \
                mock.patch.object(claude.subprocess, "run", side_effect=fake):
            claude.run(["agents", "--json"], env={"PATH": "/usr/bin"})
        self.assertEqual(seen["env"]["PATH"], "/usr/bin:/u/shims")
        self.assertTrue(os.path.expanduser("~/.local/share/mise/shims") in claude.user_path_dirs())


if __name__ == "__main__":
    unittest.main()
