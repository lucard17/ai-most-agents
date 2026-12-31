"""restart spec. Oracle: agents-restart.test.sh (ls, ask, run background, run interactive, exit dialog)."""

from __future__ import annotations

import io
import sys
import unittest
import json
import time
import os
import shlex
from contextlib import redirect_stderr, redirect_stdout

from helpers import FAKE_TMUX, SCREEN_BUSY, SCREEN_EMPTY, Isolated

from aia import config, freshenv, recipe, restart

OLD = "aaaaaaaa-0000-0000-0000-000000000001"
NEW = "bbbbbbbb-0000-0000-0000-000000000002"
BG = "cccccccc-0000-0000-0000-000000000003"
TIERS = [["probe", 20, 35, 50]]
DIALOG_SCREEN = ("  Background work is running\n  The following will stop when you exit:\n"
                 "  scheduled task · alarm 07:13\n  ❯ 1. Exit and stop tasks\n")

# On Enter: "/exit" ends the claude process (or opens the exit dialog when world["withtasks"]); Enter in the dialog
# ends it; the return command brings the session back idle under a new id (unless world["no_comeback"]).
TMUX_HOOK = '''\
if args[:1] == ["send-keys"] and "-l" not in args and args[-1] == "Enter":
    import shutil
    sn, s, p = find_pane(target())
    if not p: sys.exit(1)
    typed = p.setdefault("typed", [])
    pending = ""
    for t in typed:
        pending = "" if t == "<ENTER>" else pending + t
    typed.append("<ENTER>")
    p.setdefault("keys", []).append("submit" if args[-2:] == ["C-x", "Enter"] else "enter")
    r = world.get("restart", {})
    def gone():
        shutil.rmtree(os.path.join(os.environ["AIA_PROC"], str(r["pid"])), ignore_errors=True)
        world["agents"] = [a for a in world["agents"] if a.get("pid") != r["pid"]]
    if pending == "/exit" and not r.get("no_exit"):
        if world.get("withtasks"):
            p["screen"] = r["dialog_screen"]
        else:
            gone()
    elif pending == "" and p.get("screen") == r.get("dialog_screen"):
        p["screen"] = r["empty_screen"]
        gone()
    elif pending.startswith("exec sh "):
        import shlex
        path = shlex.split(pending)[2]
        body = open(path).read()
        world.setdefault("scripts", []).append({"path": path, "body": body})
        if (" --resume " in body or " --session-id " in body) and not r.get("no_comeback"):
            world["agents"].append(r["comeback"])
    elif pending.startswith("cd ") and (" --resume " in pending or " --session-id " in pending) and not r.get("no_comeback"):
        world["agents"].append(r["comeback"])
    save(); sys.exit(0)
'''


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = restart.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class RestartWorld(Isolated):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.tmp, "fake_tmux.py"), "w") as f:
            head, rest = FAKE_TMUX.split('if args[:1] == ["send-keys"]:', 1)  # the hook needs `find_pane`
            f.write(head + TMUX_HOOK + 'if args[:1] == ["send-keys"]:' + rest)
        self.config({"restart": {"up_timeout": 1}, "context": {"tiers": TIERS}})
        self.wd = os.path.join(self.tmp, "work dir")
        os.makedirs(self.wd)
        tenv = {"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%5"}
        self.proc(5, 0, ["tmux", "-L", "x", "new-session", "-d"])
        self.proc(1, 5, ["/bin/bash"])
        self.proc(100, 1, ["/usr/bin/claude", "--dangerously-skip-permissions", "--agent", "probe-role", "-n", "probe",
                           "--settings", "/old/tiers.json", "--resume", "probe", "first prompt"], tenv, start="500")
        self.proc(101, 1, ["/usr/bin/claude", "-n", "probe"], tenv, start="600")
        self.proc(200, 1, ["/usr/bin/claude", "--bg", "--agent", "worker", "-n", "worker-1", "/inbox"])
        self.proc(201, 200, ["node", "playwright-mcp"])
        self.write(self.pins(OLD), "work/probe-home\n")
        self.write(self.pins(BG), "work/bg-home\n")
        self.world = {
            "agents": [
                {"kind": "interactive", "name": "probe", "status": "idle", "pid": 100, "sessionId": OLD, "cwd": self.wd},
                {"kind": "background", "id": "cccccccc", "name": "worker-1", "status": "idle", "state": "done",
                 "pid": 200, "sessionId": BG, "cwd": self.wd},
                {"kind": "interactive", "name": "worker-2", "status": "busy", "pid": 300, "sessionId": "S-3",
                 "cwd": self.wd},
            ],
            "tmux": {"zs1": {"panes": [{"id": "%5", "window": "probe", "title": "probe", "screen": SCREEN_EMPTY}]}},
            "restart": {"pid": 100, "dialog_screen": DIALOG_SCREEN, "empty_screen": SCREEN_EMPTY,
                        "comeback": {"kind": "interactive", "name": "probe", "status": "idle", "pid": 101,
                                     "sessionId": NEW, "cwd": self.wd}},
        }
        self.save_world()

    def edit(self, fn):
        self.load_world()
        fn(self.world)
        self.save_world()

    def status(self, name, st):
        def f(w):
            for a in w["agents"]:
                if a["name"] == name:
                    a["status"] = st
        self.edit(f)

    def typed(self):
        return self.load_world()["tmux"]["zs1"]["panes"][0].get("typed", [])

    def lines(self, raw=False):
        """Typed lines; a fresh-environment launch (`exec sh <script>`) is shown as the command it runs."""
        out, cur = [], ""
        for t in self.typed():
            if t == "<ENTER>":
                out.append(cur)
                cur = ""
            else:
                cur += t
        if raw:
            return out
        scripts = list(self.load_world().get("scripts", []))
        return [self.script_command(scripts.pop(0)["body"]) if l.startswith("exec sh ") and scripts else l
                for l in out]

    @staticmethod
    def script_command(body):
        last = shlex.split(body.strip().splitlines()[-1])
        assert last[:2] == ["exec", "env"] and last[-2] == "-ic", last
        inner = last[-1]
        cmd, _, tail = inner.rpartition("; exec ")
        return cmd

    def script_env(self, n=0):
        last = shlex.split(self.load_world()["scripts"][n]["body"].strip().splitlines()[-1])
        pairs = last[3:-3]
        return dict(p.split("=", 1) for p in pairs)

    def expected_back(self):
        cfg = config.load()
        st = json.dumps({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50", "AIA_CONTEXT_TIERS": "20 35 50"}},
                        separators=(",", ":"))
        self.assertEqual(cfg["context"]["tiers"], TIERS)
        return "cd %s && claude --dangerously-skip-permissions --agent probe-role -n probe --settings %s --resume %s" % (
            shlex.quote(self.wd), shlex.quote(st), OLD)

    def pin(self, sid):
        p = self.pins(sid)
        return self.read(p).strip() if os.path.exists(p) else None

    def answer(self, sid, *argv):
        self.named(sid, "probe")
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
        try:
            return run("answer", *argv)
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_ID")

    # ls

class Restart(RestartWorld):
    def test_ls_watch_pattern(self):  # oracle ls
        self.config({"restart": {"watch": ["playwright"]}})
        rc, out, _ = run("ls")
        self.assertEqual(rc, 0)
        rows = {l.split()[0]: l.split() for l in out.splitlines()[1:] if not l.startswith("with ")}
        self.assertEqual(rows["worker-1"][:3], ["worker-1", "background", "idle"])
        self.assertEqual(rows["worker-1"][-1], "playwright")
        self.assertEqual(rows["probe"][-1], "—")
        self.assertIn("with playwright: 1 of 3", out)

    def test_ls_without_watch_has_no_summary(self):
        rc, out, _ = run("ls")
        self.assertEqual(rc, 0)
        self.assertNotIn("with ", out)

    def test_run_flag_without_value_or_bad_wait_is_refused(self):
        for argv, msg in ((("run", "probe", "--wait", "abc"), "aia restart: --wait needs a number of seconds"),
                          (("run", "probe", "--provider", "--dry"), "aia restart: --provider needs a value"),
                          (("run", "probe", "--wait"), "aia restart: --wait needs a value")):
            rc, out, err = run(*argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn(msg, err)
            self.assertNotIn("aia restart run", out)

    # ask / answer
    def test_ask_idle_types_the_question(self):  # oracle ask
        rc, out, err = run("ask", "probe")
        self.assertEqual(rc, 0, err)
        q = self.lines()
        self.assertEqual(len(q), 1)
        self.assertIn("/self-compact", q[0])
        self.assertIn('aia restart answer yes|no "<why>"', q[0])
        _, out, _ = run("ls")
        self.assertIn("asked", [l for l in out.splitlines() if l.startswith("probe")][0])

    def test_ask_busy_refused(self):  # oracle ask busy
        rc, _, err = run("ask", "worker-2")
        self.assertEqual(rc, 1)
        self.assertIn("busy", err)
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.calls("claude")[1:], [])  # only `agents --json`

    def test_ask_waiting_refused(self):
        self.status("probe", "waiting")
        rc, _, err = run("ask", "probe")
        self.assertEqual(rc, 1)
        self.assertEqual(self.typed(), [])

    def test_ask_unknown_and_duplicate(self):
        self.assertEqual(run("ask", "nobody")[0], 1)
        self.edit(lambda w: w["agents"].append(dict(w["agents"][0], pid=102)))
        rc, _, err = run("ask", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("several", err)
        self.assertEqual(self.typed(), [])

    def test_session_declines(self):  # spec: session declines
        rc, _, err = self.answer(OLD, "no", "mid-migration")
        self.assertEqual(rc, 0, err)
        _, out, _ = run("ls")
        self.assertIn("no: mid-migration", [l for l in out.splitlines() if l.startswith("probe")][0])
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("mid-migration", err)
        self.assertEqual(self.typed(), [])

    def test_force_overrides_no(self):
        self.answer(OLD, "no", "mid-migration")
        rc, _, err = run("run", "probe", "--force")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines()[0], "/exit")

    def test_yes_allows_run(self):
        self.answer(OLD, "yes", "go")
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)

    def test_answer_usage(self):
        self.assertEqual(run("answer", "yes", "x")[0], 2)  # no CLAUDE_CODE_SESSION_ID
        self.assertEqual(self.answer(OLD, "maybe")[0], 2)
        self.assertEqual(run("bogus")[0], 2)
        self.assertEqual(run("run")[0], 2)

    # run — refusals
    def test_run_busy_refused(self):  # oracle run busy
        rc, _, _ = run("run", "worker-2")
        self.assertEqual(rc, 1)
        self.assertEqual(self.typed(), [])

    def test_became_busy_after_ask(self):  # spec: started working in between; oracle
        self.assertEqual(run("ask", "probe")[0], 0)
        n = len(self.typed())
        self.status("probe", "busy")
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("busy", err)
        self.assertEqual(len(self.typed()), n)

    def test_background_busy_not_stopped(self):
        self.edit(lambda w: w["agents"][1].update(state="working"))
        self.assertEqual(run("run", "worker-1")[0], 1)
        self.assertFalse([c for c in self.calls("claude") if c[1] == "stop"])

    def test_background_waiting_refused_at_once(self):
        self.edit(lambda w: w["agents"][1].update(status="waiting", state="waiting"))
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 1)
        self.assertIn("would cut its turn", err)
        self.assertFalse([c for c in self.calls("claude") if c[1] == "stop"])

    def test_force_restarts_a_busy_interactive_session(self):
        self.status("probe", "busy")
        rc, _, err = run("run", "probe", "--force")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines()[0], "/exit")

    def test_force_stops_a_busy_background_session(self):
        self.edit(lambda w: w["agents"][1].update(state="working"))
        rc, _, err = run("run", "worker-1", "--force")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c for c in self.calls("claude") if c[1] != "agents"][0], ["claude", "stop", "cccccccc"])

    def test_dry_refuses_a_busy_session_without_force(self):
        self.status("probe", "busy")
        rc, _, err = run("run", "probe", "--dry")
        self.assertEqual(rc, 1)
        self.assertIn("not idle", err)
        self.assertIn("--force", err)
        rc, out, err = run("run", "probe", "--dry", "--force")
        self.assertEqual(rc, 0, err)
        self.assertIn("would restart", out)

    def test_waiting_without_dialog_refused(self):
        self.status("probe", "waiting")
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("waiting for a human", err)
        self.assertEqual(self.typed(), [])

    def test_input_busy_refused(self):
        self.edit(lambda w: w["tmux"]["zs1"]["panes"][0].update(screen=SCREEN_BUSY))
        self.assertEqual(run("run", "probe")[0], 1)
        self.assertEqual(self.typed(), [])

    def test_pane_closing_with_session_refused(self):  # oracle: bash -ic without exec bash
        self.proc(1, 5, ["bash", "-ic", "claude -n probe"])
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("closes with the session", err)
        self.assertEqual(self.typed(), [])

    def test_exec_bash_parent_is_fine(self):
        self.proc(1, 5, ["bash", "-ic", "claude -n probe; exec bash"])
        self.assertEqual(run("run", "probe")[0], 0)

    def test_not_in_a_pane_refused(self):
        self.proc(100, 1, ["/usr/bin/claude", "-n", "probe"], {}, start="500")
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("claude --resume " + OLD, err)
        self.assertEqual(self.typed(), [])

    # run — background
    def test_background_stop_and_resume(self):  # spec: background; oracle
        rc, out, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        calls = [c for c in self.calls("claude") if c[1] != "agents"]
        self.assertEqual(calls[0], ["claude", "stop", "cccccccc"])
        self.assertEqual(calls[1][1], "--bg")
        self.assertEqual(calls[1][-3:], ["--resume", BG, "/wake-up"])
        self.assertIn("worker-1", calls[1])
        new = [a for a in self.load_world()["agents"] if a["name"] == "worker-1"][0]["sessionId"]
        self.assertEqual(self.pin(new), "work/bg-home")
        self.assertIsNone(self.pin(BG))
        self.assertIn("id %s → %s, pin: " % (BG, new), self.log("restart"))

    # run — interactive
    def test_interactive_exit_and_return(self):  # spec: return command; oracle run interactive
        rc, out, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines(), ["/exit", self.expected_back()])
        self.assertIn("id %s → %s" % (OLD, NEW), out)
        # /exit into Claude's input — submit (Ctrl+X Enter); the return command into the shell — a plain Enter
        self.assertEqual(self.load_world()["tmux"]["zs1"]["panes"][0]["keys"], ["submit", "enter"])

    def test_new_conversation_keeps_the_role_and_wakes_up(self):
        """`--new`: a fresh conversation (a new --session-id, no --resume) under the same role and settings; the pin
        follows the new id and /wake-up is typed after it by default."""
        import re
        rc, out, err = run("run", "probe", "--new")
        self.assertEqual(rc, 0, err)
        lines = self.lines()
        self.assertEqual(lines[0], "/exit")
        back = lines[1]
        self.assertRegex(back, r"^cd .* && claude --dangerously-skip-permissions --agent probe-role -n probe "
                               r"--settings .+ --session-id [0-9a-f-]{36}$")
        self.assertNotIn("--resume", back)
        self.assertEqual(lines[2:], ["/wake-up"])
        # the pin moved to the id the row reports back (the world's comeback NEW stands for the fresh conversation)
        self.assertEqual(self.pin(NEW), "work/probe-home")
        self.assertIsNone(self.pin(OLD))
        self.assertIn("id %s → %s, pin: " % (OLD, NEW), self.log("restart"))

    def test_new_conversation_refused_for_a_background_session(self):
        rc, _, err = run("run", "worker-1", "--new")
        self.assertEqual(rc, 2)
        self.assertIn("--new is for an interactive session", err)
        self.assertEqual(self.load_world()["agents"][1]["sessionId"], BG)

    def test_the_return_line_keeps_the_block_of_background_in_the_tab(self):
        self.config({"tab": {"block_bg": True}}, user=True)   # the helper turns it off for the exact-line tests
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines()[-1], self.expected_back().replace(
            "&& claude", "&& CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude", 1))

    def test_a_session_without_a_recipe_is_recorded_first_and_then_restarted(self):
        """The one place the live command line is read is the recorder: `run` records the recipe of a session that has none,
        then builds the return line from it."""
        from aia import recipe
        self.assertIsNone(recipe.read("probe"))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        rec = recipe.read("probe")
        self.assertEqual((rec["agent"], rec["args"]),
                         ("probe-role", ["--dangerously-skip-permissions", "--settings", "/old/tiers.json"]))
        self.assertEqual(self.lines()[-1], self.expected_back())

    def test_an_unreadable_recipe_is_not_overwritten_by_a_restart(self):
        p = recipe.path("probe")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write('{"user_set": ["cwd"], broken')
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("cannot be read", err)
        self.assertEqual(self.read(p), '{"user_set": ["cwd"], broken')
        self.assertFalse([c for c in self.calls("tmux") if "send-keys" in c and "/exit" in c])

    def test_pin_follows_new_id(self):  # oracle: pin moved, log line
        run("run", "probe")
        self.assertEqual(self.pin(NEW), "work/probe-home")
        self.assertIsNone(self.pin(OLD))
        self.assertIn("id %s → %s, pin: %s" % (OLD, NEW, os.path.join(self.project, "work/probe-home")),
                      self.log("restart"))

    def test_does_not_exit_in_time(self):
        self.edit(lambda w: w["restart"].update(no_exit=True))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("did not exit", err)
        self.assertEqual(self.lines(), ["/exit"])

    def test_does_not_come_back(self):
        self.edit(lambda w: w["restart"].update(no_comeback=True))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("not idle", err)
        self.assertEqual(self.pin(OLD), "work/probe-home")

    def test_exit_dialog_confirmed_and_alarms_reminded(self):  # oracle: exit dialog with alarms
        self.edit(lambda w: w.update(withtasks=True))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        lines = self.lines()
        self.assertEqual(lines[:3], ["/exit", "", self.expected_back()])
        self.assertEqual(self.load_world()["tmux"]["zs1"]["panes"][0]["keys"][:3], ["submit", "enter", "enter"])
        self.assertEqual(len(lines), 4)
        self.assertIn("alarm 07:13", lines[3])
        self.assertIn("set up again", lines[3])
        self.assertIn("Exit and stop tasks", self.log("restart"))

    def test_waiting_on_dialog_from_earlier_exit(self):
        self.status("probe", "waiting")
        self.edit(lambda w: w["tmux"]["zs1"]["panes"][0].update(screen=DIALOG_SCREEN))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines()[:2], ["", self.expected_back()])


class WrappedLaunch(RestartWorld):
    """A role launched through a wrapper that exports AIA_LAUNCHER (e.g. claude on another model inside a slot): the pane
    shell is above the wrapper, and the session comes back through the wrapper, not as plain claude (it would go to
    another model). Without AIA_LAUNCHER the wrapper is not repeated: see test_restart_provider."""

    def setUp(self):
        super().setUp()
        self.write(os.path.join(self.project, ".claude", "agents", "probe-role.md"),
                   "---\nname: probe-role\nlaunch: claude-local --wait --agent {role} -n {name}\n---\nx\n")
        tenv = {"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%5"}
        self.proc(1, 5, ["bash", "-ic", "cd /w && claude-local --wait --agent probe-role -n probe; exec bash"])
        self.proc(50, 1, ["bash", "/home/u/bin/gpu-slot", "run", "--wait", "--", "bash", "-c", "inner"])
        self.proc(100, 50, ["/usr/bin/claude", "--permission-mode", "default", "--agent", "probe-role", "-n", "probe",
                            "--resume", "probe"], dict(tenv, AIA_LAUNCHER="claude-local"), start="500")
        from test_restart_provider import on_path
        on_path(self, "claude-local")

    def test_comes_back_through_the_wrapper(self):
        self.config({"restart": {"up_timeout": 1, "fresh_env": False}, "context": {"tiers": TIERS}})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        back = self.lines()[-1]
        self.assertTrue(back.startswith("cd %s && claude-local --wait --agent probe-role -n probe "
                                        "--permission-mode default --settings " % shlex.quote(self.wd)), back)
        self.assertTrue(back.endswith("--resume " + OLD), back)

    def test_recipe_keeps_the_launcher(self):
        from aia import recipe
        recipe.record(config.load(), OLD, self.wd, 100, "interactive")
        rec = recipe.read("probe")
        self.assertEqual(rec["launcher"], "claude-local")
        self.assertTrue(rec["command"].startswith("cd %s && claude-local --wait " % shlex.quote(self.wd)), rec["command"])


class FreshEnvironmentWindow(unittest.TestCase):
    """The window of the model is a setting: a shell that has it (a container's pane shell) keeps it across a restart, the
    markers of Claude Code do not."""

    def build(self, fallback):
        from unittest import mock
        with mock.patch.object(freshenv, "manager_env", return_value={}):
            return freshenv.build({}, {"PATH": "/usr/bin"}, fallback)

    def test_window_of_the_shell_stays_and_markers_go(self):
        env = self.build({"HOME": "/h", "PATH": "/usr/bin", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000",
                          "CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDE_CODE_SESSION_ID": "x"})
        self.assertEqual(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS"), "200000")
        self.assertNotIn("CLAUDE_CODE_CHILD_SESSION", env)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", env)

    def test_plain_claude_still_does_not_get_it(self):
        env = freshenv.without_provider(self.build({"HOME": "/h", "PATH": "/usr/bin", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1"}))
        self.assertNotIn("CLAUDE_CODE_MAX_CONTEXT_TOKENS", env)


class FreshEnvironment(RestartWorld):
    """Live 2026-11-28: a restarted session inherited the pane shell's leaked PLAN_* and Claude Code's own
    CLAUDE_CODE_* markers (with CLAUDE_CODE_CHILD_SESSION the new session keeps no transcript)."""

    LEAK = {"PLAN_DB": "/stale/plan.db", "CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDECODE": "1",
            "CLAUDE_CODE_SESSION_ID": OLD, "HOME": "/old-home", "PATH": os.environ["PATH"]}
    MANAGER = {"HOME": "/home/u", "PATH": "/usr/bin:/bin", "WAYLAND_DISPLAY": "wayland-0", "LANG": "C.UTF-8"}

    def leak(self):
        tenv = dict({"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%5"}, TERM="xterm-ghostty")
        self.proc(1, 5, ["/bin/bash"], self.LEAK)
        self.proc(100, 1, ["/usr/bin/claude", "-n", "probe", "--resume", "probe"], dict(self.LEAK, **tenv), start="500")

    def test_manager_env_not_the_old_shell(self):
        self.leak()
        self.edit(lambda w: w.update(manager_env=self.MANAGER))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        env = self.script_env()
        self.assertEqual(env["HOME"], "/home/u")
        self.assertEqual(env["WAYLAND_DISPLAY"], "wayland-0")
        self.assertNotIn("PLAN_DB", env)
        self.assertFalse([k for k in env if k.startswith("CLAUDE")], env)
        # the terminal's own keys come from the pane
        self.assertEqual((env["TMUX_PANE"], env["TERM"]), ("%5", "xterm-ghostty"))
        # PATH is the session's own: the manager's has no tool managers, and `claude` needs them (live 2026-11-28)
        self.assertEqual(env["PATH"], freshenv.clean_path(self.LEAK["PATH"]))
        # the typed line is short: the script replaces the old shell
        raw = self.lines(raw=True)[-1]
        self.assertTrue(raw.startswith("exec sh "), raw)
        self.assertIn("-ic", self.load_world()["scripts"][0]["body"])

    def test_plugin_bin_dirs_of_the_old_session_are_dropped_from_path(self):
        # live 2026-11-28: the old session's PATH had ai-most/0.1.3/bin first; after an update the restarted session
        # still ran 0.1.3 (Claude Code adds the plugins' bin dirs itself, the current ones)
        stale = os.path.join(os.path.expanduser("~"), ".claude", "plugins", "cache", "m", "p", "0.1.3", "bin")
        self.LEAK = dict(self.LEAK, PATH=stale + os.pathsep + "/usr/local/bin:/usr/bin")
        self.leak()
        self.edit(lambda w: w.update(manager_env=self.MANAGER))
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.script_env()["PATH"], "/usr/local/bin:/usr/bin")

    def test_without_a_manager_claude_markers_still_dropped(self):
        self.leak()
        self.config({"restart": {"env_drop": ["PLAN_*"]}})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        env = self.script_env()
        self.assertEqual(env["HOME"], "/old-home")  # fallback: the shell's own
        self.assertNotIn("CLAUDE_CODE_CHILD_SESSION", env)
        self.assertNotIn("PLAN_DB", env)  # by restart.env_drop

    def test_script_is_one_shot_and_private(self):
        self.leak()
        self.edit(lambda w: w.update(manager_env=self.MANAGER))
        run("run", "probe")
        sc = self.load_world()["scripts"][0]
        self.assertEqual(sc["body"].splitlines()[1], 'rm -f "$0"')
        self.assertEqual(os.stat(sc["path"]).st_mode & 0o777, 0o600)
        self.assertTrue(sc["body"].strip().endswith("exec bash'"), sc["body"])

    def test_fresh_env_off_types_the_command_itself(self):
        self.config({"restart": {"fresh_env": False}})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.lines(raw=True)[-1].startswith("cd "), self.lines(raw=True))

    def test_background_resume_gets_a_fresh_env(self):
        os.environ.update({"CLAUDE_CODE_CHILD_SESSION": "1", "PLAN_DB": "/stale"})
        try:
            self.edit(lambda w: w.update(manager_env=dict(self.MANAGER, MARK="m")))
            rc, _, err = run("run", "worker-1")
            self.assertEqual(rc, 0, err)
        finally:
            os.environ.pop("CLAUDE_CODE_CHILD_SESSION", None)
            os.environ.pop("PLAN_DB", None)
        self.assertEqual(self.load_world()["bg_env"],
                         {"CLAUDE_CODE_CHILD_SESSION": None, "PLAN_DB": None, "HOME": "/home/u", "MARK": "m",
                          "PATH": freshenv.clean_path(os.environ["PATH"])})


class SelfRestart(RestartWorld):
    def setUp(self):
        super().setUp()
        os.environ["CLAUDE_CODE_SESSION_ID"] = OLD
        self.named(OLD, "probe")
        self.proc(os.getpid(), 100, ["python3", "-m", "aia", "restart", "self"])  # called from the session's own shell

    def stop(self):
        from aia import hooks
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.stop({"session_id": OLD})

    def test_after_the_turn_restart_then_wake_up(self):
        rc, out, err = run("self")
        self.assertEqual(rc, 0, err)
        self.assertIn("End the turn", out)
        self.assertEqual(self.typed(), [])  # nothing during the turn
        self.stop()
        self.assertEqual(self.lines(), ["/exit", self.expected_back(), "/wake-up"])

    def test_no_wake(self):
        run("self", "--no-wake")
        self.stop()
        self.assertEqual(self.lines(), ["/exit", self.expected_back()])

    def test_one_request_one_run(self):
        run("self")
        self.stop()
        n = len(self.typed())
        self.stop()
        self.assertEqual(len(self.typed()), n)

    def test_stale_request_not_executed(self):
        run("self")
        p = os.path.join(self.tmp, "state", "restart", "self-%s.json" % OLD)
        old = time.time() - 2000
        os.utime(p, (old, old))
        self.stop()
        self.assertEqual(self.typed(), [])

    def test_unnamed_session_refused(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "99999999-0000-0000-0000-000000000000"
        self.assertEqual(run("self")[0], 2)

    def test_a_stored_no_does_not_block_its_own_request(self):
        self.answer(OLD, "no", "busy with X")
        os.environ["CLAUDE_CODE_SESSION_ID"] = OLD
        self.assertEqual(run("self")[0], 0)
        self.stop()
        self.assertEqual(self.lines()[0], "/exit")

    def test_detached_unit_gets_the_session_path(self):
        """Live 2026-11-28: inside the systemd unit `claude agents` saw no sessions — the manager's PATH has no claude."""
        log = os.path.join(self.tmp, "systemd-run.log")
        fake = os.path.join(self.tmp, "systemd-run")
        with open(fake, "w") as f:
            f.write('#!/bin/sh\nfor a in "$@"; do echo "$a"; done > "%s"\n' % log)
        os.chmod(fake, 0o755)
        os.environ["AIA_SYSTEMD_RUN"] = fake
        os.environ.pop("AIA_SYNC")
        try:
            run("self")
            self.stop()
            for _ in range(50):
                if os.path.exists(log) and self.read(log).strip():
                    break
                time.sleep(0.1)
        finally:
            os.environ["AIA_SYNC"] = "1"
            os.environ.pop("AIA_SYSTEMD_RUN")
        args = self.read(log).splitlines()
        self.assertEqual(args[:3], ["--user", "--quiet", "--collect"])
        self.assertIn("--setenv=PATH=" + os.environ["PATH"], args)
        self.assertIn("--setenv=AIA_PROC=" + os.environ["AIA_PROC"], args)
        # `--` keeps systemd-run from parsing the command's --wait/--then (live 2026-12-20)
        i = args.index("--")
        self.assertEqual(args[i:i + 3], ["--", sys.executable, "-m"])
        self.assertEqual(args[-9:], ["aia", "restart", "run", "probe", "--force", "--wait", "120", "--then", "/wake-up"])

    def test_waits_for_idle(self):
        self.status("probe", "busy")
        import threading
        t = threading.Timer(1.0, lambda: self.status("probe", "idle"))
        t.start()
        try:
            rc, _, err = run("run", "probe", "--wait", "10")
        finally:
            t.cancel()
        self.assertEqual(rc, 0, err)


class ReturnCommand(Isolated):
    """The return line is built from the DECLARED state (the recipe, the role file, the call), never from the live command
    line. The live line is read once, by the recorder (`recipe.record`); `record` below plays the SessionStart hook."""

    def record(self, argv, launcher=None, again=False, **seed):
        """The SessionStart hook: the recipe of `probe` from the live process `argv` (the migration input). The hook reads
        a line into `args` only while the recipe has no `args_observed` mark: a test that wants a NEW reading drops the mark
        first (`again=True` keeps it: a later start of the same session)."""
        self.proc(100, 1, argv)
        old = recipe.read("probe")
        if old and not again and "args_observed" in old:
            old.pop("args_observed")
            recipe._write(old)
        if launcher:  # the person's word on the provider, like `aia recipe set probe launcher …`
            recipe._write(dict({"name": "probe", "session_id": "S-ID", "cwd": self.project, "args": [], "agent": None,
                                "kind": "interactive", "launcher": launcher, "user_set": ["launcher"]}, **seed))
        recipe.record(config.load(), "S-ID", self.project, 100, "interactive", title="probe")
        return recipe.read("probe")

    def cmd(self, argv, tiers=None):
        self.config({"context": {"tiers": tiers or []}})
        self.record(argv)
        return restart.return_command(config.load(), 100, "S-ID", "probe")

    def declared(self, **fields):
        """A recipe written by hand (no live process at all): the declared state alone."""
        rec = {"name": "probe", "session_id": "S-ID", "cwd": self.project, "args": [], "agent": None,
               "kind": "interactive", "user_set": []}
        rec.update(fields)
        recipe._write(rec)
        return rec

    def test_spec_scenario(self):  # spec: return command
        got = self.cmd(["/opt/bin/claude", "-n", "probe", "--model", "x", "--settings", '{"env":{}}', "hello"], TIERS)
        cur = json.dumps({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50", "AIA_CONTEXT_TIERS": "20 35 50"}},
                         separators=(",", ":"))
        self.assertEqual(got, ["claude", "--model", "x", "-n", "probe", "--settings", cur, "--resume", "S-ID"])

    def test_new_conversation_asks_for_a_session_id_not_resume(self):
        self.record(["claude", "-n", "probe", "--resume", "S-ID"])
        got = restart.return_command(config.load(), 100, "S-ID", "probe", new_sid="NEW-UUID")
        self.assertEqual(got[got.index("--session-id") + 1], "NEW-UUID")
        self.assertNotIn("--resume", got)

    def test_drops_resume_continue_session_id(self):
        got = self.cmd(["claude", "-c", "--continue", "-r", "R1", "--resume=R2", "--session-id", "X",
                        "--add-dir", "/a b", "--verbose", "prompt"])
        self.assertEqual(got, ["claude", "--add-dir", "/a b", "--verbose", "-n", "probe", "--resume", "S-ID"])

    def test_own_settings_kept_without_plugin_tiers(self):
        """Live sessions carry the project's thresholds in --settings; with no tiers in the plugin they must come back
        with them, not without any."""
        own = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50","PROJECT_TIERS":"20 35"}}'
        got = self.cmd(["claude", "--agent", "r", "--settings", own, "-n", "probe"])  # no aia tiers: nothing of it is the builder's
        self.assertEqual(got, ["claude", "--settings", own, "--agent", "r", "-n", "probe", "--resume", "S-ID"])
        got = self.cmd(["claude", "--settings=/s.json", "-n", "probe"])
        self.assertEqual(got, ["claude", "--settings=/s.json", "-n", "probe", "--resume", "S-ID"])

    def test_plugin_tiers_replace_own_settings(self):
        got = self.cmd(["claude", "--settings=/s.json", "-n", "probe"], TIERS)
        self.assertEqual(got.count("--settings"), 1)
        self.assertNotIn("--settings=/s.json", got)

    def test_flags_do_not_pile_up(self):
        """Live 2026-11-28 (smoke-tester): an alias `claude='claude --dangerously-skip-permissions'` adds the flag on
        every return; it was carried over each time and piled up."""
        D = "--dangerously-skip-permissions"
        got = self.cmd(["/x/claude", D, D, D, D, "--agent", "smoke-tester", "-n", "probe", "--resume", "--resume",
                        "8734"])
        self.assertEqual(got, ["claude", D, "--agent", "smoke-tester", "-n", "probe", "--resume", "S-ID"])

    def test_wrapper_flags_left_to_the_wrapper(self):
        self.config({"restart": {"wrapper_adds": ["--dangerously-skip-permissions"]}})
        got = self.cmd(["claude", "--dangerously-skip-permissions", "-n", "probe"])
        self.assertEqual(got, ["claude", "-n", "probe", "--resume", "S-ID"])

    def test_wrapper_flags_are_kept_for_a_program_that_is_not_the_shell_claude(self):
        """Switching an agent from claude-deepseek (adds the flag itself) to claude-go (does not) lost the bypass: the
        flag is left out only for the program the shell wrapper stands for — any other launcher gets it as it was."""
        self.config({"context": {"tiers": []}, "restart": {"wrapper_adds": ["--dangerously-skip-permissions"]}})
        self.record(["claude-go", "--dangerously-skip-permissions", "-n", "probe"], launcher="claude-go")
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertEqual(got, ["claude-go", "--dangerously-skip-permissions", "-n", "probe", "--resume", "S-ID"])

    def test_a_provider_return_carries_the_profile_once_and_keeps_the_bypass(self):
        """The fresh arguments come from the builder: the provider's profile merged in ONE --settings (live one dropped)."""
        self.provider("go")
        D = "--dangerously-skip-permissions"
        self.config({"context": {"tiers": TIERS}})
        self.record(["claude-go", D, "--agent", "r", "-n", "probe", "--settings", '{"env":{}}'], launcher="claude-go")
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertEqual(got.count("--settings"), 1)
        self.assertEqual(got.count(D), 1)
        settings = json.loads(got[got.index("--settings") + 1])
        self.assertEqual(settings["apiKeyHelper"], "helper go")
        self.assertEqual(settings["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertNotIn("aia", settings)
        self.assertEqual(got[-2:], ["--resume", "S-ID"])

    def test_a_switch_to_plain_claude_drops_the_old_providers_profile(self):
        """A session that ran on a provider shows `--settings <its profile file>`; coming back on plain claude it must not
        carry that profile (live 2026-12-17: it came back on the Go model). Back on the provider the profile is added once."""
        self.provider("go")
        prof = os.path.join(os.environ["AI_DELEGATE_PROVIDERS_DIR"], "go.json")
        self.config({"context": {"tiers": []}})
        self.record(["claude", "--agent", "r", "-n", "probe", "--settings", prof, "--model", "sonnet"])
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")
        self.assertNotIn(prof, got)
        self.assertNotIn("--settings", got)
        self.config({"context": {"tiers": TIERS}})
        back = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertEqual(back.count("--settings"), 1)
        self.assertNotIn(prof, back)
        self.assertEqual(json.loads(back[back.index("--settings") + 1])["apiKeyHelper"], "helper go")

    def test_a_switch_to_plain_claude_drops_the_old_providers_inline_snapshot(self):
        """The builder writes the provider's profile inline into `--settings` (a restart of a Go session shows it on the
        command line); a session switched to plain claude must not take that snapshot back as its own explicit layer."""
        self.provider("go")
        self.config({"context": {"tiers": TIERS}, "providers": {"go": "claude-go"}})
        self.record(["claude-go", "--agent", "r", "-n", "probe"], launcher="claude-go")
        snap = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        snap = snap[snap.index("--settings") + 1]
        self.assertIn("helper go", snap)
        self.record(["claude", "--agent", "r", "-n", "probe", "--settings", snap])  # the builder's own snapshot: values equal
        self.config({"context": {"tiers": []}, "providers": {"go": "claude-go"}})      # nothing fresh to replace it: the live one must still go
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")
        self.assertNotIn("helper go", " ".join(got))
        self.assertNotIn("https://p.example/x", " ".join(got))
        self.assertEqual(recipe.read("probe")["args"], [])

    def test_a_switch_to_a_provider_adds_the_bypass_the_plain_session_never_had(self):
        """claude -> claude-go: the provider has no permission classifier, so the session would stop at the first
        question; the bypass the config asks for background sessions is added once."""
        self.provider("go")
        D = "--dangerously-skip-permissions"
        self.config({"context": {"tiers": []}, "tab": {"bg_args": [D]}})
        self.record(["claude", "--model", "sonnet", "-n", "probe"])
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertEqual(got.count(D), 1)
        self.assertEqual(got[-2:], ["--resume", "S-ID"])

    def test_bare_resume_does_not_eat_the_next_flag(self):
        own = '{"permissions":{}}'
        got = self.cmd(["claude", "-n", "probe", "--resume", "--settings", own])
        self.assertEqual(got, ["claude", "--settings", own, "-n", "probe", "--resume", "S-ID"])
        got = self.cmd(["claude", "-r", "--verbose", "-n", "probe"])
        self.assertEqual(got, ["claude", "--verbose", "-n", "probe", "--resume", "S-ID"])

    def test_plugin_dir_value_kept(self):
        got = self.cmd(["claude", "--plugin-dir", "/p/plugin", "-n", "probe"])
        self.assertEqual(got, ["claude", "--plugin-dir", "/p/plugin", "-n", "probe", "--resume", "S-ID"])

    def test_value_of_flag_is_not_a_prompt(self):
        got = self.cmd(["claude", "-n", "probe", "--append-system-prompt", "be brief", "--permission-mode", "plan"])
        self.assertEqual(got, ["claude", "--append-system-prompt", "be brief", "--permission-mode", "plan", "-n", "probe",
                               "--resume", "S-ID"])

    def test_model_override_drops_the_old_model_and_the_builder_sees_the_new_one(self):
        self.provider("go", model="m-old", aia={"max_context": {"m-old": 900000, "m-new": 400000}},
                      env={"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"})
        for argv in (["claude-go", "--model", "m-old", "-n", "probe"],
                     ["claude-go", "--model=m-old", "--verbose", "-n", "probe"]):
            self.record(argv, launcher="claude-go")
            self.assertIn("m-old", " ".join(recipe.read("probe")["args"]))
            got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go", model="m-new")
            self.assertEqual(got.count("--model"), 1, got)
            self.assertNotIn("--model=m-old", got)
            self.assertEqual(got[got.index("--model") + 1], "m-new")
            self.assertLess(got.index("--model"), got.index("--resume"))
            self.assertEqual(got[-2:], ["--resume", "S-ID"])
            env = json.loads(got[got.index("--settings") + 1])["env"]
            self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "400000")

    def test_a_cleared_model_does_not_stay_on_the_line(self):
        """The editor set `m-old`, then cleared it: the recipe remembers it as applied and the line carries no model."""
        self.provider("go")
        self.declared(launcher="claude-go", user_set=["launcher"], args=["--model", "m-old", "--verbose"],
                      applied_model="m-old")
        got = restart.return_command(config.load(), None, "S-ID", "probe", program="claude-go")
        self.assertNotIn("m-old", got)
        self.assertIn("--verbose", got)
        self.declared(launcher="claude-go", user_set=["launcher"], args=["--model", "m-mine"], applied_model="m-old")
        got = restart.return_command(config.load(), None, "S-ID", "probe", program="claude-go")
        self.assertEqual(got[got.index("--model") + 1], "m-mine")

    def _settings_env(self, got):
        self.assertEqual(got.count("--settings"), 1, got)
        return json.loads(got[got.index("--settings") + 1]).get("env") or {}

    def test_the_live_command_line_is_not_read_by_a_return(self):
        """The recipe says `--add-dir /rec`; the process that runs now has other flags. Only the recipe is the declared
        state: nothing of the live line comes back."""
        self.declared(args=["--add-dir", "/rec"])
        self.proc(100, 1, ["claude", "--add-dir", "/live", "--brand-new-flag", "--model", "m-live", "-n", "probe",
                           "--settings", '{"env":{"LIVE":"1"}}'])
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")
        self.assertEqual(got, ["claude", "--add-dir", "/rec", "-n", "probe", "--resume", "S-ID"])

    def test_a_session_without_a_recipe_is_refused_by_the_builder(self):
        self.proc(100, 1, ["claude", "-n", "probe"])
        with self.assertRaises(restart.Refused):
            restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")

    def test_leftovers_of_three_earlier_launches_do_not_come_back_on_plain_claude(self):
        """The live line carries the Go profile file, the inline Go snapshot, a snapshot of plain claude's old thresholds and
        the model of the last launch. The recorder keeps none of them in the recipe, and a recipe an older version wrote with
        them in `args` does not bring them back either: the session is plain claude now and declares no thresholds and no
        model."""
        self.provider("go")
        prof = os.path.join(os.environ["AI_DELEGATE_PROVIDERS_DIR"], "go.json")
        self.config({"context": {"tiers": TIERS}, "providers": {"go": "claude-go"}})
        self.declared(launcher="claude-go", user_set=["launcher"])
        go = restart.return_command(config.load(), None, "S-ID", "probe", program="claude-go")
        go = go[go.index("--settings") + 1]
        old = json.dumps({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90", "AIA_CONTEXT_TIERS": "10 20 90"}},
                         separators=(",", ":"))
        live = ["claude", "--agent", "r", "-n", "probe", "--settings", prof, "--settings", go, "--model", "m-old"]
        self.declared(applied_model="m-old")  # the editor had set it and cleared it since
        rec = self.record(live)
        self.config({"context": {"tiers": []}})
        self.assertEqual(rec["args"], [])
        stale = {k: v for k, v in rec.items() if k != "args_observed"}  # a recipe an older version wrote
        stale["args"] = ["--settings", prof, "--settings", go, "--settings", old, "--model", "m-old"]
        got = restart.return_command(config.load(), 100, "S-ID", "probe", stale, program="claude")
        text = " ".join(got)
        for gone in (prof, "helper go", "https://p.example/x", "m-old", "10 20 90"):
            self.assertNotIn(gone, text)
        self.assertNotIn("--model", got)
        self.assertNotIn("--settings", got)
        self.assertEqual(got[:5], ["claude", "--agent", "r", "-n", "probe"])

    def test_the_old_snapshot_of_plain_claude_in_an_older_recipe_is_not_an_explicit_layer(self):
        """A recipe an older version wrote (no `args_observed` mark) may hold the builder's snapshot of earlier thresholds:
        it is cleaned by shape at a return and does not beat the declared ones."""
        old = json.dumps({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90", "AIA_CONTEXT_TIERS": "10 20 90"}},
                         separators=(",", ":"))
        self.declared(args=["--settings", old])
        self.config({"context": {"tiers": []}})
        self.assertNotIn("--settings", restart.return_command(config.load(), None, "S-ID", "probe", program="claude"))
        self.config({"context": {"tiers": TIERS}})
        got = restart.return_command(config.load(), None, "S-ID", "probe", program="claude")
        self.assertEqual(self._settings_env(got)["AIA_CONTEXT_TIERS"], "20 35 50")

    def test_the_projects_own_thresholds_stay_when_the_builder_sets_none(self):
        """(a) The project's line carries its own `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` and `MP_CONTEXT_TIERS`; the plugin has no
        tiers for the session, so nothing of it is the builder's: both keys stay in `args` and in the return line."""
        proj = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50","MP_CONTEXT_TIERS":"20 35"}}'
        got = self.cmd(["claude", "--agent", "r", "-n", "probe", "--settings", proj])
        self.assertEqual(recipe.read("probe")["args"], ["--settings", proj])
        self.assertEqual(self._settings_env(got), {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50", "MP_CONTEXT_TIERS": "20 35"})

    def test_the_builders_own_snapshot_is_subtracted_and_a_different_value_is_kept(self):
        """(b) The snapshot the builder wrote under the configured tiers is not the person's; the same key with another value
        is."""
        snap = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50","AIA_CONTEXT_TIERS":"20 35 50"}}'
        self.config({"context": {"tiers": TIERS}})
        self.record(["claude", "-n", "probe", "--settings", snap])
        self.assertEqual(recipe.read("probe")["args"], [])
        other = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"70","AIA_CONTEXT_TIERS":"20 35 50"}}'
        self.record(["claude", "-n", "probe", "--settings", other])
        self.assertEqual(json.loads(recipe.read("probe")["args"][1]), {"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "70"}})

    def test_a_persons_extras_and_hand_written_settings_survive(self):
        """Through the recipe: the recorder puts the person's extras into `args`, the return takes them from there."""
        mine = '{"permissions":{"allow":["Bash(ls)"]},"env":{"MINE":"1"}}'
        got = self.cmd(["claude", "-n", "probe", "--add-dir", "/x", "--settings", mine], TIERS)
        self.assertEqual(got[got.index("--add-dir") + 1], "/x")
        merged = json.loads(got[got.index("--settings") + 1])
        self.assertEqual(merged["permissions"], {"allow": ["Bash(ls)"]})
        self.assertEqual(merged["env"]["MINE"], "1")
        self.assertEqual(merged["env"]["AIA_CONTEXT_TIERS"], "20 35 50")
        own = os.path.join(self.tmp, "mine.json")
        with open(own, "w") as f:
            f.write('{"env":{"MINE":"2"}}')
        got = self.cmd(["claude", "-n", "probe", "--settings", own], TIERS)
        self.assertEqual(self._settings_env(got)["MINE"], "2")

    def test_an_unknown_flag_the_person_set_survives_through_the_recipe(self):
        """The recorder carries every flag outside the OWNED set into `args`; the return takes it from the recipe."""
        got = self.cmd(["claude", "-n", "probe", "--brand-new-flag", "--add-dir", "/x"])
        self.assertEqual(recipe.read("probe")["args"], ["--brand-new-flag", "--add-dir", "/x"])
        self.assertEqual(got, ["claude", "--brand-new-flag", "--add-dir", "/x", "-n", "probe", "--resume", "S-ID"])

    def test_the_persons_edit_of_the_args_is_kept_against_the_live_line(self):
        self.record(["claude", "-n", "probe", "--add-dir", "/live"])
        recipe.set_field("probe", "args", "--add-dir /edited --verbose")
        self.record(["claude", "-n", "probe", "--add-dir", "/live"], again=True)  # the next SessionStart
        self.assertEqual(recipe.read("probe")["args"], ["--add-dir", "/edited", "--verbose"])
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")
        self.assertEqual(got, ["claude", "--add-dir", "/edited", "--verbose", "-n", "probe", "--resume", "S-ID"])
        recipe.set_field("probe", "args", "-")
        self.assertEqual(recipe.read("probe")["args"], [])

    # --- the recipe is the declared state: a later process's line is never read back ---

    def test_the_circle_does_not_freeze_what_the_builder_merged(self):
        """record(L1) -> return -> change the tiers -> start #2 (its line carries the merged values) + record -> the next
        return shows the NEW values; the merged ones did not become the person's `args`."""
        self.provider("go")
        self.config({"context": {"tiers": TIERS}, "providers": {"go": "claude-go"}})
        mine = os.path.join(self.tmp, "mine.json")
        with open(mine, "w") as f:
            f.write('{"permissions":{"allow":["Bash(ls)"]}}')
        self.record(["claude-go", "--agent", "r", "-n", "probe", "--settings", mine], launcher="claude-go")
        self.assertEqual(recipe.read("probe")["args"], ["--settings", mine])
        line1 = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertEqual(self._settings_env(line1)["AIA_CONTEXT_TIERS"], "20 35 50")
        self.config({"context": {"tiers": [["probe", 10, 20, 30]]}})
        self.record(line1[:-2], again=True)  # start #2: the line the first return built (merged profile and thresholds)
        self.assertEqual(recipe.read("probe")["args"], ["--settings", mine])  # the path as given, never inlined
        line2 = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        env = self._settings_env(line2)
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "10 20 30")
        self.assertEqual(json.loads(line2[line2.index("--settings") + 1])["apiKeyHelper"], "helper go")
        self.assertEqual(json.loads(line2[line2.index("--settings") + 1])["permissions"], {"allow": ["Bash(ls)"]})

    def test_the_first_reading_takes_only_the_persons_part_of_a_merged_settings(self):
        self.provider("go")
        self.config({"context": {"tiers": TIERS}, "providers": {"go": "claude-go"}})
        merged = json.dumps({"apiKeyHelper": "helper go", "model": "m-flash",
                             "env": {"ANTHROPIC_BASE_URL": "https://p.example/x", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1000000",
                                     "AIA_CONTEXT_TIERS": "20 35 50", "MINE": "1"},
                             "permissions": {"allow": ["Bash(ls)"]}}, separators=(",", ":"))
        self.record(["claude-go", "-n", "probe", "--settings", merged], launcher="claude-go")
        self.assertEqual(json.loads(recipe.read("probe")["args"][1]),
                         {"env": {"MINE": "1"}, "permissions": {"allow": ["Bash(ls)"]}})
        recipe.set_field("probe", "launcher", "claude")  # the person leaves the provider
        self.config({"providers": {"go": "claude-go"}})
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")
        text = " ".join(got)
        for gone in ("helper go", "p.example", "m-flash", "1000000"):
            self.assertNotIn(gone, text)
        self.assertEqual(json.loads(got[got.index("--settings") + 1])["permissions"], {"allow": ["Bash(ls)"]})

    def test_the_ceiling_is_the_one_of_the_roles_own_model(self):
        """The role's `launch:` line carries `--model m-small`: the builder sees the whole assembled line, so the window is
        clamped to the ceiling of THAT model."""
        self.provider("go", model="m-big", aia={"max_context": {"m-small": 128000, "m-big": 1000000}})
        self.write(os.path.join(self.project, ".claude", "agents", "probe-role.md"),
                   "---\nname: probe-role\nlaunch: claude-go --model m-small --agent {role} -n {name}\n---\nx\n")
        self.config({"context": {"tiers": TIERS}})
        self.declared(agent="probe-role", launcher="claude-go", user_set=["launcher"])
        got = restart.return_command(config.load(), None, "S-ID", "probe", program="claude-go")
        self.assertEqual(self._settings_env(got)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "128000")

    def test_a_one_shot_model_of_a_call_does_not_stick(self):
        self.provider("go", aia={"max_context": {"m-flash": 1000000, "m-call": 300000}})
        self.config({"context": {"tiers": TIERS}})
        self.record(["claude-go", "-n", "probe"], launcher="claude-go")
        before = recipe.read("probe")
        line = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go", model="m-call")
        self.assertEqual(line[line.index("--model") + 1], "m-call")
        self.record(line[:-2], again=True)  # the next SessionStart: the process runs `--model m-call`
        after = recipe.read("probe")
        self.assertEqual((after["args"], after.get("settings")), (before["args"], before.get("settings")))
        later = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertNotIn("m-call", later)

    def test_a_value_flag_that_would_eat_the_next_flag_is_not_recorded(self):
        rec = self.record(["claude", "-n", "probe", "--effort", "--add-dir", "/x"])
        self.assertEqual((rec["args"], rec["args_skipped"]), (["--add-dir", "/x"], ["--effort"]))
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude")
        self.assertEqual(got, ["claude", "--add-dir", "/x", "-n", "probe", "--resume", "S-ID"])

    def test_flags_with_several_values_and_the_equals_forms(self):
        self.proc(100, 1, ["claude", "--agent=r", "--name=probe", "--add-dir", "/a", "/b", "--effort", "high", "--verbose"])
        recipe.record(config.load(), "S-ID", self.project, 100, "interactive", title="probe")
        rec = recipe.read("probe")
        self.assertEqual((rec["agent"], rec["args"]), ("r", ["--add-dir", "/a", "/b", "--effort", "high", "--verbose"]))

    def test_the_bypass_a_provider_adds_does_not_follow_the_session_to_plain_claude(self):
        D = "--dangerously-skip-permissions"
        self.provider("go")
        self.config({"context": {"tiers": []}, "tab": {"bg_args": [D]}})
        rec = self.record(["claude-go", D, "-n", "probe"], launcher="claude-go")
        self.assertEqual(rec["args"], [])
        self.assertNotIn(D, restart.return_command(config.load(), 100, "S-ID", "probe", program="claude"))
        self.assertEqual(restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go").count(D), 1)

    def test_a_string_in_args_is_not_split_by_characters(self):
        self.declared(args="--add-dir /x")
        self.assertEqual(recipe.read("probe")["args"], ["--add-dir", "/x"])
        got = restart.return_command(config.load(), None, "S-ID", "probe", program="claude")
        self.assertEqual(got, ["claude", "--add-dir", "/x", "-n", "probe", "--resume", "S-ID"])


class ModelRestart(RestartWorld):
    def test_background_run_passes_model_to_relaunch_bg(self):
        from unittest import mock
        with mock.patch.object(restart.compact, "relaunch_bg", return_value="NEW-SID") as m:
            rc, _, err = run("run", "worker-1", "--model", "m-new")
        self.assertEqual(rc, 0, err)
        self.assertEqual(m.call_args.kwargs.get("model"), "m-new")

    def test_model_usage_and_validation(self):
        self.assertEqual(run("run", "probe", "--model")[0], 2)
        self.assertEqual(run("run", "probe", "--model", "bad model")[0], 2)
        rc, out, err = run("run", "probe", "--model", "m-new", "--dry")
        self.assertEqual(rc, 0, err)
        self.assertIn("m-new", out)


class SessionModelReturn(Isolated):
    """The session's own `model` setting decides a restart like `--model` does; the call's own `--model` wins."""

    def setUp(self):
        super().setUp()
        self.provider("go", model="m-old", aia={"max_context": {"m-old": 900000, "m-new": 400000, "m-call": 300000}})
        self.proc(100, 1, ["claude-go", "--model", "m-old", "-n", "probe"])
        recipe._write({"name": "probe", "session_id": "S-ID", "cwd": self.project, "args": ["--model", "m-old"],
                       "user_set": [], "settings": {"model": "m-new"}})

    def test_the_live_model_is_replaced_by_the_session_one_once(self):
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go")
        self.assertEqual(got.count("--model"), 1, got)
        self.assertEqual(got[got.index("--model") + 1], "m-new")
        self.assertEqual(got[-2:], ["--resume", "S-ID"])
        env = json.loads(got[got.index("--settings") + 1])["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "400000")

    def test_the_explicit_parameter_of_the_call_wins(self):
        got = restart.return_command(config.load(), 100, "S-ID", "probe", program="claude-go", model="m-call")
        self.assertEqual(got.count("--model"), 1, got)
        self.assertEqual(got[got.index("--model") + 1], "m-call")

    def test_the_recorder_describes_the_live_process_not_the_setting(self):
        recipe.record(config.load(), "S-ID", self.project, 100, "interactive")
        self.assertEqual(recipe.read("probe")["args"], ["--model", "m-old"])

    def test_the_recipe_does_not_keep_a_copy_of_the_session_model(self):
        self.proc(100, 1, ["claude-go", "--model", "m-new", "-n", "probe"])
        recipe.record(config.load(), "S-ID", self.project, 100, "interactive")
        self.assertNotIn("--model", recipe.read("probe")["args"])
        self.assertEqual(recipe.read("probe")["settings"], {"model": "m-new"})
        self.proc(100, 1, ["claude-go", "--model", "m-other", "-n", "probe"])
        again = recipe.read("probe")
        again.pop("args_observed")  # a session recorded afresh
        recipe._write(again)
        recipe.record(config.load(), "S-ID", self.project, 100, "interactive")
        self.assertIn("m-other", recipe.read("probe")["args"])
