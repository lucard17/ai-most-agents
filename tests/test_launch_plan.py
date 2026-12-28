"""launch_plan — what to run, in one place: the program of a launch, `--agent` / `-n` / the one `--settings` / the model,
resume or fresh, the id of the session that came back. Every launcher (restart return, tab open, tab bg, background
relaunch) asks it, so they cannot drift apart again (the `--agent` that only the return had, 1e8df05)."""

from __future__ import annotations

import io
import json
import os
import shlex
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import SID, Isolated

from aia import claude, compact, config, home, launch_plan, recipe, restart, tab

NAME = "reviewer-9"


def _record(started, args, fake):
    """The fake `claude.run`: only a `--bg` start is recorded; the rest (`agents --json`) sees no sessions."""
    if "--bg" in args:
        started.append(list(args))
        return fake
    return mock.Mock(returncode=0, stdout="[]", stderr="")


def _value(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else None


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.config({"tab": {"agent_dirs": ["{project}/.claude/agents"]}, "terminal": {"adapter": "tmux"}})
        self.write(os.path.join(self.project, ".claude", "agents", "reviewer.md"), "---\nname: reviewer\n---\nYou review.\n")
        self.cfg = config.load()

    def rec(self, **over):
        data = {"name": NAME, "session_id": SID, "cwd": self.project, "agent": "reviewer", "kind": "background",
                "args": [], "args_observed": True, "env_read": True, "user_set": []}
        data.update(over)
        recipe._write(data)
        return recipe.read(NAME)


class Program(Base):
    """The program choice of a launch (`return_program`, `return_identity`, `declared_program`)."""

    def test_the_persons_launcher_in_the_recipe_wins(self):
        launcher = self.launcher("claude-go")
        rec = self.rec(launcher=launcher, user_set=["launcher"])
        self.assertEqual(launch_plan.return_program(self.cfg, None, rec, NAME, env={"AIA_LAUNCHER": "other"}), launcher)

    def test_a_live_environment_names_the_program(self):
        launcher = self.launcher("claude-go")
        self.assertEqual(launch_plan.return_program(self.cfg, None, self.rec(), NAME, env={"AIA_LAUNCHER": launcher}), launcher)
        self.assertEqual(launch_plan.return_program(self.cfg, None, self.rec(), NAME, env={}), "claude")

    def test_an_unnamed_provider_is_refused(self):
        with self.assertRaises(launch_plan.Refused) as e:
            launch_plan.return_program(self.cfg, None, self.rec(), NAME, env={"ANTHROPIC_BASE_URL": "https://x.example"})
        self.assertIn("ANTHROPIC_BASE_URL", str(e.exception))
        self.assertNotIn("x.example", str(e.exception))   # names only, never values

    def test_an_environment_that_is_not_known_is_never_no_provider(self):
        with self.assertRaises(launch_plan.Refused):
            launch_plan.return_program(self.cfg, None, {}, NAME, env=None)
        self.assertEqual(launch_plan.return_program(self.cfg, None, self.rec(), NAME, env=None), "claude")  # env_read: plain

    def test_a_program_that_is_not_an_executable_is_refused_before_anything_stops(self):
        rec = self.rec(launcher="/nonexistent/claude-x", user_set=["launcher"])
        with self.assertRaises(launch_plan.Refused):
            launch_plan.return_program(self.cfg, None, rec, NAME, env={})

    def test_the_first_start_takes_the_recipes_launcher_else_plain_claude(self):
        self.assertEqual(launch_plan.declared_program(self.cfg, None), "claude")
        self.assertEqual(launch_plan.declared_program(self.cfg, {"launcher": "claude-go"}), "claude-go")

    def test_restart_and_recipe_use_the_same_rule(self):
        """restart keeps the names, they are launch_plan's: one class of refusal, one function."""
        self.assertIs(restart.Refused, launch_plan.Refused)
        self.assertIs(restart.return_program, launch_plan.return_program)
        self.assertIs(restart.recipe_extras, launch_plan.recipe_extras)
        self.assertIs(tab.role_launch, launch_plan.role_launch)


class ResumeOrFresh(Base):
    def plan(self, **kw):
        return launch_plan.plan(self.cfg, NAME, self.rec(), bg=True, program="claude", cwd=self.project, **kw)

    def test_a_resume_names_the_conversation_and_ends_with_the_prompt(self):
        p = self.plan(sid=SID, prompt="/wake-up")
        self.assertEqual(_value(p.argv, "--resume"), SID)
        self.assertEqual(p.argv[-1], "/wake-up")

    def test_a_fresh_start_has_no_resume(self):
        p = self.plan(prompt="/wake-up x")
        self.assertNotIn("--resume", p.argv)
        self.assertEqual(p.argv[-1], "/wake-up x")

    def test_the_model_comes_before_resume(self):
        p = self.plan(sid=SID, prompt="p", model="m-new")
        self.assertLess(p.argv.index("--model"), p.argv.index("--resume"))
        self.assertEqual(p.argv.count("--model"), 1)

    def test_a_return_is_the_shell_line_with_resume_last(self):
        p = launch_plan.plan(self.cfg, NAME, self.rec(), program="claude", sid=SID)
        self.assertEqual(p.argv[0], "claude")
        self.assertEqual(p.argv[-2:], ["--resume", SID])

    def test_a_return_without_a_recipe_is_refused(self):
        with self.assertRaises(launch_plan.Refused):
            launch_plan.plan(self.cfg, NAME, None, program="claude", sid=SID)


class SameLine(Base):
    """One recipe, four launchers: `--agent`, `-n` and the one `--settings` are the same whoever starts the session."""

    def setUp(self):
        super().setUp()
        self.rec(settings={"tiers": [10, 20, 30]})

    def picked(self, argv):
        s = _value(argv, "--settings")
        return _value(argv, "--agent"), _value(argv, "-n"), json.loads(s)["env"] if s else None, argv.count("--settings")

    def run_cli(self, fn, argv):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return fn(argv)

    def test_open_bg_return_and_relaunch_bg_agree(self):
        seen = {}
        rec = recipe.read(NAME)
        # restart: the return typed into a shell
        seen["return"] = restart.return_command(self.cfg, None, SID, NAME, rec, program="claude")
        # tab open: the command typed into the new tab
        typed = []
        adapter = mock.Mock()
        adapter.NAME = "tmux"
        adapter.open_tab.side_effect = lambda target, name, wd, command: typed.append(command)
        with mock.patch.object(tab, "pick_adapter", return_value=adapter):
            self.assertEqual(self.run_cli(tab.cmd_open, ["reviewer", "--name", NAME, "--new", "--no-verify"]), 0)
        seen["open"] = shlex.split(typed[0].split("&& ", 1)[1].rsplit("; exec bash", 1)[0])
        # tab bg and the background relaunch: `claude --bg …`
        started = []
        fake = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(tab.claude, "run", side_effect=lambda args, **kw: _record(started, args, fake)):
            self.assertEqual(self.run_cli(tab.cmd_bg, ["reviewer", "--name", NAME, "--no-verify", "/inbox"]), 0)
        seen["bg"] = started[0]
        with mock.patch.object(compact.claude, "run", side_effect=lambda args, **kw: _record(started, args, fake)), \
                mock.patch.object(compact, "_bg_state", return_value=(None, "gone")), \
                mock.patch.object(home, "wait_sid_by_name", return_value="new-sid"), \
                mock.patch.object(home, "rebind", return_value=""):
            self.assertTrue(compact.relaunch_bg(self.cfg, SID, self.project, NAME, "/wake-up", lambda m: None))
        seen["relaunch"] = started[1]
        got = {k: self.picked(v) for k, v in seen.items()}
        want = got["return"]
        self.assertEqual(want[0], "reviewer", got)
        self.assertEqual(want[1], NAME, got)
        self.assertEqual(want[2]["AIA_CONTEXT_TIERS"], "10 20 30", got)
        for k, v in got.items():
            self.assertEqual(v, want, k)
            self.assertEqual(v[3], 1, k)   # the one `--settings`

    def test_the_session_model_replaces_the_recipes_model_in_a_relaunch(self):
        """The relaunch kept the recipe's `--model` when the session had its own (the other launchers dropped it)."""
        from aia import session_settings
        self.rec(args=["--add-dir", "/x", "--model", "m-recipe"], settings={"tiers": [10, 20, 30]})
        session_settings.set_value(NAME, "model", "m-session")
        started = []
        fake = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(compact.claude, "run", side_effect=lambda args, **kw: _record(started, args, fake)), \
                mock.patch.object(compact, "_bg_state", return_value=(None, "gone")), \
                mock.patch.object(home, "wait_sid_by_name", return_value="new-sid"), \
                mock.patch.object(home, "rebind", return_value=""):
            self.assertTrue(compact.relaunch_bg(config.load(), SID, self.project, NAME, "/wake-up", lambda m: None))
        argv = started[0]
        self.assertEqual(argv.count("--model"), 1, argv)
        self.assertEqual(_value(argv, "--model"), "m-session")
        self.assertIn("--add-dir", argv)


class NewSessionId(unittest.TestCase):
    """One helper finds the id of the session that came back (a return in a pane, a background resume)."""

    def test_idle_waits_for_exactly_one_idle_row_with_an_id(self):
        rows = [[], [{"sessionId": "a", "status": "busy"}], [{"sessionId": "b", "status": "idle"}]]
        with mock.patch.object(claude, "by_name", side_effect=lambda n: rows.pop(0)), \
                mock.patch.object(claude, "is_idle", side_effect=lambda r: r["status"] == "idle"), \
                mock.patch.object(launch_plan.time, "sleep"):
            self.assertEqual(launch_plan.wait_sid("n", seconds=60, poll=0, idle=True), "b")

    def test_idle_gives_up_after_the_seconds(self):
        with mock.patch.object(claude, "by_name", return_value=[]):
            self.assertEqual(launch_plan.wait_sid("n", seconds=0, poll=0, idle=True), "")

    def test_a_background_resume_is_read_by_name(self):
        with mock.patch.object(home, "wait_sid_by_name", return_value="x") as m:
            self.assertEqual(launch_plan.wait_sid("n", tries=5, poll=2), "x")
        m.assert_called_once_with("n", 5, 2)
        with mock.patch.object(home, "wait_sid_by_name", return_value=None):
            self.assertEqual(launch_plan.wait_sid("n", tries=1, poll=0), "")

    def test_after_waits_for_the_recipe_to_carry_a_new_id(self):
        seq = [{"session_id": "old"}, {"session_id": "new"}]
        with mock.patch.object(recipe, "read", side_effect=seq):
            self.assertEqual(launch_plan.wait_sid("n", after="old", seconds=5, poll=0.05), "new")
        logs = []
        with mock.patch.object(recipe, "read", return_value={"session_id": "old"}):
            self.assertEqual(launch_plan.wait_sid("n", after="old", seconds=0, poll=0.05, log=logs.append), "")
        self.assertEqual(len(logs), 1)


class TypeOneAndStale(Isolated):
    """deliver.type_one is the one typing step; home.context_stale words the same rule for the request and the pass."""

    def test_type_one_says_busy_failed_or_typed_per_harness(self):
        from aia import deliver, terminal
        cfg = config.load()
        addr = {"adapter": "tmux", "server": "", "session": "s", "pane": "%1"}
        with mock.patch.object(terminal, "get", return_value=object()), \
                mock.patch.object(terminal, "input_free", return_value=False):
            self.assertEqual(deliver.type_one(cfg, addr, "/x", print), "busy")
        with mock.patch.object(terminal, "get", return_value=object()), \
                mock.patch.object(terminal, "input_free", return_value=True), \
                mock.patch.object(terminal, "type_line", return_value=False):
            self.assertEqual(deliver.type_one(cfg, addr, "/x", print), "failed")
        with mock.patch.object(terminal, "get", return_value=object()), \
                mock.patch.object(terminal, "input_free_codex", return_value=True), \
                mock.patch.object(terminal, "type_codex_command", return_value=True) as cmd:
            self.assertEqual(deliver.type_one(cfg, addr, "/compact", print, "codex", command=True), "")
        self.assertEqual(cmd.call_args[0][2], "/compact")

    def test_context_stale_words_the_fix_for_the_request(self):
        cfg = config.load()
        with mock.patch.object(home, "home_of", return_value="/h"), mock.patch.object(home, "context_age", return_value=None):
            self.assertTrue(home.context_stale(cfg, "s").endswith("first"))
            self.assertTrue(home.context_stale(cfg, "s", repeat=True).endswith("and repeat the request"))


if __name__ == "__main__":
    unittest.main()
