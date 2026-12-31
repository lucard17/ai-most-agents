"""aia up | close | provider | check and `aia restart run --provider` — with fakes: claude/tmux from helpers, /proc under a
temp dir, `tab.cmd_open` replaced where a real tab would need a real multiplexer."""

from __future__ import annotations

import io
import json
import os
import signal
import stat
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import SID, Isolated

from aia import cli, providers, recipe, restart, sessions, tab


def out_of(fn, *a):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = fn(*a)
    return rc, o.getvalue() + e.getvalue()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.config({"providers": {"go": "claude-go", "tesla": "claude-tesla", "flash": "claude-flash"},
                     "protected_launcher_prefixes": ["claude-bot-"]}, user=True)
        for n in ("claude-go", "claude-bot-x"):
            p = os.path.join(self.bin, n)
            self.write(p, "#!/bin/sh\nexit 0\n")
            os.chmod(p, stat.S_IRWXU)
        old = os.environ["PATH"]
        os.environ["PATH"] = self.bin + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)

    def recipe(self, name, **kw):
        recipe._write(dict(dict(name=name, session_id=SID, cwd=self.project, args=[]), **kw))

    def live(self, name, pid=100, status="idle", env=None, argv=None):
        self.proc(pid, 1, argv or ["/usr/bin/claude", "-n", name], env or {})
        self.world.setdefault("agents", []).append({"id": SID[:8], "sessionId": SID, "name": name, "kind": "interactive",
                                                     "status": status, "pid": pid, "cwd": self.project})
        self.save_world()


class Providers(Base):
    def test_defaults_and_config_override(self):
        cfg = {"providers": dict(providers.DEFAULT_PROVIDERS)}
        self.assertEqual(providers.DEFAULT_PROVIDERS, {"claude": "claude"})
        self.assertEqual(providers.DEFAULT_PROTECTED, [])
        self.assertEqual(providers.resolve(cfg, "claude"), "claude")
        self.assertIsNone(providers.resolve(cfg, "go"))
        self.assertIsNone(providers.resolve(cfg, "nope"))
        self.config({"providers": {"mine": "claude-go"}}, user=True)
        from aia import config
        c = config.load()
        self.assertEqual(providers.resolve(c, "mine"), "claude-go")
        self.assertEqual(providers.resolve(c, "tesla"), "claude-tesla")  # keys of other layers stay
        self.assertEqual(providers.resolve(c, "claude"), "claude")  # the built-in one stays

    def test_apply_records_launcher_as_a_persons_word(self):
        self.recipe("probe")
        from aia import config
        rc, out = out_of(lambda: providers.apply(config.load(), "probe", "go", False, print))
        self.assertEqual(rc, 0)
        rec = recipe.read("probe")
        self.assertEqual(rec["launcher"], "claude-go")
        self.assertIn("launcher", rec["user_set"])

    def test_a_provider_change_keeps_the_identity(self):
        from aia import config
        self.recipe("bot", launcher="claude-bot-x", user_set=["launcher"])  # the old shape
        rc, out = out_of(lambda: providers.apply(config.load(), "bot", "go", False, print))
        self.assertEqual(rc, 0, out)
        rec = recipe.read("bot")
        self.assertEqual((rec["launcher"], rec["identity"]), ("claude-go", "claude-bot-x"))
        self.assertEqual(sorted(rec["user_set"]), ["identity", "launcher"])

    def test_an_alias_that_names_an_identity_wrapper_is_refused(self):
        from aia import config
        self.config({"providers": {"bot": "claude-bot-x"}}, user=True)
        self.recipe("probe")
        rc, out = out_of(lambda: providers.apply(config.load(), "probe", "bot", False, print))
        self.assertEqual(rc, 1)
        self.assertIn("identity wrapper", out)
        self.assertNotIn("launcher", recipe.read("probe"))

    def test_dry_changes_nothing(self):
        from aia import config
        self.recipe("probe")
        rc, out = out_of(lambda: providers.apply(config.load(), "probe", "go", True, print))
        self.assertEqual(rc, 0)
        self.assertIn("dry", out)
        self.assertNotIn("launcher", recipe.read("probe"))


class Up(Base):
    def test_refuses_live(self):
        self.live("probe")
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["probe", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("already live", out)
        m.assert_not_called()

    def _bg(self):
        self.world["agents"] = [{"id": "bg123456", "sessionId": "bbbbbbbb-2222-3333-4444-555555555555", "name": "bg",
                                 "kind": "background", "status": "idle", "state": "done", "pid": 200}]
        self.save_world()
        self.recipe("bg")

    def test_a_live_background_session_is_moved_into_a_tab(self):
        self._bg()
        seen = []

        def opened(argv):
            seen.append(argv)
            return 0
        with mock.patch.object(tab, "cmd_open", side_effect=opened), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["bg"])
        self.assertEqual(rc, 0, out)
        self.assertIn(["claude", "stop", "bg123456"], self.calls("claude"))
        self.assertEqual(seen[0][0], "bg")
        self.assertIn("--resume", seen[0])
        self.assertEqual(seen[0][seen[0].index("--resume") + 1], "bbbbbbbb-2222-3333-4444-555555555555")
        self.assertIn("background bg stopped", out)

    def test_dry_up_of_a_background_session_shows_the_move_and_stops_nothing(self):
        self._bg()
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["bg", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("live in the background", out)
        self.assertIn("--resume bbbbbbbb-", out)
        self.assertEqual([c for c in self.calls("claude") if c[1:2] == ["stop"]], [])
        m.assert_not_called()

    def test_no_role_builds_args_from_recipe_and_opens_in_agents(self):
        seen = []

        def opened(argv):
            seen.append(argv)
            self.live("plain", pid=200, env={"AIA_LAUNCHER": "claude-go"})
            return 0
        self.recipe("plain", args=["--model", "sonnet"])
        with mock.patch.object(tab, "cmd_open", side_effect=opened):
            rc, out = out_of(sessions.up, ["plain", "--provider", "go"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen, [["plain", "--session", "agents", "--cwd", self.project, "--resume", SID, "--", "--model", "sonnet"]])
        self.assertEqual(recipe.read("plain")["launcher"], "claude-go")
        self.assertIn("wrapper check passed", out)

    def test_ephemeral_flag_is_passed_to_tab_open_before_the_extras(self):
        seen = []

        def opened(argv):
            seen.append(argv)
            return 0
        self.recipe("plain")
        with mock.patch.object(tab, "cmd_open", side_effect=opened), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--ephemeral", "--", "--no-verify"])
        self.assertEqual(rc, 0, out)
        self.assertIn("--ephemeral", seen[0])
        self.assertEqual(seen[0][0], "plain")
        self.assertIn("--no-verify", seen[0])

    def test_no_role_up_puts_the_session_model_in_place_of_the_recipes_and_the_explicit_one_wins(self):
        self.config({"terminal": {"adapter": "tmux"}}, user=True)
        for flag, want in ((None, "m-sess"), ("m-call", "m-call")):
            self.world["tmux"] = {"agents": {"panes": [], "windows": []}}
            self.save_world()
            self.recipe("plain", args=["--model", "m-old"], settings={"model": "m-sess"})
            argv = ["plain"] + (["--model", flag] if flag else []) + ["--", "--no-verify"]
            with mock.patch.object(sessions, "check_wrapper", return_value=0):
                rc, out = out_of(sessions.up, argv)
            self.assertEqual(rc, 0, out)
            cmd = self.load_world()["tmux"]["agents"]["commands"][0][2]
            self.assertEqual(cmd.count("--model"), 1, cmd)
            self.assertIn("--model " + want, cmd)

    def _no_role_up(self, recipe_args, settings):
        from aia import config, recipe
        self.config({"terminal": {"adapter": "tmux"}}, user=True)
        self.world["tmux"] = {"agents": {"panes": [], "windows": []}}
        self.save_world()
        self.recipe("plain", args=recipe_args, settings=settings)
        with mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--", "--no-verify"])
        self.assertEqual(rc, 0, out)
        cmds = self.load_world()["tmux"]["agents"]["commands"]
        self.assertEqual(len(cmds), 1, cmds)
        return cmds[0][2]

    @staticmethod
    def _settings_in(command):
        import re, shlex
        m = re.search(r"--settings\s+('[^']*')", command)
        if not m:
            m = re.search(r"--settings=(\S+)", command)
        raw = shlex.split(m.group(1))[0] if m.group(1).startswith("'") else m.group(1)
        return json.loads(raw)

    def test_no_role_up_rebuilds_settings_from_the_recipe(self):
        old = json.dumps({"env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "500000", "AIA_CONTEXT_TIERS": "15 25 35",
                                  "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "35"}}, separators=(",", ":"))
        cmd = self._no_role_up(["--settings", old], {"window": 800000, "tiers": [40, 60, 80]})
        self.assertEqual(cmd.count("--settings"), 1, cmd)
        env = self._settings_in(cmd)["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "800000")
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "40 60 80")
        self.assertEqual(env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"], "80")

    def test_no_role_up_drops_a_provider_profile_file_of_an_old_launch(self):
        self.provider("go")
        prof = os.path.join(os.environ["AI_DELEGATE_PROVIDERS_DIR"], "go.json")
        cmd = self._no_role_up(["--settings", prof], {})
        self.assertNotIn(prof, cmd)

    def test_no_role_up_keeps_a_user_supplied_settings(self):
        old = json.dumps({"env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "500000", "AIA_CONTEXT_TIERS": "15 25 35"}},
                         separators=(",", ":"))
        user = json.dumps({"env": {"MINE": "1"}}, separators=(",", ":"))
        cmd = self._no_role_up(["--settings", old, "--settings", user], {"window": 800000, "tiers": [40, 60, 80]})
        env = self._settings_in(cmd)["env"]
        self.assertEqual(env["MINE"], "1")
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "800000")
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "40 60 80")

    def test_no_role_up_carries_the_persons_extras_and_drops_the_old_plain_snapshot(self):
        snap = json.dumps({"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90", "AIA_CONTEXT_TIERS": "10 20 90"}},
                          separators=(",", ":"))
        cmd = self._no_role_up(["--add-dir", "/x", "--brand-new-flag", "--settings", snap], {})
        self.assertIn("--brand-new-flag", cmd)
        self.assertIn("--add-dir /x", cmd)
        self.assertNotIn("10 20 90", cmd)

    def test_a_role_with_a_recipe_resumes_its_conversation_wherever_aia_runs(self):
        """The panel runs aia from its own directory: a role without `workdir:` would start NEW in that directory.
        The recipe knows the conversation — resume it (tab open then moves to the transcript's own directory)."""
        seen = []

        def opened(argv):
            seen.append(argv)
            self.live("harness", pid=300)
            return 0
        self.recipe("harness")
        with mock.patch.object(tab, "role_file", return_value="/x/harness.md"), \
                mock.patch.object(tab, "transcript_cwd", return_value=self.project), \
                mock.patch.object(tab, "cmd_open", side_effect=opened):
            rc, out = out_of(sessions.up, ["harness"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen, [["harness", "--session", "agents", "--resume", SID]])

    def test_a_session_without_a_role_resumes_from_its_transcripts_directory(self):
        """The recipe's cwd is where the session was last seen; claude looks for the conversation in the directory it
        starts in. A session that changed directory came back as 'no conversation found' / a folder-trust prompt."""
        elsewhere = os.path.join(self.tmp, "start-dir")
        os.makedirs(elsewhere)
        self.recipe("plain")
        self.config({"terminal": {"adapter": "tmux"}}, user=True)
        with mock.patch.object(tab, "transcript_cwd", return_value=elsewhere):
            more = sessions.no_role_args("plain", [])
        self.assertEqual(more[:4], ["--cwd", elsewhere, "--resume", SID])
        with mock.patch.object(tab, "transcript_cwd", return_value=""):
            self.assertEqual(sessions.no_role_args("plain", [])[:2], ["--cwd", self.project])
        with mock.patch.object(tab, "transcript_cwd", return_value=elsewhere):
            self.assertEqual(sessions.no_role_args("plain", ["--new"])[:2], ["--cwd", self.project])

    def test_a_role_with_a_recipe_but_no_transcript_or_with_new_is_not_forced(self):
        self.recipe("harness")
        for extra, cwd in ((["--", "--new"], self.project), ([], "")):
            seen = []
            with mock.patch.object(tab, "role_file", return_value="/x/harness.md"), \
                    mock.patch.object(tab, "transcript_cwd", return_value=cwd), \
                    mock.patch.object(tab, "cmd_open", side_effect=lambda a, seen=seen: seen.append(a) or 0), \
                    mock.patch.object(sessions, "check_wrapper", return_value=0):
                out_of(sessions.up, ["harness"] + extra)
            self.assertNotIn("--resume", seen[0])

    def test_new_flag_drops_resume(self):
        self.recipe("plain")
        self.assertEqual(sessions.no_role_args("plain", ["--new"]), ["--cwd", self.project])

    def test_no_role_no_recipe(self):
        rc, out = out_of(sessions.up, ["ghost"])
        self.assertEqual(rc, 1)
        self.assertIn("nothing to start it from", out)

    def test_dry_shows_and_starts_nothing(self):
        self.recipe("plain")
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--provider", "go", "--dry"])
        self.assertEqual(rc, 0)
        m.assert_not_called()
        self.assertIn("(dry) aia tab open plain --cwd", out)
        self.assertNotIn("launcher", recipe.read("plain"))

    def test_flag_value_missing_or_a_flag_is_refused(self):
        for argv, flag in ((["plain", "--provider", "--dry"], "--provider"), (["plain", "--provider"], "--provider"),
                           (["plain", "--model", "--dry"], "--model")):
            with mock.patch.object(tab, "cmd_open") as m:
                rc, out = out_of(sessions.up, argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("aia up: %s needs a value" % flag, out)
            m.assert_not_called()

    def test_unknown_provider(self):
        rc, out = out_of(sessions.up, ["plain", "--provider", "evil"])
        self.assertEqual(rc, 2)
        self.assertIn("unknown", out)

    def test_wrapper_problem_is_reported(self):
        self.recipe("plain", launcher="claude-go")
        self.live("plain", env={"CLAUDE_CODE_CHILD_SESSION": "1"})
        rc, out = out_of(sessions.check_wrapper, "plain", 1)
        self.assertEqual(rc, 1)
        self.assertIn("CLAUDE_CODE_CHILD_SESSION", out)
        self.assertIn("no AIA_LAUNCHER", out)

    def test_tab_open_uses_the_recipes_launcher(self):
        self.write(os.path.join(self.project, ".claude", "agents", "probe.md"), "---\nname: probe\n---\nx\n")
        self.recipe("probe", launcher="claude-go", user_set=["launcher"])
        self.provider("go")
        opened = []
        with mock.patch.object(tab, "pick_adapter") as pa:
            pa.return_value.NAME = "tmux"
            pa.return_value.open_tab.side_effect = lambda s, n, w, command: opened.append(command)
            out_of(tab.cmd_open, ["probe", "--new", "--no-verify"])
        self.assertTrue(opened[0].split("&& ", 1)[1].startswith("claude-go "), opened)

    def test_model_rides_to_tab_open_for_a_role_session(self):
        M = "Qwen3/Flash-32B:@+[1m]"
        self.recipe("harness")
        seen = []
        with mock.patch.object(tab, "role_file", return_value="/x/harness.md"), \
                mock.patch.object(tab, "transcript_cwd", return_value=self.project), \
                mock.patch.object(tab, "cmd_open", side_effect=lambda a: seen.append(a) or 0), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["harness", "--model", M])
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen, [["harness", "--session", "agents", "--resume", SID, "--", "--model", M]])
        seen = []
        with mock.patch.object(tab, "role_file", return_value="/x/harness.md"), \
                mock.patch.object(tab, "transcript_cwd", return_value=""), \
                mock.patch.object(tab, "cmd_open", side_effect=lambda a: seen.append(a) or 0), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["harness", "--model", M])
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen, [["harness", "--session", "agents", "--", "--model", M]])

    def test_model_overrides_the_recipes_old_model(self):
        M = "qwen3-flash[1m]"
        for old in (["--model", "sonnet"], ["--model=sonnet"]):
            seen = []
            self.recipe("plain", args=old + ["--verbose"])
            with mock.patch.object(tab, "cmd_open", side_effect=lambda a, seen=seen: seen.append(a) or 0), \
                    mock.patch.object(sessions, "check_wrapper", return_value=0):
                rc, out = out_of(sessions.up, ["plain", "--model", M])
            self.assertEqual(rc, 0, out)
            argv = seen[0]
            self.assertEqual(argv.count("--model"), 1, argv)
            self.assertEqual(argv[argv.index("--model") + 1], M)
            self.assertIn("--verbose", argv)
            self.assertEqual(argv[-2:], ["--model", M])

    def test_bad_model_is_a_usage_error_and_starts_nothing(self):
        self.recipe("plain")
        for argv in (["plain", "--model", "bad model"], ["plain", "--model", "-x"], ["plain", "--model"]):
            with mock.patch.object(tab, "cmd_open") as m:
                rc, out = out_of(sessions.up, argv)
            self.assertEqual(rc, 2, (argv, out))
            m.assert_not_called()

    def test_dry_shows_the_model_and_starts_nothing(self):
        self.recipe("plain")
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--model", "m-new", "--dry"])
        self.assertEqual(rc, 0, out)
        m.assert_not_called()
        self.assertIn("--model m-new", out)

    # the wizard: --cwd / --home / --dangerously-skip-permissions / --wake / --relaunch / --task / --task-file -------

    def _bridge(self, rc=0):
        log = os.path.join(self.tmp, "aimost.log")
        path = os.path.join(self.tmp, "aimost")
        self.write(path, "#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + log + "\nexit %d\n" % rc)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        return log

    @staticmethod
    def _bridge_calls(log):
        try:
            with open(log) as f:
                return [ln.rstrip("\n") for ln in f if ln.strip()]
        except OSError:
            return []

    def _wake_list(self, body=""):
        path = os.path.join(self.tmp, "wake.list")
        self.write(path, body)
        os.environ["AIA_WAKE_LIST"] = path
        return path

    def _opens_live(self, seen, name="plain", pid=200, env=None):
        def opened(argv):
            seen.append(argv)
            self.live(name, pid=pid, env=env or {"AIA_LAUNCHER": "claude-go"})
            return 0
        return opened

    def test_one_command_starts_the_tab_wake_and_task_from_a_directory(self):
        self._wake_list()
        log = self._bridge()
        seen, home, wd = [], os.path.join(self.tmp, "home-plain"), os.path.dirname(self.project)
        self.config({"terminal": {"adapter": "tmux"}}, user=True)
        with mock.patch.object(tab, "cmd_open", side_effect=self._opens_live(seen)), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--cwd", wd, "--home", home, "--dangerously-skip-permissions",
                                           "--wake", "--relaunch", "on", "--task", "do the thing"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen, [["plain", "--session", "agents", "--cwd", wd, "--home", home, "--",
                                 "--dangerously-skip-permissions"]])
        self.assertEqual(self._bridge_calls(log),
                         ["wake add plain --relaunch on", "inbox put plain do the thing --from aia --kind message"])
        self.assertIn("wake list: plain added (relaunch on)", out)
        self.assertIn("task delivered to plain's inbox (from aia)", out)

    def test_a_task_file_is_read_and_delivered(self):
        self._wake_list()
        log = self._bridge()
        tf = os.path.join(self.tmp, "task.md")
        self.write(tf, "read the brief and report\n")
        seen = []
        with mock.patch.object(tab, "cmd_open", side_effect=self._opens_live(seen)), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--cwd", self.project, "--task-file", tf])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._bridge_calls(log),
                         ["inbox put plain read the brief and report --from aia --kind message"])

    def test_task_and_task_file_are_refused_together(self):
        tf = os.path.join(self.tmp, "task.md")
        self.write(tf, "x\n")
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--cwd", self.project, "--task", "a", "--task-file", tf])
        self.assertEqual(rc, 2, out)
        self.assertIn("one or the other", out)
        m.assert_not_called()

    def test_a_missing_or_empty_task_file_is_a_usage_error_and_starts_nothing(self):
        for extra in (["--task-file", os.path.join(self.tmp, "nope.md")], ["--task", "  "],
                      ["--task-file", os.path.join(self.tmp, "empty.md")]):
            if extra[0] == "--task-file" and "empty" in extra[1]:
                self.write(extra[1], "")
            with mock.patch.object(tab, "cmd_open") as m:
                rc, out = out_of(sessions.up, ["plain", "--cwd", self.project] + extra)
            self.assertEqual(rc, 2, (extra, out))
            m.assert_not_called()

    def test_wake_leaves_an_existing_entry_alone(self):
        wl = self._wake_list("version = 1\n[[entry]]\nname = \"plain\"\nrelaunch = \"off\"\n")
        log = self._bridge()
        seen = []
        with mock.patch.object(tab, "cmd_open", side_effect=self._opens_live(seen)), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--cwd", self.project, "--wake", "--relaunch", "on"])
        self.assertEqual(rc, 0, out)
        self.assertIn("already in the wake list", out)
        self.assertEqual(self._bridge_calls(log), [])
        self.assertEqual(self.read(wl), "version = 1\n[[entry]]\nname = \"plain\"\nrelaunch = \"off\"\n")

    def test_wake_and_task_without_a_bridge_fail_loudly_after_the_start(self):
        self._wake_list()
        os.environ["AIA_AIMOST"] = "-"
        for extra, want in ((["--wake"], "not added to the wake list"),
                            (["--task", "x"], "not delivered to plain")):
            self.world["agents"] = []
            self.save_world()
            seen = []
            with mock.patch.object(tab, "cmd_open", side_effect=self._opens_live(seen)), \
                    mock.patch.object(sessions, "check_wrapper", return_value=0):
                rc, out = out_of(sessions.up, ["plain", "--cwd", self.project] + extra)
            self.assertEqual(rc, 1, out)
            self.assertEqual(len(seen), 1)
            self.assertIn(want, out)

    def test_dry_prints_the_wizard_plan_and_changes_nothing(self):
        self._wake_list()
        log = self._bridge()
        self.recipe("plain")
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--wake", "--task", "hello", "--dry"])
        self.assertEqual(rc, 0, out)
        m.assert_not_called()
        self.assertIn("(dry) add plain to the ai-most wake list", out)
        self.assertIn("(dry) deliver the task to plain's inbox (5 characters)", out)
        self.assertEqual(self._bridge_calls(log), [])

    def test_cwd_is_refused_for_a_role_and_for_a_missing_directory(self):
        with mock.patch.object(tab, "role_file", return_value="/x/harness.md"), \
                mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["harness", "--cwd", self.project])
        self.assertEqual(rc, 2, out)
        self.assertIn("--cwd is for a session without a role file", out)
        m.assert_not_called()
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--cwd", os.path.join(self.tmp, "no-such-dir")])
        self.assertEqual(rc, 2, out)
        self.assertIn("no directory", out)
        m.assert_not_called()

    def test_no_role_args_with_a_directory_override_does_not_resume_the_recipes_conversation(self):
        self.recipe("plain")
        other = os.path.join(self.tmp, "elsewhere")
        os.makedirs(other)
        self.assertEqual(sessions.no_role_args("plain", [], cwd=other)[:2], ["--cwd", other])
        self.assertNotIn("--resume", sessions.no_role_args("plain", [], cwd=other))
        self.assertIn("--resume", sessions.no_role_args("plain", []))

    def test_provider_for_a_name_without_a_recipe_rides_to_tab_open(self):
        seen = []
        with mock.patch.object(tab, "cmd_open", side_effect=self._opens_live(seen)), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--cwd", self.project, "--provider", "go"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(recipe.read("plain"), None)
        self.assertIn(["--provider", "go"], [seen[0][i:i + 2] for i in range(len(seen[0]) - 1)])
        self.world["agents"] = []
        self.save_world()
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--cwd", self.project, "--provider", "go", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("--provider go", out)
        m.assert_not_called()
        self.config({"providers": {"bot": "claude-bot-x"}}, user=True)
        with mock.patch.object(tab, "cmd_open") as m:
            rc, out = out_of(sessions.up, ["plain", "--cwd", self.project, "--provider", "bot"])
        self.assertEqual(rc, 1, out)
        self.assertIn("identity wrapper", out)
        m.assert_not_called()

    def test_skip_permissions_is_not_duplicated(self):
        self.recipe("plain", args=["--dangerously-skip-permissions", "--verbose"])
        seen = []
        with mock.patch.object(tab, "cmd_open", side_effect=lambda a: seen.append(a) or 0), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            rc, out = out_of(sessions.up, ["plain", "--dangerously-skip-permissions"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen[0].count("--dangerously-skip-permissions"), 1, seen[0])
        self.assertIn("--verbose", seen[0])


class Close(Base):
    def test_busy_is_refused(self):
        self.live("probe", status="busy")
        rc, out = out_of(sessions.close, ["probe", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertIn("--force", out)

    def test_busy_is_closed_with_force(self):
        self.live("probe", status="busy")
        killed = []

        def kill(pid, sig):
            killed.append((pid, sig))
            self.world["agents"] = []
            self.save_world()
        with mock.patch("os.kill", side_effect=kill):
            rc, out = out_of(sessions.close, ["probe", "--yes", "--force"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(killed, [(100, signal.SIGTERM)])

    def test_background_close_stops_by_claude_stop_after_force_when_blocked(self):
        self.world["agents"] = [{"id": "abc12345", "sessionId": SID, "name": "bg", "kind": "background", "status": "idle",
                                 "state": "blocked", "pid": 200}]
        self.save_world()
        rc, out = out_of(sessions.close, ["bg", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertIn("state blocked", out)
        self.assertEqual([c for c in self.calls("claude") if c[1] == "stop"], [])
        rc, out = out_of(sessions.close, ["bg", "--yes", "--force"])
        self.assertEqual(rc, 0, out)
        self.assertIn(["claude", "stop", "abc12345"], self.calls("claude"))

    def test_background_idle_is_closed_without_force(self):
        self.world["agents"] = [{"id": "abc12345", "sessionId": SID, "name": "bg", "kind": "background", "status": "idle",
                                 "state": "done", "pid": 200}]
        self.save_world()
        rc, out = out_of(sessions.close, ["bg", "--yes"])
        self.assertEqual(rc, 0, out)
        self.assertIn(["claude", "stop", "abc12345"], self.calls("claude"))

    def test_not_live(self):
        self.assertEqual(out_of(sessions.close, ["probe"])[0], 1)

    def test_without_yes_only_shows(self):
        self.live("probe")
        with mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["probe"])
        self.assertEqual((rc, k.called), (0, False))
        self.assertIn("show only", out)

    def test_yes_terms_claude_and_its_wrappers_not_tmux(self):
        self.proc(50, 1, ["tmux: server"])
        self.proc(60, 50, ["bash", "-ic", "cd /x && claude -n probe --resume %s; exec bash" % SID])
        self.proc(70, 60, ["/usr/bin/claude", "-n", "probe"])
        self.proc(55, 50, ["bash", "-ic", "cd /x && claude -n probe-other"])  # a neighbour with a longer name: not ours
        self.world["agents"] = [{"id": SID[:8], "sessionId": SID, "name": "probe", "kind": "interactive", "status": "idle", "pid": 70}]
        self.save_world()
        killed = []

        def kill(pid, sig):
            killed.append((pid, sig))
            self.world["agents"] = []  # the session leaves
            self.save_world()
        with mock.patch("os.kill", side_effect=kill):
            rc, out = out_of(sessions.close, ["probe", "--yes"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(killed, [(70, signal.SIGTERM), (60, signal.SIGTERM)])

    def test_windows_by_name_skip_views(self):
        self.world["tmux"] = {"agents": {"windows": ["probe"]}}
        self.save_world()
        from aia import config
        # the fake lists `list-windows -t =<session>` only; -a prints nothing there — the call itself is what we prove
        sessions.tmux_windows(config.load(), "probe")
        self.assertIn(["tmux", "list-windows", "-a", "-F", "#{session_name}\t#{window_id}\t#{window_name}"], self.calls("tmux"))

    def test_close_archives_a_big_transcript_prefix_after_the_stop(self):
        self.config({"transcript": {"archive_over_mb": 0.001}}, user=True)
        self.recipe("probe")
        self.live("probe")
        p = self.transcript(SID, [
            {"type": "custom-title", "customTitle": "probe"},
            {"type": "user", "cwd": self.project, "message": {"content": "x" * 2000}},
            {"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-18T10:00:00.000Z", "uuid": "cb-1",
             "cwd": self.project},
            {"type": "assistant", "n": 1},
        ])
        with open(p, "rb") as f:
            orig = f.read()
        i = orig.rfind(b'"compact_boundary"')
        cut = orig.rfind(b"\n", 0, i) + 1

        def kill(pid, sig):
            self.world["agents"] = []
            self.save_world()
        with mock.patch("os.kill", side_effect=kill):
            rc, out = out_of(sessions.close, ["probe", "--yes"])
        self.assertEqual(rc, 0, out)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), orig[cut:])
        self.assertIn("archived", out)

    def test_extra_wrapper_markers_from_config(self):
        self.proc(60, 1, ["slot-runner", "run", "--", "claude"])
        self.proc(70, 60, ["/usr/bin/claude", "-n", "probe"])
        self.assertEqual(sessions.wrappers(70, "probe", []), [])
        self.assertEqual(sessions.wrappers(70, "probe", ["slot-runner run"]), [60])


class ProviderCheck(Base):
    def test_provider_shows_launcher_and_who(self):
        self.recipe("a", launcher="claude-go", user_set=["launcher"])
        self.recipe("b")
        self.assertIn("launcher=claude-go (set by a person)", out_of(sessions.provider, ["a"])[1])
        self.assertIn("launcher=claude (from the role / process)", out_of(sessions.provider, ["b"])[1])
        self.assertEqual(out_of(sessions.provider, ["none"])[0], 1)

    def test_check_finds_only_wrong_ones(self):
        self.recipe("good", launcher="claude-go")
        self.recipe("bad", launcher="claude-go")
        self.live("good", pid=100, env={"AIA_LAUNCHER": "claude-go"})
        self.live("bad", pid=101, env={"CLAUDE_CODE_CHILD_SESSION": "1"})
        rc, out = out_of(sessions.check, [])
        self.assertEqual(rc, 1)
        self.assertIn("2 problem", out)
        self.assertNotIn("good:", out)

    def test_check_clean(self):
        self.recipe("good", launcher="claude-go")
        self.live("good", env={"AIA_LAUNCHER": "claude-go"})
        self.assertEqual(out_of(sessions.check, [])[0], 0)

    def test_cli_routes(self):
        self.recipe("a")
        self.assertEqual(out_of(cli.main, ["provider", "a"])[0], 0)
        self.assertIn("aia up <name>", out_of(cli.main, ["help"])[1])


class RestartProvider(Base):
    def test_dry_with_provider_records_nothing(self):
        self.recipe("probe")
        self.live("probe")
        rc, out = out_of(restart.main, ["run", "probe", "--provider", "go", "--dry"])
        self.assertEqual(rc, 0)
        self.assertIn("(dry)", out)
        self.assertNotIn("launcher", recipe.read("probe"))

    def test_not_live(self):
        self.assertEqual(out_of(restart.main, ["run", "probe", "--provider", "go", "--dry"])[0], 1)

    def test_provider_recorded_before_run_and_wrapper_checked(self):
        self.recipe("probe")
        self.live("probe", env={"AIA_LAUNCHER": "claude-go"})
        with mock.patch.object(restart, "run", return_value=0) as r:
            rc, out = out_of(restart.main, ["run", "probe", "--provider", "go"])
        self.assertEqual(rc, 0, out)
        r.assert_called_once_with("probe", False, 0.0, "", new=False)
        self.assertEqual(recipe.read("probe")["launcher"], "claude-go")

    def test_a_provider_restart_keeps_the_identity_in_the_recipe(self):
        self.recipe("bot", launcher="claude-bot-x")
        self.live("bot", env={"AIA_LAUNCHER": "claude-go", "AIA_IDENTITY": "claude-bot-x"})  # as the provider wrapper leaves it
        with mock.patch.object(restart, "run", return_value=0) as r:
            rc, out = out_of(restart.main, ["run", "bot", "--provider", "go"])
        self.assertEqual(rc, 0, out)
        r.assert_called_once_with("bot", False, 0.0, "", new=False)
        rec = recipe.read("bot")
        self.assertEqual((rec["launcher"], rec["identity"]), ("claude-go", "claude-bot-x"))
