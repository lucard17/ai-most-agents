"""tab spec + the tab-opening part of the terminal spec. Oracle: agent-tab.test.sh."""

from __future__ import annotations

import io
import json
import os
import textwrap
import time
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import tab

SID_A = "aaaaaaaa-2222-3333-4444-555555555555"
SID_B = "bbbbbbbb-2222-3333-4444-555555555555"
SID_C = "cccccccc-2222-3333-4444-555555555555"

# claude: `agents --json` from the world; `--bg` records its cwd and (unless world["no_spawn"]) adds a live background
# row with the session name — a new id each time, like a real resumed background session.
FAKE_CLAUDE = textwrap.dedent('''\
    rows = world.setdefault("agents", [])
    if args[:2] == ["agents", "--json"]:
        print(json.dumps(rows)); sys.exit(0)
    if "--bg" in args:
        world.setdefault("bg_cwd", []).append(os.getcwd())
        if os.environ.get("AIA_HOME_PIN"):
            world.setdefault("bg_env", {})[args[args.index("-n") + 1]] = os.environ["AIA_HOME_PIN"]
        if world.get("bg_fail"):
            save(); print("boom", file=sys.stderr); sys.exit(1)
        if not world.get("no_spawn"):
            n = world.get("next_id", 0) + 1; world["next_id"] = n
            new = "%08x-0000-0000-0000-%012x" % (n, n)
            rows.append({"id": new[:8], "sessionId": new, "name": args[args.index("-n") + 1], "kind": "background",
                         "status": "busy", "pid": 4000 + n, "cwd": os.getcwd()})
        save(); sys.exit(0)
    sys.exit(0)
''')

# Prepended to the multiplexer fake: when a tab really opens and world["spawn_on_tab"], the launched session shows up
# in `claude agents --json` (as if the tab's command started it).
SPAWN_TMUX = textwrap.dedent('''\
    if "new-window" in args and world.get("spawn_on_tab"):
        world.setdefault("agents", []).append({"name": args[args.index("-n") + 1], "status": "idle", "pid": 777})
''')


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = tab.main(argv)
    return rc, out.getvalue(), err.getvalue()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.write(os.path.join(self.tmp, "fake_claude.py"), FAKE_CLAUDE)
        path = os.path.join(self.tmp, "fake_tmux.py")
        self.write(path, SPAWN_TMUX + self.read(path))
        # never pick up the real ~/.claude/agents
        self.config({"tab": {"agent_dirs": ["{project}/.claude/agents"]}, "terminal": {"adapter": "tmux"}})
        self.role("reviewer")
        self.role("ops")
        self.world = {"tmux": {"agents": {"panes": [], "windows": []}}}
        self.save_world()

    def role(self, name, front=""):
        self.write(os.path.join(self.project, ".claude", "agents", name + ".md"),
                   "---\nname: %s\n%s---\nYou review.\n" % (name, front))

    def session_file(self, wd, sid, title, age=0):
        d = tab.project_dir(wd)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, sid + ".jsonl")
        self.write(path, json.dumps({"type": "custom-title", "customTitle": title}) + "\n")
        t = time.time() - age
        os.utime(path, (t, t))

    def agents(self, rows):
        self.load_world()
        self.world["agents"] = rows
        self.save_world()

    def tj(self, sess="agents"):
        return self.load_world()["tmux"].get(sess, {})

    def tmux_command(self, sess, name):
        t = self.load_world()["tmux"][sess]
        return t["commands"][t["windows"].index(name)]

    def tab_command(self, name, sess="agents"):
        """The shell line a tab (window) was opened with."""
        return self.tmux_command(sess, name)[2]

    def new_tab_calls(self):
        return [c for c in self.calls("tmux") if "new-window" in c]


class Open(Base):
    def test_home_flag_passes_the_pin_env_and_creates_the_dir(self):
        d = os.path.join(self.tmp, "homes", "reviewer")
        rc, out, err = run(["open", "reviewer", "--no-verify", "--home", d])
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.isdir(d))
        self.assertIn("AIA_HOME_PIN=%s claude" % d, self.tab_command("reviewer"))
        self.assertIn("--home " + d, out)

    def test_home_flag_refuses_an_uncreatable_dir_without_a_tab(self):
        blocker = os.path.join(self.tmp, "file")
        self.write(blocker, "x")
        rc, _, err = run(["open", "reviewer", "--no-verify", "--home", os.path.join(blocker, "sub")])
        self.assertEqual(rc, 2)
        self.assertIn("--home", err)
        self.assertEqual(self.new_tab_calls(), [])

    def test_ephemeral_flag_exports_the_marker_and_a_recipe_mark_keeps_it(self):
        rc, _, err = run(["open", "reviewer", "--no-verify", "--ephemeral"])
        self.assertEqual(rc, 0, err)
        self.assertIn("AIA_EPHEMERAL=1 claude", self.tab_command("reviewer"))
        from aia import recipe
        recipe._write({"name": "ops", "session_id": SID_A, "cwd": self.project, "agent": "ops",
                       "kind": "interactive", "args": [], "ephemeral": True})
        rc, _, err = run(["open", "ops", "--no-verify"])      # a recipe marked ephemeral keeps the flag without the option
        self.assertEqual(rc, 0, err)
        self.assertIn("AIA_EPHEMERAL=1 claude", self.tab_command("ops"))
        self.assertEqual(self.tab_command("reviewer").count("AIA_EPHEMERAL=1"), 1)

    def test_interactive_tab_blocks_background_by_environment_and_the_config_can_turn_it_off(self):
        self.config({"tab": {"block_bg": True}}, user=True)   # the helper turns it off for the exact-line tests
        rc, _, err = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn("CLAUDE_CODE_DISABLE_AGENT_VIEW=1 claude", self.tab_command("reviewer"))
        self.config({"tab": {"bg_allowed": ["ops*"]}}, user=True)
        rc, _, err = run(["open", "ops", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertNotIn("CLAUDE_CODE_DISABLE_AGENT_VIEW", self.tab_command("ops"))
        self.config({"tab": {"block_bg": False}}, user=True)
        rc, _, err = run(["open", "reviewer", "--name", "reviewer-2", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertNotIn("CLAUDE_CODE_DISABLE_AGENT_VIEW", self.tab_command("reviewer-2"))

    def test_resumes_last_session_of_the_name_from_role_dir_with_bars(self):  # oracle 1, 2
        self.session_file(self.project, SID_A, "reviewer", age=100)
        self.session_file(self.project, SID_B, "reviewer", age=50)   # most recent of this name
        self.session_file(self.project, SID_C, "other", age=0)       # newer, other name
        rc, out, err = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn("--resume " + SID_B, out)
        self.assertEqual(self.tj()["windows"], ["reviewer"])
        self.assertEqual(self.tab_command("reviewer"),
                         "cd %s && claude --agent reviewer -n reviewer --resume %s; exec bash" % (self.project, SID_B))
        call = self.new_tab_calls()[0]
        self.assertEqual(call[call.index("-c") + 1], self.project)

    def test_resume_title_is_the_last_custom_title(self):
        d = tab.project_dir(self.project)
        os.makedirs(d, exist_ok=True)
        self.write(os.path.join(d, SID_A + ".jsonl"),
                   json.dumps({"type": "custom-title", "customTitle": "reviewer"}) + "\n" +
                   json.dumps({"type": "custom-title", "customTitle": "renamed"}) + "\n")
        rc, out, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertIn("--new", out)

    def test_longer_neighbour_name_is_not_resumed(self):
        self.session_file(self.project, SID_A, "reviewer", age=100)
        self.session_file(self.project, SID_B, "reviewer-x", age=0)
        rc, _, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertIn("--resume " + SID_A, self.tab_command("reviewer"))

    def test_transcript_of_another_project_is_not_resumed(self):
        self.session_file(os.path.join(self.tmp, "elsewhere"), SID_A, "reviewer")
        rc, out, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertNotIn("--resume", self.tab_command("reviewer"))

    def test_role_with_a_recipe_resumes_its_conversation_from_another_directory(self):
        """Live 2026-12-17: `aia tab open 10x-docs --provider go` started a NEW conversation — the role has no
        `workdir:`, so the search was in this checkout. The recipe names the conversation and its directory."""
        from aia import recipe
        other = os.path.join(self.tmp, "workspace")
        os.makedirs(other)
        d = tab.project_dir(other)
        os.makedirs(d)
        self.write(os.path.join(d, SID_A + ".jsonl"),
                   json.dumps({"type": "user", "cwd": other}) + "\n" +
                   json.dumps({"type": "custom-title", "customTitle": "reviewer"}) + "\n")
        recipe._write({"name": "reviewer", "session_id": SID_A, "cwd": other, "args": []})
        rc, out, err = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && " % other), self.tab_command("reviewer"))
        self.assertIn("--resume " + SID_A, self.tab_command("reviewer"))
        self.assertIn(other, err)

    def test_role_recipe_is_ignored_with_new(self):
        from aia import recipe
        recipe._write({"name": "reviewer", "session_id": SID_A, "cwd": self.project, "args": []})
        rc, out, _ = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertNotIn("--resume", self.tab_command("reviewer"))

    def test_role_recipe_with_a_missing_transcript_is_not_resumed(self):
        from aia import recipe
        recipe._write({"name": "reviewer", "session_id": SID_A, "cwd": self.project, "args": []})
        rc, out, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertNotIn("--resume", self.tab_command("reviewer"))

    def test_resume_opens_in_the_directory_of_the_transcript(self):
        # live 2026-11-28: called from another repo, the tab opened there and --resume did not find the session
        other = os.path.join(self.tmp, "workspace")
        os.makedirs(other)
        d = tab.project_dir(other)
        os.makedirs(d)
        self.write(os.path.join(d, SID_A + ".jsonl"), json.dumps({"type": "user", "cwd": other}) + "\n")
        rc, out, err = run(["open", "reviewer", "--resume", SID_A, "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.tab_command("reviewer").startswith("cd %s && " % other), self.tab_command("reviewer"))
        self.assertIn(other, err)

    def test_role_launch_line_gives_the_roles_flags_after_the_recipes_launcher(self):
        from aia import recipe
        self.config({"providers": {"loc": "claude-local"}})
        self.role("local", "launch: --wait --agent {role} -n {name}\n")
        recipe._write({"name": "local-2", "cwd": self.project, "provider": "loc", "launcher": "claude-local", "args": []})
        rc, _, err = run(["open", "local", "--name", "local-2", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn("&& claude-local --wait --agent local -n local-2; exec bash", self.tab_command("local-2"))

    def test_role_launch_line_without_a_recipe_runs_plain_claude_with_the_roles_flags(self):
        self.role("local", "launch: claude-local --wait --agent {role} -n {name}\n")
        rc, _, err = run(["open", "local", "--name", "local-2", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn("&& claude --wait --agent local -n local-2; exec bash", self.tab_command("local-2"))

    def test_a_provider_of_the_call_starts_a_role_without_a_recipe(self):
        self.config({"providers": {"pa": "claude-pa"}})
        self.role("local")
        rc, _, err = run(["open", "local", "--provider", "pa", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn("&& claude-pa --agent local -n local; exec bash", self.tab_command("local"))

    def test_no_previous_session_is_new(self):
        rc, out, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertIn("--new", out)
        self.assertNotIn("--resume", self.tab_command("reviewer"))

    def test_new_ignores_previous_session(self):
        self.session_file(self.project, SID_A, "reviewer")
        rc, _, _ = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertNotIn("--resume", self.tab_command("reviewer"))

    def test_live_role_is_refused_and_no_tab(self):  # oracle 3
        self.agents([{"name": "reviewer", "status": "idle", "pid": 42}])
        rc, _, err = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 1)
        self.assertIn("reviewer is already live (pid 42)", err)
        self.assertEqual(self.new_tab_calls(), [])

    def test_stopped_background_without_status_does_not_block(self):
        self.agents([{"name": "reviewer", "state": "blocked"}])
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)

    def test_short_id_refused(self):  # oracle 4
        rc, _, err = run(["open", "reviewer", "--resume", "3fa9c1", "--no-verify"])
        self.assertEqual(rc, 2)
        self.assertIn("full", err)
        self.assertEqual(self.new_tab_calls(), [])
        rc, _, _ = run(["open", "reviewer", "--resume", SID_A + "0", "--no-verify"])
        self.assertEqual(rc, 2)

    def test_full_id_is_used(self):
        self.session_file(self.project, SID_B, "reviewer")
        rc, _, _ = run(["open", "reviewer", "--resume", SID_A, "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertIn("--resume " + SID_A, self.tab_command("reviewer"))

    def test_project_launcher(self):
        self.config({"tab": {"launch": ["my-agent", "{role}"]}})
        rc, _, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.tab_command("reviewer"), "cd %s && my-agent reviewer; exec bash" % self.project)

    def test_provider_alias_swaps_the_program_of_a_new_session(self):
        self.config({"providers": {"go": "claude-go"}}, user=True)
        self.provider("go")
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify", "--provider", "go"])
        self.assertEqual(rc, 0, err)
        self.assertIn("&& claude-go --agent reviewer -n reviewer", self.tab_command("reviewer"))

    def test_unknown_provider_alias_is_refused_and_no_tab(self):
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify", "--provider", "nope"])
        self.assertEqual(rc, 2)
        self.assertIn("unknown", err)

    def test_open_reconciles_the_files_with_the_desired_provider(self):
        from unittest import mock
        from aia import recipe, session_move
        recipe._write({"name": "reviewer", "session_id": SID_A, "cwd": self.project, "args": []})
        self.session_file(self.project, SID_A, "reviewer")
        seen = []
        real = session_move.reconcile

        def spy(cfg, name, launcher, dry, say, **kw):
            seen.append((name, launcher, kw.get("sid"), kw.get("files", True)))
            return real(cfg, name, launcher, dry, say, **kw)

        with mock.patch.object(session_move, "reconcile", side_effect=spy):
            rc, out, err = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(seen, [("reviewer", "claude", SID_A, True)])

    def test_open_refuses_when_the_files_cannot_be_reconciled(self):
        from unittest import mock
        from aia import session_move
        with mock.patch.object(session_move, "reconcile",
                               side_effect=session_move.MoveError("target already has /x/old.jsonl (newer)")):
            rc, out, err = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 1)
        self.assertIn("target already has", err)
        self.assertEqual(self.new_tab_calls(), [])

    def test_extra_args_after_dashes(self):
        rc, _, _ = run(["open", "reviewer", "--new", "--no-verify", "--", "--model", "opus", "a b"])
        self.assertEqual(rc, 0)
        self.assertTrue(self.tab_command("reviewer").endswith("-n reviewer --model opus 'a b'; exec bash"))

    def test_the_session_model_is_added_and_beats_the_roles_launch_line(self):
        from aia import recipe
        recipe._write({"name": "reviewer", "session_id": SID_A, "cwd": self.project, "args": [], "user_set": [],
                       "settings": {"model": "m-sess"}})
        self.config({"tab": {"launch": ["claude", "--agent", "{role}", "-n", "{name}", "--model", "m-role"]}})
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        cmd = self.tab_command("reviewer")
        self.assertEqual(cmd.count("--model"), 1, cmd)
        self.assertIn("--model m-sess", cmd)

    def test_the_calls_model_replaces_the_roles_launch_lines_model_without_a_session_model(self):
        self.config({"tab": {"launch": ["claude", "--agent", "{role}", "-n", "{name}", "--model", "m-role"]}})
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify", "--", "--model", "m-call"])
        self.assertEqual(rc, 0, err)
        cmd = self.tab_command("reviewer")
        self.assertEqual(cmd.count("--model"), 1, cmd)
        self.assertIn("--model m-call", cmd)

    def test_up_with_a_model_replaces_the_roles_launch_lines_model(self):
        from unittest import mock
        from aia import sessions
        self.config({"tab": {"launch": ["claude", "--agent", "{role}", "-n", "{name}", "--model", "m-role"]}})
        with mock.patch.object(sessions, "check_wrapper", return_value=0):
            sessions.up(["reviewer", "--model", "m-call"])
        cmd = self.tab_command("reviewer")
        self.assertEqual(cmd.count("--model"), 1, cmd)
        self.assertIn("--model m-call", cmd)

    def test_an_explicit_model_of_the_call_beats_the_session_one(self):
        from aia import recipe
        recipe._write({"name": "ops", "session_id": SID_A, "cwd": self.project, "args": [], "user_set": [],
                       "settings": {"model": "m-sess"}})
        rc, _, err = run(["open", "ops", "--new", "--no-verify", "--", "--model", "m-call"])
        self.assertEqual(rc, 0, err)
        cmd = self.tab_command("ops")
        self.assertEqual(cmd.count("--model"), 1, cmd)
        self.assertIn("--model m-call", cmd)

    def test_copy_by_name_with_tiers_and_its_own_last_session(self):  # oracle 4b
        self.config({"context": {"tiers": [["reviewer-*", 20, 35, 50]]}})
        self.session_file(self.project, SID_A, "reviewer", age=0)
        self.session_file(self.project, SID_B, "reviewer-x", age=10)
        rc, _, err = run(["open", "reviewer", "--name", "reviewer-x", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.tj()["windows"], ["reviewer-x"])
        settings = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50","AIA_CONTEXT_TIERS":"20 35 50"}}'
        self.assertEqual(self.tab_command("reviewer-x"),
                         "cd %s && claude --agent reviewer -n reviewer-x --settings '%s' --resume %s; exec bash"
                         % (self.project, settings, SID_B))

    def test_live_copy_refused(self):
        self.agents([{"name": "reviewer-x", "status": "idle", "pid": 1}])
        rc, _, _ = run(["open", "reviewer", "--name", "reviewer-x", "--no-verify"])
        self.assertEqual(rc, 1)

    def test_bad_names_refused(self):
        for bad in ("Bad", "a b", "-x", "x_y", "x.y"):
            rc, _, _ = run(["open", "reviewer", "--name", bad, "--no-verify"])
            self.assertEqual(rc, 2, bad)
        self.assertEqual(self.new_tab_calls(), [])

    def test_workdir_from_frontmatter(self):
        os.makedirs(os.path.join(self.project, "sub"))
        self.role("deep", "workdir: sub\n")
        self.session_file(os.path.join(self.project, "sub"), SID_A, "deep")
        self.session_file(self.project, SID_B, "deep")
        rc, _, _ = run(["open", "deep", "--no-verify"])
        self.assertEqual(rc, 0)
        sub = os.path.join(self.project, "sub")
        self.assertEqual(self.tab_command("deep"),
                         "cd %s && claude --agent deep -n deep --resume %s; exec bash" % (sub, SID_A))

    def test_workdir_outside_frontmatter_ignored(self):
        self.write(os.path.join(self.project, ".claude", "agents", "loose.md"), "---\nname: loose\n---\nworkdir: /nope\n")
        rc, _, _ = run(["open", "loose", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertTrue(self.tab_command("loose").startswith("cd %s && " % self.project))

    def test_without_role_in_a_directory(self):  # oracle 5b
        side = os.path.join(self.tmp, "side")
        os.makedirs(side)
        self.session_file(side, SID_C, "side")
        rc, _, err = run(["open", "side", "--cwd", side, "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.tab_command("side"), "cd %s && claude -n side --resume %s; exec bash" % (side, SID_C))

    def test_open_of_a_session_without_a_role_keeps_the_recipes_launcher(self):
        from aia import recipe
        self.config({"providers": {"tesla": "claude-tesla"}}, user=True)
        self.launcher("claude-tesla")
        self.provider("tesla")
        recipe._write({"name": "dt-1", "session_id": SID_A, "cwd": self.project, "kind": "interactive",
                       "args": [], "launcher": "claude-tesla", "provider": "tesla", "env_read": True})
        rc, _, err = run(["open", "dt-1", "--cwd", self.project, "--resume", SID_A, "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn("claude-tesla", self.tab_command("dt-1"))

    def test_usage_errors(self):
        self.assertEqual(run(["open", "nosuchrole", "--no-verify"])[0], 2)
        self.assertEqual(run(["open", "side", "--cwd", os.path.join(self.tmp, "nodir"), "--no-verify"])[0], 2)
        self.assertEqual(run(["open", "side", "--cwd", self.tmp, "--name", "x", "--no-verify"])[0], 2)
        self.assertEqual(run(["open", "reviewer", "--bogus"])[0], 2)
        self.assertEqual(run(["open"])[0], 2)
        self.assertEqual(run([])[0], 2)
        self.assertEqual(self.new_tab_calls(), [])


class Sessions(Base):
    def setUp(self):
        super().setUp()
        self.config({"terminal": {"adapter": "tmux"}})

    def windows(self, sess):
        return self.load_world().get("tmux", {}).get(sess, {}).get("windows", [])

    def test_tmux_window_with_the_launch(self):  # oracle 5
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.windows("agents"), ["reviewer"])
        self.assertEqual(self.tmux_command("agents", "reviewer"),
                         ["bash", "-ic", "cd %s && claude --agent reviewer -n reviewer; exec bash" % self.project])

    def test_table_glob(self):
        self.config({"tab": {"sessions": [["ops-*", "infra"]]}})
        self.role("ops-db")
        rc, _, _ = run(["open", "ops-db", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.windows("infra"), ["ops-db"])
        self.assertEqual(self.windows("agents"), [])

    def test_name_before_role(self):
        self.config({"tab": {"sessions": [["ops", "by-role"], ["helper-*", "by-name"]]}})
        rc, _, _ = run(["open", "ops", "--name", "helper-1", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.windows("by-name"), ["helper-1"])

    def test_role_when_name_not_listed(self):
        self.config({"tab": {"sessions": [["ops", "infra"]]}})
        rc, _, _ = run(["open", "ops", "--name", "ops-2", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertEqual(self.windows("infra"), ["ops-2"])

    def test_explicit_session_wins_and_default(self):
        self.config({"tab": {"sessions": [["ops*", "infra"]], "default_session": "main"}})
        run(["open", "ops", "--session", "mine", "--no-verify"])
        run(["open", "reviewer", "--no-verify"])
        self.assertEqual(self.windows("mine"), ["ops"])
        self.assertEqual(self.windows("main"), ["reviewer"])
        self.assertEqual(self.windows("infra"), [])

    def test_attach_by_table(self):
        self.config({"tab": {"sessions": [["worker-*", "infra"]]}})
        self.agents([{"name": "worker-2", "kind": "background", "status": "idle", "cwd": self.tmp}])
        rc, _, err = run(["attach", "worker-2"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.windows("infra"), ["worker-2"])


class Verify(Base):
    def test_missing_session_is_created(self):
        self.world["tmux"] = {}
        self.save_world()
        rc, _, err = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0, err)
        self.assertIn(["tmux", "new-session", "-d", "-s", "agents"], self.calls("tmux"))

    def test_multiplexer_and_bg_never_get_the_session_markers(self):
        # live 2026-11-28: a multiplexer session created from inside Claude kept CLAUDE_CODE_CHILD_SESSION for all its tabs
        os.environ.update({"CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDE_CODE_SESSION_ID": SID_A, "CLAUDECODE": "1",
                           "CLAUDE_CODE_MESSAGING_TOKEN": "t", "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",
                           "PLAN_DB": "/stale"})
        self.config({"tab": {"agent_dirs": ["{project}/.claude/agents"]}, "terminal": {"adapter": "tmux"},
                     "restart": {"env_drop": ["PLAN_*"]}})
        self.world["tmux"] = {}
        self.save_world()
        run(["open", "reviewer", "--no-verify"])
        run(["bg", "ops"])
        self.assertIn(["tmux", "new-session", "-d", "-s", "agents"], self.calls("tmux"))
        got = self.envs("tmux") + self.envs("claude")
        self.assertTrue(got, got)
        leaked = sorted({k for e in got for k in e if "_DISABLE_" not in k})
        self.assertEqual(leaked, [])
        self.assertTrue(all("CLAUDE_CODE_DISABLE_TERMINAL_TITLE" in e for e in got), got)  # settings stay

    def test_did_not_appear(self):
        rc, out, err = run(["open", "reviewer"])
        self.assertEqual(rc, 1)
        self.assertIn("did not appear", err)
        self.assertIn("look at the tab", err)

    def test_appears_with_pid(self):
        self.world["spawn_on_tab"] = True
        self.save_world()
        rc, out, err = run(["open", "reviewer"])
        self.assertEqual(rc, 0, err)
        self.assertIn("ok: reviewer — pid 777", out)

    def test_no_verify_does_not_wait(self):
        rc, _, _ = run(["open", "reviewer", "--no-verify"])
        self.assertEqual(rc, 0)
        self.assertEqual(len([c for c in self.calls("claude") if c[1:3] == ["agents", "--json"]]), 1)


class Attach(Base):
    def setUp(self):
        super().setUp()
        self.agents([{"name": "worker-1", "kind": "background", "status": "idle", "cwd": self.tmp}])

    def test_new_named_tab_runs_claude_attach(self):
        rc, _, err = run(["attach", "worker-1"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.tj()["windows"], ["worker-1"])
        self.assertEqual(self.tab_command("worker-1"), "claude attach worker-1; exec bash")
        call = self.new_tab_calls()[0]
        self.assertEqual(call[call.index("-c") + 1], self.tmp)

    def test_attach_twice(self):
        run(["attach", "worker-1"])
        rc, _, err = run(["attach", "worker-1"])
        self.assertEqual(rc, 1)
        self.assertIn("already exists", err)
        self.assertIn("switch to it", err)
        self.assertEqual(self.tj()["windows"], ["worker-1"])

    def test_tab_with_attention_mark_counts(self):
        self.load_world()
        self.world["tmux"]["agents"]["windows"] = ["✋ worker-1"]
        self.save_world()
        self.assertEqual(run(["attach", "worker-1"])[0], 1)

    def test_not_live(self):
        rc, _, err = run(["attach", "nosuch"])
        self.assertEqual(rc, 1)
        self.assertIn("no live session", err)
        self.agents([{"name": "worker-1", "kind": "background", "state": "done"}])
        self.assertEqual(run(["attach", "worker-1"])[0], 1)
        self.assertEqual(self.new_tab_calls(), [])

    def test_not_background(self):
        self.agents([{"name": "worker-1", "kind": "interactive", "status": "idle"}])
        rc, _, err = run(["attach", "worker-1"])
        self.assertEqual(rc, 1)
        self.assertIn("not a background", err)
        self.assertEqual(self.new_tab_calls(), [])

    def test_missing_cwd_falls_back_to_project(self):
        self.agents([{"name": "worker-1", "kind": "background", "status": "idle", "cwd": "/no/such/dir"}])
        self.assertEqual(run(["attach", "worker-1"])[0], 0)
        call = self.new_tab_calls()[0]
        self.assertEqual(call[call.index("-c") + 1], self.project)


class Background(Base):
    def bg_calls(self):
        return [c[1:] for c in self.calls("claude") if "--bg" in c]

    def test_bg_ephemeral_flag_sets_the_marker_in_the_session_environment(self):
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-e", "--ephemeral", "/inbox"])
        self.assertEqual(rc, 0, err)
        calls = self.calls("claude")
        vals = self.env_values("claude")
        idx = next(i for i, c in enumerate(calls) if "--bg" in c)
        self.assertEqual(vals[idx].get("AIA_EPHEMERAL"), "1")

    def test_bg_reconciles_the_files_before_the_launch(self):
        from unittest import mock
        from aia import recipe, session_move
        recipe._write({"name": "reviewer-7", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": []})
        seen = []
        real = session_move.reconcile

        def spy(cfg, name, launcher, dry, say, **kw):
            seen.append((name, launcher, kw.get("sid")))
            return real(cfg, name, launcher, dry, say, **kw)

        with mock.patch.object(session_move, "reconcile", side_effect=spy):
            rc, _, err = run(["bg", "reviewer", "--name", "reviewer-7", "--resume", SID_A, "/inbox"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(seen, [("reviewer-7", "claude", SID_A)])

    def test_bg_never_carries_the_agent_view_block(self):
        """The block is for the interactive tab only: `claude --bg` and its relaunch must work."""
        os.environ["CLAUDE_CODE_DISABLE_AGENT_VIEW"] = "1"   # a session that has it starts `aia tab bg`
        try:
            rc, _, err = run(["bg", "reviewer", "--name", "reviewer-nb", "/inbox"])
        finally:
            os.environ.pop("CLAUDE_CODE_DISABLE_AGENT_VIEW", None)
        self.assertEqual(rc, 0, err)
        calls = self.calls("claude")
        idx = next(i for i, c in enumerate(calls) if "--bg" in c)
        self.assertIsNone(self.env_values("claude")[idx]["CLAUDE_CODE_DISABLE_AGENT_VIEW"])
        self.assertNotIn("CLAUDE_CODE_DISABLE_AGENT_VIEW", " ".join(calls[idx]))

    def test_bg_of_a_provider_session_carries_the_provider(self):
        """tab.py bg used to call the tiers without the program: the provider's address and model were dropped."""
        from aia import recipe
        self.provider("go")
        launcher = self.launcher("claude-go")
        recipe._write({"name": "reviewer-6", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": [], "launcher": launcher, "user_set": ["launcher"]})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-6", "/inbox"])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        self.assertEqual(args.count("--settings"), 1)
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertEqual((settings["apiKeyHelper"], settings["model"]), ("helper go", "m-flash"))
        self.assertEqual(settings["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertEqual(args.count("--dangerously-skip-permissions"), 1)

    def test_bg_of_a_provider_with_own_claude_dir_passes_it(self):
        from aia import recipe
        cdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "go-b", "claude")
        os.makedirs(cdir)
        self.provider("go-b")
        recipe._write({"name": "reviewer-14", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": [], "launcher": self.launcher("claude-go-b"), "user_set": ["launcher"]})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-14", "/inbox"])
        self.assertEqual(rc, 0, err)
        calls = self.calls("claude")
        vals = self.env_values("claude")
        idx = next(i for i, c in enumerate(calls) if "--bg" in c)
        self.assertEqual(vals[idx]["CLAUDE_CONFIG_DIR"], cdir)

    def test_bg_applies_the_session_settings_of_the_recipe(self):
        from aia import recipe
        self.provider("go", aia={"max_context": {"m-flash": 1000000}})
        recipe._write({"name": "reviewer-10", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": [], "launcher": self.launcher("claude-go"), "user_set": ["launcher"],
                       "settings": {"window": 700000, "tiers": [10, 20, 30]}})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-10", "--resume", SID_A])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        env = json.loads(args[args.index("--settings") + 1])["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "700000")
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "10 20 30")

    def test_bg_and_open_keep_the_bypass_when_the_shell_wrapper_would_add_it(self):
        """bg starts the binary itself, not through the shell's `claude` wrapper: the flag must stay (blind review)."""
        self.config({"restart": {"wrapper_adds": ["--dangerously-skip-permissions"]}})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-8", "/inbox"])
        self.assertEqual(rc, 0, err)
        self.assertIn("--dangerously-skip-permissions", self.bg_calls()[0])

    def test_bg_carries_the_persons_extras_of_the_recipe(self):
        """A background resume must keep the recipe's own `args` (--add-dir, --mcp-config, a hand-written --settings)."""
        from aia import recipe
        recipe._write({"name": "reviewer-11", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": ["--add-dir", "/x", "--mcp-config", "/m.json"],
                       "args_observed": True, "user_set": ["args"]})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-11", "/inbox"])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        i = args.index("--add-dir")
        self.assertEqual(args[i:i + 4], ["--add-dir", "/x", "--mcp-config", "/m.json"])

    def test_bg_model_flag_replaces_the_recipes_model(self):
        from aia import recipe
        recipe._write({"name": "reviewer-12", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": ["--add-dir", "/x", "--model", "m-old"],
                       "args_observed": True, "user_set": ["args"]})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-12", "--model", "m-new", "/inbox"])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        self.assertEqual([a for a in args if a.startswith("m-")], ["m-new"])
        self.assertEqual(args.count("--model"), 1)
        self.assertIn("--add-dir", args)

    def test_bg_merges_a_hand_written_settings_of_the_recipe(self):
        from aia import recipe
        recipe._write({"name": "reviewer-13", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": ["--settings", '{"env":{"MINE":"1"}}'],
                       "args_observed": True, "user_set": ["args"]})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-13", "/inbox"])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        self.assertEqual(args.count("--settings"), 1, args)
        self.assertEqual(json.loads(args[args.index("--settings") + 1])["env"]["MINE"], "1")

    def test_bg_applies_the_window_of_session_config(self):
        from aia import claude
        self.provider("go", aia={"max_context": {"m-flash": 400000}})
        from aia import recipe
        recipe._write({"name": "reviewer-9", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": [], "launcher": self.launcher("claude-go"), "user_set": ["launcher"],
                       "settings": {"window": 900000}})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-9", "--resume", SID_A])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        env = json.loads(args[args.index("--settings") + 1])["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "400000")   # requested 900000, cut by the ceiling
        self.assertIn("ceiling", err)

    def test_open_merges_a_settings_of_the_roles_launch_line(self):
        self.config({"tab": {"launch": ["claude", "--agent", "{role}", "--settings", '{"env":{"MINE":"1"}}', "-n", "{name}"]}})
        self.config({"context": {"tiers": [["reviewer", 20, 35, 50]]}})
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        cmd = self.tab_command("reviewer")
        self.assertEqual(cmd.count("--settings"), 1, cmd)
        self.assertIn("MINE", cmd)
        self.assertIn("AIA_CONTEXT_TIERS", cmd)

    def test_open_of_a_provider_session_carries_the_provider(self):
        from aia import recipe
        self.provider("go")
        recipe._write({"name": "reviewer", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "interactive", "args": [], "launcher": "claude-go", "user_set": ["launcher"]})
        rc, _, err = run(["open", "reviewer", "--new", "--no-verify"])
        self.assertEqual(rc, 0, err)
        cmd = self.tab_command("reviewer")
        self.assertIn("claude-go", cmd)
        self.assertIn("helper go", cmd)
        self.assertEqual(cmd.count("--settings"), 1)

    def test_a_known_provider_without_a_profile_refuses_to_start(self):
        self.config({"providers": {"go": "claude-go"}})
        from aia import recipe
        recipe._write({"name": "reviewer-7", "session_id": SID_A, "cwd": self.project, "agent": "reviewer",
                       "kind": "background", "args": [], "launcher": "claude-go", "user_set": ["launcher"]})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-7", "/inbox"])
        self.assertEqual(rc, 1)
        self.assertIn("claude-go", err)
        self.assertEqual(self.bg_calls(), [])

    def test_copy_by_name_while_role_is_live(self):  # oracle 7
        self.agents([{"name": "reviewer", "status": "idle", "pid": 1}])
        rc, out, err = run(["bg", "reviewer", "--name", "reviewer-2", "/inbox"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.bg_calls(), [["--bg", "--agent", "reviewer", "-n",
                                            "reviewer-2", "--dangerously-skip-permissions", "/inbox"]])
        self.assertEqual(self.load_world()["bg_cwd"], [self.project])
        self.assertIn("ok: reviewer-2 — pid", out)

    def test_home_flag_goes_to_the_child_env(self):
        d = os.path.join(self.tmp, "bg-home")
        rc, out, err = run(["bg", "reviewer", "--name", "reviewer-9", "--home", d, "/inbox"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.isdir(d))
        self.assertEqual(self.load_world().get("bg_env"), {"reviewer-9": d})
        self.assertIn("--home " + d, out)

    def test_home_flag_refuses_an_uncreatable_dir(self):
        blocker = os.path.join(self.tmp, "file")
        self.write(blocker, "x")
        rc, _, err = run(["bg", "reviewer", "--home", os.path.join(blocker, "sub"), "/inbox"])
        self.assertEqual(rc, 2)
        self.assertEqual(self.bg_calls(), [])

    def test_live_copy_refused(self):
        self.agents([{"name": "reviewer-2", "status": "idle", "pid": 1}])
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-2", "/inbox"])
        self.assertEqual(rc, 1)
        self.assertIn("already live", err)
        self.assertEqual(self.bg_calls(), [])

    def test_usage_refusals(self):
        self.assertEqual(run(["bg", "reviewer", "--name", "Bad Name", "/inbox"])[0], 2)
        self.assertEqual(run(["bg", "reviewer", "--name", "r-3", "--resume", "1111"])[0], 2)
        self.assertEqual(run(["bg", "reviewer", "--model", "son net", "/inbox"])[0], 2)
        self.assertEqual(run(["bg", "nosuch", "/inbox"])[0], 2)
        self.assertEqual(run(["bg", "reviewer"])[0], 2)   # no prompt, no --resume
        self.assertEqual(self.bg_calls(), [])

    def test_model_and_tiers(self):
        self.config({"context": {"tiers": [["reviewer-*", 20, 35, 50]]}})
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-4", "--model", "sonnet", "/inbox"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.bg_calls()[0], ["--bg", "--agent", "reviewer", "-n",
                                              "reviewer-4", "--settings",
                                              '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50",'
                                              '"AIA_CONTEXT_TIERS":"20 35 50"}}', "--dangerously-skip-permissions", "--model", "sonnet", "/inbox"])

    def test_model_name_with_profile_characters_is_accepted(self):
        M = "Qwen3/Flash-32B:@+[1m]"
        rc, _, err = run(["bg", "reviewer", "--name", "reviewer-5", "--model", M, "/inbox"])
        self.assertEqual(rc, 0, err)
        args = self.bg_calls()[0]
        self.assertEqual(args[args.index("--model") + 1], M)
        self.assertEqual(run(["bg", "reviewer", "--name", "reviewer-6", "--model", "-x", "/inbox"])[0], 2)

    def test_resume_defaults_to_wake_up_and_moves_pin(self):  # oracle 8
        pins = self.pins()
        self.write(os.path.join(pins, SID_A), "work/review\n")
        rc, out, err = run(["bg", "reviewer", "--name", "reviewer-3", "--resume", SID_A])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.bg_calls()[0], ["--bg", "--agent", "reviewer", "-n",
                                              "reviewer-3", "--dangerously-skip-permissions", "--resume", SID_A, "/wake-up"])
        new = "00000001-0000-0000-0000-000000000001"
        self.assertFalse(os.path.exists(os.path.join(pins, SID_A)))
        self.assertEqual(self.read(os.path.join(pins, new)), "work/review\n")
        self.assertIn("id %s → %s" % (SID_A, new), out)
        self.assertIn("id %s → %s, pin: %s" % (SID_A, new, os.path.join(self.project, "work/review")), self.log("tab"))

    def test_resume_without_role_derives_it_from_the_name(self):
        rc, _, err = run(["bg", "--name", "reviewer-4", "--resume", SID_A])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.bg_calls()[0][1:5], ["--agent", "reviewer", "-n", "reviewer-4"])
        rc, _, err = run(["bg", "--name", "ops", "--resume", SID_B])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.bg_calls()[1][1:5], ["--agent", "ops", "-n", "ops"])
        self.role("worker")
        self.role("worker-2")   # an exact role wins over stripping "-<N>"
        rc, _, err = run(["bg", "--name", "worker-2", "--resume", SID_C])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.bg_calls()[2][1:5], ["--agent", "worker-2", "-n", "worker-2"])

    def test_resume_without_new_session_keeps_pin(self):
        pins = self.pins()
        self.write(os.path.join(pins, SID_A), "work/review\n")
        self.world["no_spawn"] = True
        self.save_world()
        rc, _, err = run(["bg", "reviewer", "--resume", SID_A])
        self.assertEqual(rc, 1)
        self.assertIn("pin was not moved", err)
        self.assertTrue(os.path.exists(os.path.join(pins, SID_A)))

    def test_launch_failure(self):
        self.world["bg_fail"] = True
        self.save_world()
        rc, _, err = run(["bg", "reviewer", "/inbox"])
        self.assertEqual(rc, 1)
        self.assertIn("boom", err)

    def test_did_not_appear(self):
        self.world["no_spawn"] = True
        self.save_world()
        rc, _, err = run(["bg", "reviewer", "/inbox"])
        self.assertEqual(rc, 1)
        self.assertIn("did not appear", err)
        self.assertEqual(run(["bg", "reviewer", "--no-verify", "/inbox"])[0], 0)


class Ls(Base):
    def test_lists_tabs_with_liveness(self):
        self.config({"tab": {"sessions": [["ops*", "infra"]]}})
        self.load_world()
        self.world["tmux"]["agents"]["windows"] = ["reviewer", "✋ worker-1", "shell"]
        self.world["tmux"]["infra"] = {"windows": ["ops"]}
        self.world["agents"] = [{"name": "reviewer", "status": "idle", "pid": 5},
                                {"name": "worker-1", "status": "busy", "pid": 6}]
        self.save_world()
        rc, out, _ = run(["ls"])
        self.assertEqual(rc, 0)
        lines = {l.split()[0] if not l.startswith("✋") else "worker-1": l for l in out.splitlines()[1:]}
        self.assertEqual(lines["reviewer"].split()[1:], ["tmux:agents", "yes", "5", "idle"])
        self.assertEqual(lines["worker-1"].split()[2:], ["tmux:agents", "yes", "6", "busy"])
        self.assertEqual(lines["shell"].split()[1:], ["tmux:agents", "no", "-", "-"])
        self.assertEqual(lines["ops"].split()[1:], ["tmux:infra", "no", "-", "-"])
