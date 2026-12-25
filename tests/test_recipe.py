"""restart spec — the return recipe of a named session (SessionStart hook, `aia recipe`, restart follows it)."""

import io
import json
import os
import shlex
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated, SID

from aia import cli_recipe, config, hooks, recipe
from test_restart import OLD, RestartWorld, run as restart_run

S = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50"}}'
D = "--dangerously-skip-permissions"


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_recipe.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Record(Isolated):
    def launched(self, argv, sid=SID):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"] + argv)
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.session_start({"session_id": sid, "cwd": self.project, "source": "startup"})

    def test_named_session_gets_a_recipe(self):
        mine = '{"permissions":{"allow":["Bash(ls)"]}}'
        # S carries a managed key but the plugin has no tiers for the session: it is the project's own value, so it is kept
        self.launched([D, "--agent", "harness", "-n", "harness", "--settings", S, "--settings", mine, "--resume", "old", "hi"])
        rec = recipe.read("harness")
        self.assertEqual({k: rec[k] for k in ("version", "name", "session_id", "cwd", "agent", "kind", "args")},
                         {"version": 1, "name": "harness", "session_id": SID, "cwd": self.project,
                          "agent": "harness", "kind": "interactive", "args": [D, "--settings", S, "--settings", mine]})
        self.assertEqual(rec["command"], "cd %s && claude %s --settings %s --settings %s --agent harness -n harness --resume %s"
                         % (shlex.quote(self.project), D, shlex.quote(S), shlex.quote(mine), SID))
        self.assertEqual(recipe.path("harness"), self.tmp + "/data/recipes/harness.json")

    def start_in(self, payload_cwd, proc_cwd, argv=("-n", "probe")):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"] + list(argv))
        if proc_cwd:
            os.symlink(proc_cwd, os.path.join(self.tmp, "proc", "900", "cwd"))
        with redirect_stdout(io.StringIO()):
            hooks.session_start({"session_id": SID, "cwd": payload_cwd, "source": "compact"})
        return recipe.read("probe")

    def test_cwd_is_the_process_launch_dir_not_the_bash_tools_dir(self):
        sub = os.path.join(self.project, "sub")
        os.makedirs(sub, exist_ok=True)
        self.assertEqual(self.start_in(sub, self.project)["cwd"], self.project)

    def test_unreadable_process_cwd_falls_back_to_the_payload(self):
        sub = os.path.join(self.project, "sub")
        os.makedirs(sub, exist_ok=True)
        self.assertEqual(self.start_in(sub, None)["cwd"], sub)

    def test_user_set_cwd_still_wins_over_the_process_cwd(self):
        self.start_in(self.project, self.project)
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere, exist_ok=True)
        self.assertEqual(cli("set", "probe", "cwd", elsewhere)[0], 0)
        os.unlink(os.path.join(self.tmp, "proc", "900", "cwd"))
        self.assertEqual(self.start_in(self.project, self.project)["cwd"], elsewhere)

    def test_name_from_the_transcript(self):
        self.named(SID, "workbench")
        self.launched([D])
        rec = recipe.read("workbench")
        self.assertEqual((rec["agent"], rec["args"], rec["session_id"]), (None, [D], SID))
        self.assertEqual(rec["command"], "cd %s && claude %s -n workbench --resume %s" % (shlex.quote(self.project), D, SID))

    def test_ephemeral_mark_comes_from_the_environment_and_stays(self):
        old = os.environ.get("AIA_EPHEMERAL")
        os.environ["AIA_EPHEMERAL"] = "1"
        try:
            self.launched(["-n", "worker-7"])
        finally:
            if old is None:
                os.environ.pop("AIA_EPHEMERAL", None)
            else:
                os.environ["AIA_EPHEMERAL"] = old
        self.assertTrue(recipe.read("worker-7").get("ephemeral"))
        self.launched(["-n", "worker-7"])                     # a later start of the same name keeps the mark
        self.assertTrue(recipe.read("worker-7").get("ephemeral"))
        self.launched(["-n", "plain-9"])
        self.assertNotIn("ephemeral", recipe.read("plain-9"))

    def test_settings_survive_record_and_refresh(self):
        self.launched(["-n", "probe"])
        recipe.set_settings("probe", {"window": 700000, "ping": {"pct": 60}})
        self.launched(["-n", "probe"])
        self.assertEqual(recipe.settings("probe"), {"window": 700000, "ping": {"pct": 60}})
        from aia import config as aia_config
        rec = recipe.read("probe")
        rec.pop("env_read", None)
        recipe._write(rec)
        self.assertTrue(recipe.refresh(aia_config.load(self.project), SID, force=True))
        self.assertEqual(recipe.settings("probe"), {"window": 700000, "ping": {"pct": 60}})

    def test_rename_keeps_the_settings(self):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"])  # transcript-named: no -n
        self.named(SID, "old-name")
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.session_start({"session_id": SID, "cwd": self.project, "source": "startup"})
        recipe.set_settings("old-name", {"window": 700000, "tiers": [10, 20, 30]})
        self.named(SID, "new-name")  # the transcript got a new title; the recipe is still under the old name
        with redirect_stdout(out):
            hooks.session_start({"session_id": SID, "cwd": self.project, "source": "startup"})
        self.assertIsNone(recipe.read("old-name"))
        self.assertEqual(recipe.settings("new-name"), {"window": 700000, "tiers": [10, 20, 30]})

    def test_claude_dir_is_observed_from_the_hooks_environment(self):
        prov = os.path.join(self.tmp, "providers", "go-b", "claude")
        os.environ["CLAUDE_CONFIG_DIR"] = prov
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR", None)
        self.launched(["-n", "probe"])
        self.assertEqual(recipe.read("probe")["claude_dir"], prov)

    def test_main_claude_dir_is_not_recorded(self):
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.expanduser("~/.claude")
        self.addCleanup(os.environ.pop, "CLAUDE_CONFIG_DIR", None)
        self.launched(["-n", "probe"])
        self.assertNotIn("claude_dir", recipe.read("probe"))

    def test_unnamed_and_print_sessions_get_none(self):
        self.launched([D])
        self.launched(["-p", "-n", "oneshot", "do x"])
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "data", "recipes")) and
                         os.listdir(os.path.join(self.tmp, "data", "recipes")))

    def test_next_start_refreshes_the_id(self):
        self.launched(["-n", "probe"])
        self.launched(["-n", "probe"], sid="22222222-0000-0000-0000-000000000000")
        self.assertEqual(recipe.read("probe")["session_id"], "22222222-0000-0000-0000-000000000000")

    def test_a_second_session_under_a_live_name_does_not_steal_the_recipe(self):
        self.launched(["-n", "probe"])
        self.load_world()
        self.world.setdefault("agents", []).append(
            {"id": SID[:8], "sessionId": SID, "name": "probe", "status": "idle", "pid": 900, "kind": "interactive"})
        self.save_world()
        # a different session id starts with the same name while the owner is live: the recipe stays the owner's
        self.launched(["-n", "probe"], sid="22222222-0000-0000-0000-000000000000")
        self.assertEqual(recipe.read("probe")["session_id"], SID)
        # once the owner is gone, the same name is refreshed as usual
        self.load_world()
        self.world["agents"] = []
        self.save_world()
        self.launched(["-n", "probe"], sid="22222222-0000-0000-0000-000000000000")
        self.assertEqual(recipe.read("probe")["session_id"], "22222222-0000-0000-0000-000000000000")

    def test_a_corrected_field_survives_the_hook(self):
        self.launched(["--agent", "a", "-n", "probe"])
        other = os.path.join(self.tmp, "elsewhere")
        os.makedirs(other)
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "probe")
        self.assertEqual(cli("set", "cwd", other)[0], 0)
        rc, _, err = cli("set", "agent", "-")
        self.assertEqual(rc, 0)
        self.assertIn("keeps the role", err)
        self.launched(["--agent", "a", "-n", "probe"])
        rec = recipe.read("probe")
        self.assertEqual((rec["cwd"], rec["agent"], sorted(rec["user_set"])), (other, None, ["agent", "cwd"]))
        self.assertTrue(rec["command"].startswith("cd %s && claude -n probe" % shlex.quote(other)), rec["command"])

    def test_the_args_are_shown_and_edited_by_the_cli_and_survive_the_hook(self):
        self.launched(["-n", "probe", "--add-dir", "/live"])
        rc, out, _ = cli("show", "probe")
        self.assertEqual(json.loads(out)["args"], ["--add-dir", "/live"])
        self.assertEqual(cli("set", "probe", "args", "--add-dir '/a b' --verbose")[0], 0)
        self.launched(["-n", "probe", "--add-dir", "/live"])
        rec = recipe.read("probe")
        self.assertEqual((rec["args"], "args" in rec["user_set"]), (["--add-dir", "/a b", "--verbose"], True))
        self.assertIn("--add-dir '/a b' --verbose", rec["command"])
        self.assertEqual(cli("set", "probe", "args", "-")[0], 0)
        self.assertEqual(recipe.read("probe")["args"], [])

    def test_an_unbalanced_quote_in_args_is_refused_with_a_message(self):
        self.launched(["-n", "probe", "--add-dir", "/live"])
        rc, _, err = cli("set", "probe", "args", "--x 'oops")
        self.assertEqual(rc, 1)
        self.assertIn("args", err)
        self.assertEqual(recipe.read("probe")["args"], ["--add-dir", "/live"])

    def test_show_warns_of_a_flag_that_was_not_recorded(self):
        self.launched(["-n", "probe", "--effort", "--verbose"])
        rc, out, err = cli("show", "probe")
        self.assertEqual((rc, json.loads(out)["args"], json.loads(out)["args_skipped"]), (0, ["--verbose"], ["--effort"]))
        self.assertIn("--effort was not recorded", err)

    def test_a_later_start_does_not_read_its_line_back_into_args(self):
        self.launched(["-n", "probe", "--add-dir", "/live"])
        self.launched(["-n", "probe", "--add-dir", "/live", "--settings", '{"permissions":{}}', "--verbose"])
        self.assertEqual(recipe.read("probe")["args"], ["--add-dir", "/live"])

    def test_set_refuses_a_missing_dir_and_unknown_field(self):
        self.launched(["-n", "probe"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "probe")
        self.assertEqual(cli("set", "cwd", os.path.join(self.tmp, "nope"))[0], 2)
        self.assertEqual(cli("set", "session_id", "x")[0], 2)

    def test_show_and_off(self):
        self.launched(["-n", "probe"])
        rc, out, _ = cli("show", "probe")
        self.assertEqual((rc, json.loads(out)["name"]), (0, "probe"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "probe")
        self.assertEqual(cli("off")[0], 0)
        self.assertEqual(cli("show", "probe")[0], 1)

    def test_bad_name_is_not_a_path(self):
        self.write(os.path.join(self.tmp, "data", "outside.json"), '{"name": "x"}')
        recipe.path("probe")  # the recipes dir exists
        self.assertIsNone(recipe.read("../outside"))

    def test_hook_never_fails(self):
        self.proc(os.getpid(), 900, ["python3"])
        self.proc(900, 1, ["/usr/bin/claude", "-n", "probe"])
        os.environ["AIA_DATA_DIR"] = "/proc/forbidden/dir"
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.session_start({"session_id": SID, "cwd": self.project})
        self.assertIn("No work home", out.getvalue())


class RestartFollowsTheRecipe(RestartWorld):
    def test_corrected_cwd_and_agent_are_used(self):
        other = os.path.join(self.tmp, "other dir")
        os.makedirs(other)
        rec = {"name": "probe", "session_id": "x", "cwd": other, "agent": "new-role", "kind": "interactive",
               "args": [], "user_set": ["cwd", "agent"]}
        recipe._write(rec)
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        back = self.lines()[-1]
        self.assertTrue(back.startswith("cd %s && claude " % shlex.quote(other)), back)
        self.assertIn("--agent new-role -n probe", back)
        self.assertNotIn("probe-role", back)

    def test_session_settings_are_applied_on_return(self):
        from aia import recipe
        recipe._write({"name": "probe", "session_id": "x", "cwd": self.tmp, "agent": "probe-role",
                       "kind": "interactive", "args": [], "user_set": []})
        recipe.set_settings("probe", {"window": 700000, "tiers": [10, 20, 30]})
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        back = self.lines()[-1]
        self.assertIn("10 20 30", back)
        self.assertIn("700000", back)

    def test_a_recorded_recipe_returns_what_ran(self):
        """The recipe the hook recorded from the live process is the declared state: a restart gives the same line."""
        recipe.record(config.load(), OLD, self.wd, 100, "interactive")
        rc, _, err = restart_run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.lines()[-1], self.expected_back())


if __name__ == "__main__":
    unittest.main()
