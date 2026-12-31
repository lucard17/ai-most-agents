"""identity — the account wrapper of a session as its own axis, independent of the provider (spec: identity-spec).
The recipe's `identity` (old shape: a protected `launcher` is read as identity), the discovery of wrappers, the
composition `AIA_INNER=<provider program> <identity> <args>` on every start path, the editor key and `aia session copy`."""

from __future__ import annotations

import io
import json
import os
import shlex
import stat
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import SID, Isolated

from aia import cli_recipe, compact, config, launch, providers, recipe, restart, session_edit, tab
from test_restart import RestartWorld, run as restart_run
from test_restart_provider import SECRET_URL, TENV, on_path
from test_tab import Base as TabBase, run as tab_run

PREFIX = {"protected_launcher_prefixes": ["claude-bot-"]}


def cli(fn, *argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Compose(Isolated):
    def test_no_identity_is_exactly_the_old_command(self):
        self.assertEqual(launch.compose(None, "claude-go", ["-n", "a"]), ["claude-go", "-n", "a"])
        self.assertEqual(launch.compose("", None, ["-n", "a"]), ["claude", "-n", "a"])

    def test_an_identity_runs_the_provider_program_through_aia_inner(self):
        self.assertEqual(launch.compose("claude-bot-x", "claude-go", ["-n", "a"]),
                         ["AIA_INNER=claude-go", "AIA_IDENTITY=claude-bot-x", "claude-bot-x", "-n", "a"])

    def test_an_identity_over_plain_claude_names_the_capped_default_explicitly(self):
        self.assertEqual(launch.compose("claude-bot-x", "claude", ["-n", "a"]),
                         ["AIA_INNER=claude-capped", "AIA_IDENTITY=claude-bot-x", "claude-bot-x", "-n", "a"])

    def test_the_assignment_survives_shell_quoting(self):
        line = " ".join(shlex.quote(a) for a in launch.compose("claude-bot-x", "claude-go", ["-n", "a b"]))
        self.assertEqual(line, "AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x -n 'a b'")

    def test_a_path_with_a_space_stays_an_assignment(self):
        words = launch.compose("claude-bot-x", "/opt/my tools/claude-go", ["-n", "a"])
        line = launch.shell_join(words)
        self.assertTrue(line.startswith("AIA_INNER='/opt/my tools/claude-go' AIA_IDENTITY=claude-bot-x claude-bot-x"), line)
        import subprocess
        out = subprocess.run(["sh", "-c", line.replace("claude-bot-x -n a", "") + "env"], capture_output=True, text=True).stdout
        self.assertIn("AIA_INNER=/opt/my tools/claude-go", out)

    def test_runner_for_a_launch_that_is_not_typed(self):
        self.assertEqual(launch.runner("claude-bot-x", "claude-go"),
                         ("claude-bot-x", {"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"}))
        self.assertEqual(launch.runner("claude-bot-x", "claude"),
                         ("claude-bot-x", {"AIA_INNER": "claude-capped", "AIA_IDENTITY": "claude-bot-x"}))
        self.assertEqual(launch.runner(None, "claude-go"), ("claude-go", {"AIA_INNER": None, "AIA_IDENTITY": None}))


class Discovery(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = on_path(self, "claude-bot-a", "claude-bot-b", "claude-go", "tool-extra")
        os.chmod(os.path.join(self.bin, "claude-bot-b"), 0o644)  # not executable: not an identity
        os.makedirs(os.path.join(self.bin, "claude-bot-dir"))  # a directory is not a wrapper

    def test_executables_with_a_protected_prefix_sorted_and_names_only(self):
        self.assertEqual(providers.identities(dict(PREFIX)), ["claude-bot-a"])

    def test_the_config_list_adds_names(self):
        got = providers.identities(dict(PREFIX, identities=["tool-extra", "/opt/x/other-wrapper"]))
        self.assertEqual(got, ["claude-bot-a", "other-wrapper", "tool-extra"])

    def test_nothing_is_an_identity_by_default(self):
        self.assertEqual(providers.identities({}), [])
        self.assertFalse(providers.is_identity({}, "claude-bot-a"))

    def test_is_identity_by_prefix_or_list_and_by_basename(self):
        cfg = dict(PREFIX, identities=["tool-extra"])
        self.assertTrue(providers.is_identity(cfg, "claude-bot-a"))
        self.assertTrue(providers.is_identity(cfg, "/x/y/claude-bot-zzz"))
        self.assertTrue(providers.is_identity(cfg, "tool-extra"))
        self.assertFalse(providers.is_identity(cfg, "claude-go"))

    def test_a_wrapper_file_is_never_read(self):
        with mock.patch("builtins.open", side_effect=AssertionError("read")):
            providers.identities(dict(PREFIX))


class Recipe(Isolated):
    def setUp(self):
        super().setUp()
        self.config(PREFIX, user=True)
        self.bin = on_path(self, "claude-bot-x", "claude-go")

    def old_shape(self, **more):
        data = dict(name="bot", session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[],
                    launcher="claude-bot-x", user_set=["launcher"])
        data.update(more)
        recipe._write(data)

    def test_an_old_recipe_with_a_protected_launcher_is_read_as_identity(self):
        self.old_shape()
        rec = recipe.read("bot")
        self.assertEqual(rec["identity"], "claude-bot-x")
        self.assertNotIn("launcher", rec)
        self.assertEqual(rec["user_set"], ["identity"])

    def test_the_old_file_is_not_touched_by_reading_and_the_new_shape_comes_with_the_next_write(self):
        self.old_shape()
        before = self.read(recipe.path("bot"))
        recipe.read("bot")
        self.assertEqual(self.read(recipe.path("bot")), before)
        recipe.set_settings("bot", {"window": 700000})
        raw = json.loads(self.read(recipe.path("bot")))
        self.assertEqual((raw["identity"], raw.get("launcher"), raw["user_set"]), ("claude-bot-x", None, ["identity"]))
        self.assertEqual(raw["command"].split(" && ")[1].split()[2], "claude-bot-x")

    def test_a_launcher_that_is_not_protected_stays_a_launcher(self):
        self.old_shape(launcher="claude-go")
        rec = recipe.read("bot")
        self.assertEqual((rec["launcher"], rec.get("identity"), rec["user_set"]), ("claude-go", None, ["launcher"]))

    def test_without_protected_prefixes_nothing_migrates(self):
        self.config({"protected_launcher_prefixes": []}, user=True)
        self.old_shape()
        self.assertEqual(recipe.read("bot")["launcher"], "claude-bot-x")

    def test_a_recorded_launcher_that_was_not_the_persons_word_migrates_too(self):
        self.old_shape(user_set=[])
        rec = recipe.read("bot")
        self.assertEqual((rec["identity"], rec["user_set"]), ("claude-bot-x", []))

    def test_the_command_composes_identity_and_provider(self):
        recipe._write(dict(name="bot", session_id=SID, cwd=self.project, agent="devops", kind="interactive",
                           args=["--x"], launcher="claude-go", identity="claude-bot-x", user_set=[]))
        cmd = recipe.read("bot")["command"]
        self.assertEqual(cmd, "cd %s && AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x --x --agent devops -n bot --resume %s"
                         % (shlex.quote(self.project), SID))

    def test_set_identity_and_clear_it(self):
        recipe._write(dict(name="bot", session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[]))
        rc, out, _ = cli(cli_recipe.main, "set", "bot", "identity", "claude-bot-x")
        self.assertEqual(rc, 0, out)
        rec = recipe.read("bot")
        self.assertEqual((rec["identity"], rec["user_set"]), ("claude-bot-x", ["identity"]))
        rc, out, _ = cli(cli_recipe.main, "set", "bot", "identity", "-")
        self.assertEqual(rc, 0, out)
        rec = recipe.read("bot")
        self.assertIsNone(rec["identity"])
        self.assertIn("identity", rec["user_set"])  # the person's word: a process cannot say otherwise

    def test_set_identity_refuses_a_program_that_is_not_on_the_path(self):
        recipe._write(dict(name="bot", session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[]))
        rc, _, err = cli(cli_recipe.main, "set", "bot", "identity", "claude-bot-ghost")
        self.assertEqual(rc, 2)
        self.assertIn("not an executable", err)
        self.assertNotIn("identity", recipe.read("bot"))

    def test_an_account_wrapper_typed_as_the_old_launcher_becomes_the_identity(self):
        recipe._write(dict(name="bot", session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[],
                           launcher="claude-go", user_set=["launcher"]))
        rc, _, _ = cli(cli_recipe.main, "set", "bot", "launcher", "claude-bot-x")
        self.assertEqual(rc, 0)
        rec = recipe.read("bot")
        self.assertEqual((rec["launcher"], rec["identity"]), ("claude-go", "claude-bot-x"))

    def test_the_hook_records_the_identity_of_the_process_and_not_as_a_launcher(self):
        self.proc(900, 1, ["/usr/bin/claude", "-n", "bot"], {"AIA_LAUNCHER": "claude-bot-x"})
        recipe.record(config.load(), SID, self.project, 900, "interactive", {"AIA_LAUNCHER": "claude-bot-x"})
        rec = recipe.read("bot")
        self.assertEqual(rec["identity"], "claude-bot-x")
        self.assertNotIn("launcher", rec)

    def test_a_cleared_identity_stays_cleared_through_the_hook(self):
        recipe._write(dict(name="bot", session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[],
                           identity=None, user_set=["identity"]))
        self.proc(900, 1, ["/usr/bin/claude", "-n", "bot"], {"AIA_LAUNCHER": "claude-bot-x"})
        recipe.record(config.load(), SID, self.project, 900, "interactive", {"AIA_LAUNCHER": "claude-bot-x"})
        self.assertIsNone(recipe.read("bot")["identity"])


class Return(RestartWorld):
    """`aia restart run` types the composed line; the live process came through the wrapper."""

    def setUp(self):
        super().setUp()
        self.config(PREFIX, user=True)
        self.config({"restart": {"up_timeout": 1, "fresh_env": False}, "context": {"tiers": [["probe", 20, 35, 50]]}})
        self.bin = on_path(self, "claude-bot-x", "claude-go")
        self.proc(100, 1, ["/usr/bin/claude", "--dangerously-skip-permissions", "--agent", "probe-role", "-n", "probe",
                           "--resume", "probe"], dict(TENV, AIA_LAUNCHER="claude-bot-x"), start="500")

    def rec(self, **more):
        data = dict(name="probe", session_id="x", cwd=self.wd, agent="probe-role", kind="interactive", args=[],
                    user_set=[])
        data.update(more)
        recipe._write(data)

    def test_an_old_recipe_returns_through_the_same_wrapper_with_the_variables_explicit(self):
        self.rec(launcher="claude-bot-x", user_set=["launcher"], args=["--dangerously-skip-permissions"])  # what the hook recorded
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.lines()[-1].startswith("cd %s && AIA_INNER=claude-capped AIA_IDENTITY=claude-bot-x claude-bot-x --dangerously-skip-permissions --agent probe-role"
                                                    % shlex.quote(self.wd)), self.lines()[-1])

    def test_the_process_alone_says_the_identity_without_a_recipe_launcher(self):
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.lines()[-1].startswith("cd %s && AIA_INNER=claude-capped AIA_IDENTITY=claude-bot-x claude-bot-x " % shlex.quote(self.wd)), self.lines()[-1])

    def test_a_provider_and_an_identity_compose(self):
        self.rec(launcher="claude-go", identity="claude-bot-x", user_set=["launcher", "identity"])
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        back = self.lines()[-1]
        self.assertTrue(back.startswith("cd %s && AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x " % shlex.quote(self.wd)), back)
        self.assertIn("--resume ", back)
        self.assertEqual(back.count("--settings"), 1)  # the provider's profile once, from the builder

    def test_the_identity_of_the_recipe_beats_the_process(self):
        self.rec(identity=None, user_set=["identity"])  # cleared: no wrapper any more
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.lines()[-1].startswith("cd %s && claude " % shlex.quote(self.wd)), self.lines()[-1])

    def test_an_identity_that_is_gone_refuses_before_anything_is_stopped(self):
        self.rec(identity="claude-bot-ghost", user_set=["identity"])
        before = self.typed()
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("identity wrapper", err)
        self.assertEqual(self.typed(), before)

    def test_return_command_itself_stays_the_provider_program(self):
        self.rec(launcher="claude-go", identity="claude-bot-x", user_set=["launcher", "identity"])
        got = restart.return_command(config.load(), 100, "x", "probe", recipe.read("probe"))
        self.assertEqual(got[0], "claude-go")

    def test_the_return_identity_rules(self):
        cfg = config.load()
        self.assertEqual(restart.return_identity(cfg, 100, {}, "probe"), "claude-bot-x")  # the process's AIA_LAUNCHER
        self.assertIsNone(restart.return_identity(cfg, 100, {}, "probe", env={}))
        self.assertEqual(restart.return_identity(cfg, None, {"identity": "claude-bot-x"}, "probe"), "claude-bot-x")
        self.assertEqual(restart.return_identity(
            cfg, 100, {}, "probe", env={"AIA_LAUNCHER": "claude-go", "AIA_IDENTITY": "claude-bot-x"}), "claude-bot-x")
        self.assertEqual(restart.return_program(cfg, 100, {}, "probe", env={"AIA_LAUNCHER": "claude-bot-x"}), "claude")
        self.assertEqual(restart.return_program(
            cfg, 100, {}, "probe", env={"AIA_LAUNCHER": "claude-go", "AIA_IDENTITY": "claude-bot-x"}), "claude-go")

    def test_a_self_restart_request_refuses_a_missing_identity_in_the_turn(self):
        self.rec(identity="claude-bot-ghost", user_set=["identity"])
        with mock.patch.object(restart.recipe, "refresh"):
            self.named("00000000-0000-0000-0000-000000000009", "probe")
            os.environ["CLAUDE_CODE_SESSION_ID"] = "00000000-0000-0000-0000-000000000009"
            self.proc(os.getpid(), 100, ["python3", "-m", "aia", "restart", "self"])
            rc, _, err = restart_run("self")
        self.assertEqual(rc, 1)
        self.assertIn("identity wrapper", err)


class Starts(TabBase):
    def setUp(self):
        super().setUp()
        self.config(PREFIX, user=True)
        self.bin = on_path(self, "claude-bot-x", "claude-go")
        self.config({"providers": {"claude": "claude", "go": "claude-go"}}, user=True)

    def rec(self, name, **more):
        data = dict(name=name, session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[], user_set=[])
        data.update(more)
        recipe._write(data)

    def test_tab_open_composes_the_identity_with_the_provider(self):
        self.rec("reviewer", launcher="claude-go", identity="claude-bot-x", user_set=["launcher", "identity"])
        rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        cmd = self.tab_command("reviewer")
        self.assertTrue(cmd.startswith("cd %s && AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x " % self.project), cmd)
        self.assertIn("--agent reviewer -n reviewer", cmd)

    def test_tab_open_with_an_identity_over_plain_claude(self):
        self.rec("reviewer", identity="claude-bot-x", user_set=["identity"])
        rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && AIA_INNER=claude-capped AIA_IDENTITY=claude-bot-x claude-bot-x --agent reviewer" % self.project),
                        self.tab_command("reviewer"))

    def test_tab_open_of_an_old_recipe_is_as_before(self):
        self.rec("reviewer", launcher="claude-bot-x", user_set=["launcher"])
        rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && AIA_INNER=claude-capped AIA_IDENTITY=claude-bot-x claude-bot-x --agent reviewer" % self.project),
                        self.tab_command("reviewer"))

    def test_a_provider_on_the_call_keeps_the_identity(self):
        self.rec("reviewer", identity="claude-bot-x", user_set=["identity"])
        rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify", "--provider", "go"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x " % self.project),
                        self.tab_command("reviewer"))

    def test_the_identity_flag_of_a_new_session_beats_the_role_and_the_recipe(self):
        rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify", "--identity", "claude-bot-x", "--provider", "go"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x " % self.project),
                        self.tab_command("reviewer"))

    def test_the_identity_flag_refuses_what_is_not_discovered_and_opens_no_tab(self):
        for bad in ("claude-go", "nope"):
            rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify", "--identity", bad])
            self.assertEqual(rc, 2, bad)
            self.assertIn("not a discovered identity", err)
        self.assertEqual(self.new_tab_calls(), [])

    def test_the_sessions_identity_comes_from_its_recipe_whatever_the_role_line(self):
        # an older role line named a wrapper program first: the word is dropped, the account is the recipe's only
        self.role("devops", "launch: claude-bot-x --agent {role} -n {name}\n")
        self.rec("devops", identity="claude-bot-x", user_set=["identity"])
        rc, _, err = tab_run(["open", "devops", "--new", "--no-verify", "--provider", "go"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("devops").startswith("cd %s && AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x " % self.project),
                        self.tab_command("devops"))

    def test_the_persons_cleared_identity_stays_cleared(self):
        self.role("devops", "launch: claude-bot-x --agent {role} -n {name}\n")
        self.rec("devops", identity=None, user_set=["identity"])
        rc, _, err = tab_run(["open", "devops", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertNotIn("claude-bot-x", self.tab_command("devops"))

    def test_a_background_start_runs_the_wrapper_with_aia_inner(self):
        self.rec("reviewer", launcher="claude-go", identity="claude-bot-x", user_set=["launcher", "identity"])
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(tab.claude, "run", return_value=done) as r, mock.patch.object(tab.home, "wait_sid_by_name"):
            rc, _, err = tab_run(["bg", "reviewer", "hello", "--no-verify"])
        self.assertEqual(rc, 0, err)
        kw = r.call_args.kwargs
        self.assertEqual((kw["program"], kw["env_add"]), ("claude-bot-x", {"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"}))

    def test_a_background_resume_after_compaction_keeps_the_identity(self):
        self.rec("reviewer", launcher="claude-go", identity="claude-bot-x", user_set=["launcher", "identity"])
        cfg = config.load()
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(compact, "_bg_wait", return_value=True), \
                mock.patch.object(compact, "_bg_state", return_value=({"id": "x"}, "idle")), \
                mock.patch.object(compact.claude, "run", return_value=done) as r, \
                mock.patch.object(compact.home, "wait_sid_by_name", return_value="new-sid"), \
                mock.patch.object(compact.home, "rebind", return_value=""):
            new = compact.relaunch_bg(cfg, SID, self.project, "reviewer", "/wake-up", lambda m: None)
        self.assertEqual(new, "new-sid")
        resumed = [c for c in r.call_args_list if "--bg" in c.args[0]][0]
        self.assertEqual((resumed.kwargs["program"], resumed.kwargs["env_add"]),
                         ("claude-bot-x", {"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"}))



class Editor(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = on_path(self, "claude-bot-x", "claude-bot-y", "claude-go")
        self.config({"providers": {"claude": "claude", "go": "claude-go"}, **PREFIX}, user=True)
        self.provider("go", model="m-flash", aia={"max_context": {"m-flash": 1000000}})
        self.rec("probe")

    def rec(self, name, **more):
        data = {"name": name, "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
                "args": [], "user_set": []}
        data.update(more)
        recipe._write(data)

    def live(self, env, name="probe", pid=100):
        self.proc(pid, 1, ["claude", "-n", name], env)
        self.load_world()
        self.world.setdefault("agents", []).append({"id": SID[:8], "sessionId": SID, "name": name, "kind": "interactive",
                                                     "status": "idle", "pid": pid, "cwd": self.project})
        self.save_world()

    def test_show_lists_the_discovered_identities_and_the_recipes_one(self):
        d = session_edit.show("probe")
        e = d["keys"]["identity"]
        self.assertEqual((e["value"], e["own"], e["source"], e["when"], e["choices"]),
                         (None, None, "default", "restart", ["claude-bot-x", "claude-bot-y"]))
        self.assertEqual(d["identities"], ["claude-bot-x", "claude-bot-y"])
        self.rec("probe", identity="claude-bot-x", user_set=["identity"])
        e = session_edit.show("probe")["keys"]["identity"]
        self.assertEqual((e["value"], e["own"], e["source"]), ("claude-bot-x", "claude-bot-x", "recipe"))
        self.rec("probe", identity="claude-bot-x")  # recorded from the process, not the person's word: still the recipe's own
        self.assertEqual(session_edit.show("probe")["keys"]["identity"]["own"], "claude-bot-x")

    def test_an_old_recipe_shows_its_wrapper_as_the_identity_and_the_provider_as_plain(self):
        self.rec("probe", launcher="claude-bot-x", user_set=["launcher"])
        k = session_edit.show("probe")["keys"]
        self.assertEqual(k["identity"]["value"], "claude-bot-x")
        self.assertEqual(k["provider"]["value"], "claude")

    def test_show_never_reads_a_wrapper_and_prints_names_only(self):
        self.rec("probe", identity="claude-bot-x", user_set=["identity"])
        text = json.dumps(session_edit.show("probe"))
        self.assertNotIn(self.bin, text)

    def test_pending_compares_the_recipe_identity_with_the_live_process(self):
        self.rec("probe", identity="claude-bot-x", user_set=["identity"])
        self.live({"AIA_LAUNCHER": "claude-bot-x"})
        k = session_edit.show("probe")["keys"]
        self.assertEqual((k["identity"]["pending"], k["identity"]["live"]), (False, "claude-bot-x"))
        self.assertFalse(k["provider"]["pending"])  # a wrapper on its own is plain claude underneath
        self.rec("probe", identity="claude-bot-y", user_set=["identity"])
        k = session_edit.show("probe")["keys"]
        self.assertTrue(k["identity"]["pending"])

    def test_a_live_session_without_a_wrapper_is_pending_when_one_is_set(self):
        self.rec("probe", identity="claude-bot-x", user_set=["identity"])
        self.live({})
        e = session_edit.show("probe")["keys"]["identity"]
        self.assertEqual((e["pending"], e["live"]), (True, None))
        self.rec("probe")
        self.assertFalse(session_edit.show("probe")["keys"]["identity"]["pending"])

    def test_the_wrapper_may_say_its_name_again_for_an_inner_provider(self):
        self.rec("probe", launcher="claude-go", identity="claude-bot-x", user_set=["launcher", "identity"])
        self.live({"AIA_LAUNCHER": "claude-go", "AIA_IDENTITY": "claude-bot-x"})
        k = session_edit.show("probe")["keys"]
        self.assertFalse(k["identity"]["pending"])
        self.assertFalse(k["provider"]["pending"])

    def test_set_and_clear_the_identity(self):
        r = session_edit.apply("probe", {"identity": "claude-bot-x"})
        self.assertEqual((r["errors"], r["restart"], r["applied"]), ({}, ["identity"], {"identity": "claude-bot-x"}))
        self.assertEqual(recipe.read("probe")["identity"], "claude-bot-x")
        r = session_edit.apply("probe", {"identity": "default"})
        self.assertEqual((r["errors"], r["applied"]), ({}, {"identity": None}))
        self.assertIsNone(recipe.read("probe")["identity"])
        self.assertIn("identity", recipe.read("probe")["user_set"])

    def test_a_bad_or_undiscovered_name_is_refused_and_nothing_is_written(self):
        for bad in ("claude-go", "nope", "../x", "claude-bot-ghost", "claude-bot-x claude"):
            r = session_edit.apply("probe", {"identity": bad, "model": "m-flash"})
            self.assertIn("identity", r["errors"], bad)
            self.assertIn("not a discovered identity", r["errors"]["identity"])
            self.assertEqual(r["written"], [])
        self.assertNotIn("identity", recipe.read("probe"))
        self.assertIsNone(recipe.read("probe").get("settings"))

    def test_a_dry_run_writes_nothing(self):
        r = session_edit.apply("probe", {"identity": "claude-bot-x"}, dry=True)
        self.assertEqual((r["errors"], r["written"]), ({}, []))
        self.assertNotIn("identity", recipe.read("probe"))

    def test_identity_and_provider_are_set_together(self):
        r = session_edit.apply("probe", {"identity": "claude-bot-x", "provider": "go"})
        self.assertEqual(r["errors"], {})
        rec = recipe.read("probe")
        self.assertEqual((rec["identity"], rec["launcher"]), ("claude-bot-x", "claude-go"))
        self.assertEqual(rec["command"].split(" && ")[1].split(" ")[:2], ["AIA_INNER=claude-go", "AIA_IDENTITY=claude-bot-x"])

    def test_the_cli_sets_shows_and_clears(self):
        rc, out, err = cli(session_edit.main, "set", "probe", "identity=claude-bot-y")
        self.assertEqual(rc, 0, err)
        self.assertIn("identity = claude-bot-y  (acts at the next start)", out)
        rc, out, _ = cli(session_edit.main, "show", "probe")
        self.assertRegex(out, r"identity\s+claude-bot-y")
        rc, out, _ = cli(session_edit.main, "set", "probe", "identity=default")
        self.assertEqual(rc, 0)
        self.assertIsNone(recipe.read("probe")["identity"])


class Copy(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = on_path(self, "claude-bot-x", "claude-go")
        self.config({"providers": {"claude": "claude", "go": "claude-go"}, **PREFIX}, user=True)
        recipe._write({"name": "devops", "session_id": SID, "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": ["--dangerously-skip-permissions"], "launcher": "claude-go",
                       "identity": "claude-bot-x", "env_read": True, "applied_model": "m1",
                       "user_set": ["agent", "launcher", "identity", "cwd"],
                       "settings": {"model": "m-flash", "tiers": [40, 60, 80], "ping": {"mode": "force"}}})

    def test_the_fields_are_copied_under_a_new_name_with_no_conversation(self):
        res = session_edit.copy("devops", "devops-2")
        self.assertEqual(res["copied"], ["agent", "identity", "launcher", "args", "settings", "cwd"])
        new = recipe.read("devops-2")
        self.assertEqual((new["name"], new["agent"], new["identity"], new["launcher"], new["args"]),
                         ("devops-2", "devops", "claude-bot-x", "claude-go", ["--dangerously-skip-permissions"]))
        self.assertEqual(new["settings"], {"model": "m-flash", "tiers": [40, 60, 80], "ping": {"mode": "force"}})
        self.assertNotIn("session_id", new)
        for f in ("env_read", "applied_model", "launcher_unknown", "provider_vars"):
            self.assertNotIn(f, new)
        self.assertEqual(sorted(new["user_set"]), ["agent", "identity", "launcher"])
        self.assertNotIn("--resume", new["command"])
        self.assertIn("AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x", new["command"])

    def test_a_copy_is_marked_as_having_its_args_so_the_first_start_does_not_read_them_from_its_line(self):
        session_edit.copy("devops", "devops-2")
        self.assertTrue(recipe.read("devops-2")["args_observed"])

    def test_the_source_is_untouched_and_settings_are_not_shared(self):
        before = self.read(recipe.path("devops"))
        session_edit.copy("devops", "devops-2")
        self.assertEqual(self.read(recipe.path("devops")), before)
        recipe.set_settings("devops-2", {"window": 500000})
        self.assertEqual(recipe.settings("devops")["tiers"], [40, 60, 80])

    def test_an_existing_name_a_bad_name_and_no_recipe_are_refused(self):
        session_edit.copy("devops", "devops-2")
        for src, dst, word in (("devops", "devops-2", "already exists"), ("devops", "devops", "already exists"),
                               ("devops", "../x", "not a session name"), ("devops", "", "not a session name"),
                               ("ghost", "new", "no recipe")):
            with self.assertRaises(session_edit.CopyRefused) as cm:
                session_edit.copy(src, dst)
            self.assertIn(word, str(cm.exception))
        self.assertIsNone(recipe.read("new"))

    def test_a_live_session_with_that_name_blocks_the_copy(self):
        self.proc(100, 1, ["claude", "-n", "taken"])
        self.load_world()
        self.world["agents"] = [{"id": "x", "sessionId": SID, "name": "taken", "kind": "interactive",
                                 "status": "idle", "pid": 100, "cwd": self.project}]
        self.save_world()
        with self.assertRaises(session_edit.CopyRefused):
            session_edit.copy("devops", "taken")

    def test_dry_writes_nothing(self):
        res = session_edit.copy("devops", "devops-2", dry=True)
        self.assertTrue(res["dry"])
        self.assertIsNone(recipe.read("devops-2"))

    def test_an_old_shape_source_copies_as_identity(self):
        recipe._write({"name": "old", "session_id": SID, "cwd": self.project, "agent": "devops", "kind": "interactive",
                       "args": [], "launcher": "claude-bot-x", "user_set": ["launcher"]})
        session_edit.copy("old", "old-2")
        raw = json.loads(self.read(recipe.path("old-2")))
        self.assertEqual((raw["identity"], raw.get("launcher"), raw["user_set"]), ("claude-bot-x", None, ["identity"]))

    def test_the_cli_prints_names_only_and_exits_by_the_rules(self):
        rc, out, err = cli(session_edit.main, "copy", "devops", "devops-2", "--dry")
        self.assertEqual((rc, err), (0, ""), out)
        self.assertIn("(dry) devops -> devops-2", out)
        self.assertNotIn("dangerously", out)
        self.assertNotIn(self.project, out)
        rc, out, _ = cli(session_edit.main, "copy", "devops", "devops-2", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["to"], "devops-2")
        rc, out, err = cli(session_edit.main, "copy", "devops", "devops-2")
        self.assertEqual(rc, 1)
        self.assertIn("already exists", err)
        rc, out, _ = cli(session_edit.main, "copy", "devops", "devops-3", "--json")
        rc, out, _ = cli(session_edit.main, "copy", "devops", "devops-2", "--json")
        self.assertEqual((rc, "error" in json.loads(out)), (1, True))
        self.assertEqual(cli(session_edit.main, "copy", "devops")[0], 2)
        self.assertEqual(cli(session_edit.main, "copy", "devops", "a", "b")[0], 2)

    def test_the_copy_starts_through_aia_up(self):
        """A copy of a session without a role file is started from its recipe: directory, no `--resume`, the composition."""
        from aia import sessions
        recipe._write({"name": "plain", "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
                       "args": [], "launcher": "claude-go", "identity": "claude-bot-x", "user_set": ["identity"]})
        session_edit.copy("plain", "plain-2")
        seen = []
        with mock.patch.object(tab, "cmd_open", side_effect=lambda argv: seen.append(argv) or 0), \
                mock.patch.object(sessions, "check_wrapper", return_value=0):
            sessions.up(["plain-2"])
        self.assertEqual(seen[0][0], "plain-2")
        self.assertNotIn("--resume", seen[0])
        self.assertIn("--cwd", seen[0])


class Review(TabBase):
    """The blind review's findings: each reproduced first."""

    def setUp(self):
        super().setUp()
        self.config(dict(PREFIX, identities=["my-wrapper"]), user=True)
        self.bin = on_path(self, "claude-bot-x", "claude-bot-y", "claude-go", "my-wrapper")
        self.config({"providers": {"claude": "claude", "go": "claude-go"}}, user=True)

    def rec(self, name, **more):
        data = dict(name=name, session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[], user_set=[])
        data.update(more)
        recipe._write(data)

    def test_the_identity_survives_a_provider_change_through_the_hook_of_the_new_process(self):
        from aia import providers
        self.rec("bot", identity="claude-bot-x")  # recorded by an earlier hook, not the person's word
        self.assertEqual(providers.apply(config.load(), "bot", "go", False, lambda m: None), 0)
        words = launch.compose(recipe.read("bot")["identity"], recipe.read("bot")["launcher"], [])
        env = dict(w.split("=", 1) for w in words if w.startswith("AIA_"))
        self.assertEqual(env, {"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"})
        env["AIA_LAUNCHER"] = "claude-go"  # the provider wrapper overwrites it
        self.proc(900, 1, ["/usr/bin/claude", "-n", "bot"], env)
        recipe.record(config.load(), SID, self.project, 900, "interactive", env)
        rec = recipe.read("bot")
        self.assertEqual((rec["identity"], rec["launcher"]), ("claude-bot-x", "claude-go"))

    def test_env_the_provider_wrapper_leaves_without_aia_identity_would_lose_it(self):
        self.rec("bot", identity="claude-bot-x")
        env = {"AIA_LAUNCHER": "claude-go"}
        self.proc(900, 1, ["/usr/bin/claude", "-n", "bot"], env)
        recipe.record(config.load(), SID, self.project, 900, "interactive", env)
        self.assertNotIn("identity", recipe.read("bot"))  # why every start path sets AIA_IDENTITY itself

    def run_bg(self, env):
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.dict(os.environ, env), mock.patch.object(tab.claude.subprocess, "run", return_value=done) as r, \
                mock.patch.object(tab.home, "wait_sid_by_name"):
            rc, _, err = tab_run(["bg", "reviewer", "hello", "--no-verify"])
        self.assertEqual(rc, 0, err)
        return r.call_args.args[0], r.call_args.kwargs["env"]

    def test_a_background_start_does_not_inherit_the_callers_inner_and_identity(self):
        self.rec("reviewer", identity="claude-bot-y", user_set=["identity"])
        argv, env = self.run_bg({"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"})
        self.assertEqual(os.path.basename(argv[0]), "claude-bot-y")
        self.assertEqual((env["AIA_INNER"], env["AIA_IDENTITY"]), ("claude-capped", "claude-bot-y"))

    def test_a_background_start_without_an_identity_strips_both(self):
        self.rec("reviewer")
        _, env = self.run_bg({"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"})
        self.assertNotIn("AIA_INNER", env)
        self.assertNotIn("AIA_IDENTITY", env)

    def test_a_tab_without_an_identity_unsets_what_the_caller_carries(self):
        self.rec("reviewer")
        with mock.patch.dict(os.environ, {"AIA_IDENTITY": "claude-bot-x"}):
            rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && unset AIA_INNER AIA_IDENTITY && claude " % self.project),
                        self.tab_command("reviewer"))

    def test_a_tab_with_an_identity_sets_both_explicitly_whatever_the_caller_carries(self):
        self.rec("reviewer", identity="claude-bot-y", user_set=["identity"])
        with mock.patch.dict(os.environ, {"AIA_INNER": "claude-go", "AIA_IDENTITY": "claude-bot-x"}):
            rc, _, err = tab_run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith(
            "cd %s && AIA_INNER=claude-capped AIA_IDENTITY=claude-bot-y claude-bot-y " % self.project), self.tab_command("reviewer"))

    def test_a_copy_without_a_role_file_starts_with_its_role_provider_and_identity(self):
        from aia import sessions
        # the source as the hook wrote it: nothing of this is the person's word
        self.rec("devops", agent="devops", launcher="claude-go", identity="claude-bot-x", env_read=True)
        session_edit.copy("devops", "devops-2")
        seen = []
        real = tab.cmd_open
        with mock.patch.object(tab, "cmd_open", side_effect=lambda argv: seen.append(argv) or real(argv)), \
                mock.patch.object(tab, "verify", return_value=None), mock.patch.object(sessions, "check_wrapper", return_value=0):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = sessions.up(["devops-2"])
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        cmd = self.tab_command("devops-2")
        self.assertIn("AIA_INNER=claude-go AIA_IDENTITY=claude-bot-x claude-bot-x", cmd)
        self.assertIn("--agent devops", cmd)
        self.assertNotIn("--resume", cmd)

    def test_a_copy_takes_launcher_and_identity_as_the_persons_words(self):
        self.rec("devops", launcher="claude-go", identity="claude-bot-x")
        session_edit.copy("devops", "devops-2")
        self.assertEqual(sorted(recipe.read("devops-2")["user_set"]), ["identity", "launcher"])

    def test_a_copy_that_is_a_background_or_an_unknown_provider_session_is_refused(self):
        self.rec("bgs", kind="background")
        self.rec("unk", launcher_unknown=True, provider_vars=["ANTHROPIC_BASE_URL"])
        for src, word in (("bgs", "background"), ("unk", "launcher is unknown")):
            with self.assertRaises(session_edit.CopyRefused) as cm:
                session_edit.copy(src, src + "-2")
            self.assertIn(word, str(cm.exception))
            self.assertIsNone(recipe.read(src + "-2"))

    def test_two_copies_to_one_name_cannot_both_succeed(self):
        self.rec("devops", identity="claude-bot-x")
        real = session_edit.claude.by_name

        def rival(name):  # the other copy lands between the checks and the write
            recipe._write(dict(name=name, session_id=SID, cwd=self.project, agent=None, kind="interactive", args=[], user_set=[]))
            return real(name)
        with mock.patch.object(session_edit.claude, "by_name", side_effect=rival):
            with self.assertRaises(session_edit.CopyRefused) as cm:
                session_edit.copy("devops", "devops-2")
        self.assertIn("already exists", str(cm.exception))
        self.assertNotIn("identity", recipe.read("devops-2"))  # the rival's recipe stands
        self.assertEqual([f for f in os.listdir(os.path.dirname(recipe.path("x"))) if f.endswith(".tmp")], [])

    def test_the_wrapper_that_does_not_run_aia_inner_is_reported(self):
        from aia import sessions
        self.rec("probe", launcher="claude-go", identity="claude-bot-x")
        self.proc(100, 1, ["claude", "-n", "probe"], {"AIA_LAUNCHER": "claude-bot-x", "AIA_INNER": "claude-go"})
        self.assertIn("does not run AIA_INNER", " ".join(sessions.wrapper_problems("probe", 100)))
        self.proc(101, 1, ["claude", "-n", "probe"], {"AIA_LAUNCHER": "claude-go", "AIA_IDENTITY": "claude-bot-x"})
        self.assertEqual(sessions.wrapper_problems("probe", 101), [])

    def test_the_config_list_of_identities_migrates_an_old_launcher_too(self):
        self.rec("old", launcher="my-wrapper", user_set=["launcher"])
        rec = recipe.read("old")
        self.assertEqual((rec["identity"], rec.get("launcher")), ("my-wrapper", None))
        cli(cli_recipe.main, "set", "old", "launcher", "claude-go")
        cli(cli_recipe.main, "set", "old", "launcher", "my-wrapper")
        self.assertEqual((recipe.read("old")["launcher"], recipe.read("old")["identity"]), ("claude-go", "my-wrapper"))

    def test_reading_recipes_does_not_reread_the_config_every_time(self):
        self.rec("old", launcher="claude-go", user_set=["launcher"])
        recipe.read("old")
        with mock.patch.object(config, "load", wraps=config.load) as m:
            for _ in range(5):
                recipe.read("old")
        self.assertEqual(m.call_count, 0)
        self.config(dict(PREFIX, identities=["claude-go"]), user=True)  # a changed config file is seen at once
        self.assertEqual(recipe.read("old")["identity"], "claude-go")
