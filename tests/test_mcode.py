"""mcode roles (the ai-most wake list entries with adapter = "mcode"): the role record, the mapped session id, the TUI
launch line, live windows and the journal state; `aia up|close|restart run` for such a role."""

from __future__ import annotations

import base64
import io
import json
import os
import signal
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import Isolated

from aia import config, harness, mcode, restart, sessions


def out_of(fn, *a):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = fn(*a)
    return rc, o.getvalue() + e.getvalue()


def rec(role, stop=None):
    m = {"role": role, "content": [{"type": "text", "text": "x"}]}
    if stop is not None:
        m["stopReason"] = stop
    return json.dumps({"message_id": "m", "turn_id": "t", "message": m})


SID = "mvs_977e4f573b844f46863c81b666fd713a"

WAKE = """\
[[entry]]
name = "claude-role"
adapter = "claude"

[[entry]]
name = "mc-role"
adapter = "mcode"
args = ["--cwd", "{cwd}", "--no-ptc", "--permission", "full", "--model", "minimax/DeepSeek-Flash", "--max-steps", "20", "--timeout", "4m", "--append-system-prompt-file", "{cwd}/prompt.md"]

[[entry]]
name = "bad name"
adapter = "mcode"
args = ["--cwd", "/tmp"]

[[entry]]
name = "mc-bare"
adapter = "mcode"
"""


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], WAKE.format(cwd=self.project))
        self.write(os.path.join(os.environ["AIA_MCODE_SESSIONS"]), json.dumps({"mc-role": SID}))
        self.config({"providers": {"go": "claude-go"}}, user=True)
        self.cfg = config.load()

    def journal(self, lines, sid=SID):
        enc = base64.urlsafe_b64encode(sid.encode()).decode().rstrip("=")
        d = os.path.join(os.environ["AIA_MCODE_ROOT"], "2026", "12", "18", "07-49-56-session_" + enc)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "messages.jsonl")
        with open(p, "w") as f:
            f.write("\n".join(lines) + "\n")
        return p

    def tmux_out(self, text):
        fake = mock.Mock()
        fake.run = mock.Mock(return_value=text)
        return mock.patch.object(mcode.terminal, "get", return_value=fake)


class Roles(Base):
    def test_roles_read_the_wake_list_mcode_entries(self):
        r = mcode.roles(self.cfg)
        self.assertNotIn("claude-role", r)
        self.assertNotIn("bad name", r)
        self.assertEqual(sorted(r), ["mc-bare", "mc-role"])
        e = r["mc-role"]
        self.assertEqual(e["cwd"], self.project)
        self.assertEqual(e["model"], "minimax/DeepSeek-Flash")
        self.assertEqual(e["tui"], ["--no-ptc", "--append-system-prompt-file", self.project + "/prompt.md"])   # --permission/--max-steps/--timeout dropped
        self.assertEqual((r["mc-bare"]["cwd"], r["mc-bare"]["model"], r["mc-bare"]["tui"]), ("", "", []))

    def test_missing_or_broken_list_is_no_roles(self):
        os.unlink(os.environ["AIA_MCODE_WAKE_LIST"])
        self.assertEqual(mcode.roles(self.cfg), {})
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], "[[entry]\nname = ")
        self.assertEqual(mcode.roles(self.cfg), {})

    def test_equals_form_and_short_model(self):
        cwd, model, tui = mcode._split_args(["--cwd=/x/y", "-m", "minimax/M", "--permission=full", "--mode", "lightweight", "-c"])
        self.assertEqual((cwd, model, tui), ("/x/y", "minimax/M", ["--mode", "lightweight"]))
        cwd, model, tui = mcode._split_args(["--model=minimax/M", "--session", "mvs_x", "--no-ptc"])
        self.assertEqual((cwd, model, tui), ("", "minimax/M", ["--no-ptc"]))

    def test_wake_list_env_beats_config(self):
        self.config({"mcode": {"wake_list": "/from/config.list"}}, user=True)
        self.assertEqual(mcode.wake_list_path(config.load()), os.environ["AIA_MCODE_WAKE_LIST"])
        os.environ.pop("AIA_MCODE_WAKE_LIST")
        try:
            self.assertEqual(mcode.wake_list_path(config.load()), "/from/config.list")
        finally:
            os.environ["AIA_MCODE_WAKE_LIST"] = os.path.join(self.tmp, "wake.list")


class Launch(Base):
    def test_session_id_map_and_env_override(self):
        self.assertEqual(mcode.session_id("mc-role"), SID)
        self.assertIsNone(mcode.session_id("nobody"))
        p = os.path.join(self.tmp, "other.json")
        self.write(p, json.dumps({"mc-role": "mvs_other"}))
        self.assertEqual(mcode.session_id("mc-role", p), "mvs_other")

    def test_launch_argv_resumes_mapped_session_and_overrides_model(self):
        self.assertEqual(mcode.launch_argv(self.cfg, "mc-role"),
                         ["mcode", "--session", SID, "--model", "minimax/DeepSeek-Flash", "--no-ptc",
                          "--append-system-prompt-file", self.project + "/prompt.md"])
        self.assertEqual(mcode.launch_argv(self.cfg, "mc-role", model="minimax/M4")[:6],
                         ["mcode", "--session", SID, "--model", "minimax/M4", "--no-ptc"])
        self.assertEqual(mcode.launch_argv(self.cfg, "mc-bare", extra=["--mode", "lightweight"]), ["mcode", "--mode", "lightweight"])


class Calling(Base):
    def setUp(self):
        super().setUp()
        self._cwd = os.getcwd()
        self.addCleanup(os.chdir, self._cwd)
        self.addCleanup(os.environ.pop, "__MAVIS_MCODE_TOOLS_PROBE", None)

    def mcode_shell(self, cwd):
        os.environ["__MAVIS_MCODE_TOOLS_PROBE"] = "1"
        os.chdir(cwd)

    def test_role_of_session(self):
        self.assertEqual(mcode.role_of_session(SID), "mc-role")
        self.assertEqual(mcode.role_of_session("mvs_none"), "")
        self.assertEqual(mcode.role_of_session(""), "")

    def test_calling_role_needs_the_mcode_shell_marker_and_the_directory(self):
        os.chdir(self.project)
        self.assertEqual(mcode.calling_role(self.cfg), "")           # no mcode marker: not an mcode shell
        self.mcode_shell(self.project)
        self.assertEqual(mcode.calling_role(self.cfg), "mc-role")
        sub = os.path.join(self.project, "sub")
        os.makedirs(sub)
        os.chdir(sub)
        self.assertEqual(mcode.calling_role(self.cfg), "mc-role")    # a directory under the role's --cwd
        os.chdir(self.tmp)
        self.assertEqual(mcode.calling_role(self.cfg), "")

    def test_calling_session_id_prefers_claude_env(self):
        self.mcode_shell(self.project)
        self.assertEqual(mcode.calling_session_id(self.cfg), SID)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "claude-sid"
        self.assertEqual(mcode.calling_session_id(self.cfg), "claude-sid")

    def test_aia_home_works_from_an_mcode_shell(self):
        from aia import cli_home, home as aia_home
        self.mcode_shell(self.project)
        rc, out = out_of(cli_home.main, ["set", os.path.join(self.project, "notes")])
        self.assertEqual(rc, 0, out)
        self.assertEqual(aia_home.home_of(self.cfg, SID), os.path.join(self.project, "notes"))
        rc, out = out_of(cli_home.main, ["show"])
        self.assertEqual(rc, 0, out)
        self.assertIn("notes", out)

    def test_default_home_is_named_after_the_mcode_role(self):
        import subprocess
        from aia import home as aia_home
        repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        subprocess.run(["git", "-C", repo, "init", "-q"], check=True)
        home_dir, why = aia_home.default_home(SID, repo)
        self.assertEqual((home_dir, why), (os.path.join(repo, ".work", "mc-role"), ""))

    def test_compact_request_from_mcode_is_manual(self):
        from aia import compact
        self.mcode_shell(self.project)
        rc, out = out_of(compact.request, ["follow", "the", "plan"])
        self.assertEqual(rc, 3)
        self.assertIn("Stop hook", out)
        self.assertIn("/compact follow the plan", out)
        self.assertIn("/wake-up follow the plan", out)


class Windows(Base):
    ROW = "agents\t@9\tmc-role\t4242\tminimax-code\nagents\t@10\tmc-role\t4243\tbash\nview-1\t@11\tmc-role\t4244\tminimax-code\nagents\t@12\tother\t4245\tminimax-code\n"

    def test_windows_filters_name_session_and_command(self):
        with self.tmux_out(self.ROW):
            self.assertEqual(mcode.windows(self.cfg, "mc-role"), [{"tsession": "agents", "wid": "@9", "pid": 4242}])

    def test_no_tmux_is_no_windows(self):
        with self.tmux_out(None):
            self.assertEqual(mcode.windows(self.cfg, "mc-role"), [])
        with self.tmux_out("agents\t@9\tmc-role\tbadpid\tminimax-code\n"):
            self.assertEqual(mcode.windows(self.cfg, "mc-role"), [{"tsession": "agents", "wid": "@9", "pid": 0}])

    def test_open_tab_runs_the_tui_in_the_role_directory(self):
        argv = mcode.launch_argv(self.cfg, "mc-role")
        with mock.patch("aia.tab.pick_adapter") as pick:
            adapter = pick.return_value
            adapter.open_tab.return_value = None
            err, target = mcode.open_tab(self.cfg, "mc-role", argv, self.project)
        self.assertEqual((err, target), (None, "agents"))
        sess_name, name, wd, cmd = adapter.open_tab.call_args[0]
        self.assertEqual((sess_name, name, wd), ("agents", "mc-role", self.project))
        self.assertEqual(cmd, "cd %s && exec mcode --session %s --model minimax/DeepSeek-Flash --no-ptc --append-system-prompt-file %s/prompt.md"
                         % (self.project, SID, self.project))

    def test_wait_live_finds_or_times_out(self):
        cfg = dict(self.cfg, tab=dict(self.cfg["tab"], verify_timeout=0.2))
        with mock.patch.object(mcode, "windows", return_value=[{"pid": 1}]), mock.patch.object(mcode.time, "sleep"):
            self.assertIsNone(mcode.wait_live(cfg, "mc-role", 1))
        with mock.patch.object(mcode, "windows", return_value=[]), mock.patch.object(mcode.time, "sleep"):
            self.assertIn("did not appear", mcode.wait_live(cfg, "mc-role", 0.01))


class Journal(Base):
    def test_status_idle_busy_unknown(self):
        self.journal([rec("user"), rec("assistant", "stop")])
        self.assertEqual(mcode.status("mc-role"), ("idle", "stop"))
        self.journal([rec("user")])
        self.assertEqual(mcode.status("mc-role")[0], "busy")
        self.assertIn("user", mcode.status("mc-role")[1])
        self.journal([rec("user"), rec("assistant", "toolUse")])
        self.assertEqual(mcode.status("mc-role")[0], "busy")
        self.journal([rec("assistant")])
        self.assertEqual(mcode.status("mc-role")[0], "busy")

    def test_no_session_or_journal_is_unknown(self):
        self.assertEqual(mcode.status("nobody")[0], "unknown")
        os.unlink(os.environ["AIA_MCODE_SESSIONS"])
        self.assertEqual(mcode.status("mc-role")[0], "unknown")
        self.write(os.environ["AIA_MCODE_SESSIONS"], json.dumps({"mc-role": SID}))
        self.assertEqual(mcode.status("mc-role")[0], "unknown")           # map says the id, no journal yet
        self.assertEqual(mcode.journal_path(SID), None)


class Up(Base):
    def test_dry_prints_the_launch_and_starts_nothing(self):
        rc, out = out_of(sessions.up, ["mc-role", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("(dry) mcode --session " + SID + " --model minimax/DeepSeek-Flash --no-ptc", out)
        self.assertIn("--session " + SID, out)
        self.assertIn(self.project, out)
        self.assertFalse([c for c in self.calls("tmux") if "new-window" in c])

    def test_provider_is_refused_for_mcode(self):
        rc, out = out_of(sessions.up, ["mc-role", "--provider", "go", "--dry"])
        self.assertEqual(rc, 2)
        self.assertIn("--provider is for Claude sessions", out)

    def test_live_window_is_refused_already_live(self):
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 77}]):
            rc, out = out_of(sessions.up, ["mc-role", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("already live (pid 77)", out)
        self.assertIn("aia restart run mc-role", out)

    def test_no_cwd_in_the_wake_list_is_refused(self):
        rc, out = out_of(sessions.up, ["mc-bare", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("--cwd", out)

    def test_model_override_and_extra_args(self):
        rc, out = out_of(sessions.up, ["mc-role", "--model", "minimax/M4", "--dry", "--", "--mode", "lightweight"])
        self.assertEqual(rc, 0, out)
        self.assertIn("(dry) mcode --session " + SID + " --model minimax/M4 --no-ptc", out)
        self.assertIn("--mode lightweight", out)

    def test_up_opens_the_window_and_verifies(self):
        seq = [[], [{"tsession": "agents", "wid": "@9", "pid": 77}]]
        with mock.patch.object(mcode, "windows", side_effect=lambda cfg, n: seq.pop(0) if seq else [{"tsession": "agents", "wid": "@9", "pid": 77}]), \
                mock.patch.object(mcode, "open_tab", return_value=(None, "agents")) as op:
            rc, out = out_of(sessions.up, ["mc-role"])
        self.assertEqual(rc, 0, out)
        self.assertIn("tab mc-role (tmux:agents), --session " + SID, out)
        self.assertIn("is up, pid 77 (mcode)", out)
        self.assertEqual(op.call_args[0][1], "mc-role")
        self.assertEqual(op.call_args[0][2][:3], ["mcode", "--session", SID])

    def test_open_error_is_reported(self):
        with mock.patch.object(mcode, "windows", return_value=[]), \
                mock.patch.object(mcode, "open_tab", return_value=("tmux: new-window failed", "agents")):
            rc, out = out_of(sessions.up, ["mc-role"])
        self.assertEqual(rc, 1)
        self.assertIn("new-window failed", out)


class Close(Base):
    def window(self):
        return [{"tsession": "agents", "wid": "@9", "pid": 4442}]

    def test_not_live(self):
        with mock.patch.object(mcode, "windows", return_value=[]):
            rc, out = out_of(sessions.close, ["mc-role", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("is not live", out)

    def test_busy_is_refused_unless_forced(self):
        self.journal([rec("user")])
        with mock.patch.object(mcode, "windows", return_value=self.window()), mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["mc-role", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertIn("--force", out)
        self.assertFalse(k.called)

    def test_unknown_state_is_refused_unless_forced(self):
        with mock.patch.object(mcode, "windows", return_value=self.window()), mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["mc-role", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertFalse(k.called)

    def test_show_only_prints_the_plan(self):
        self.journal([rec("assistant", "stop")])
        with mock.patch.object(mcode, "windows", return_value=self.window()), mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["mc-role"])
        self.assertEqual(rc, 0)
        self.assertIn("show only", out)
        self.assertIn("pid 4442", out)
        self.assertFalse(k.called)

    def test_idle_window_is_stopped_and_removed(self):
        self.journal([rec("assistant", "stop")])
        alive = [self.window()[:]]
        killed = []

        def kill(pid, sig):
            killed.append((pid, sig))
            alive.clear()
        with mock.patch.object(mcode, "windows", side_effect=lambda cfg, n: alive[0] if alive else []), \
                mock.patch("os.kill", side_effect=kill):
            rc, out = out_of(sessions.close, ["mc-role", "--yes"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(killed, [(4442, signal.SIGTERM)])
        self.assertIn("stopped", out)

    def test_window_is_removed_by_tmux_when_term_does_not_stop_it(self):
        self.journal([rec("user")])                                      # busy, forced
        alive = [self.window()[:]]
        tm = mock.Mock()

        def tmrun(args, timeout=3):
            if args[:1] == ["kill-window"]:
                alive.clear()
            return ""
        tm.run = mock.Mock(side_effect=tmrun)
        with mock.patch.object(mcode, "windows", side_effect=lambda cfg, n: alive[0] if alive else []), \
                mock.patch.object(sessions, "terminal") as term, mock.patch("os.kill"), mock.patch.object(sessions, "time") as st:
            term.get.return_value = tm
            st.time.side_effect = [0.0, 1e9, 1e9]
            st.sleep = lambda s: None
            rc, out = out_of(sessions.close, ["mc-role", "--yes", "--force"])
        self.assertEqual(rc, 0, out)
        self.assertIn(mock.call(["kill-window", "-t", "@9"]), tm.run.call_args_list)


class Restart(Base):
    def test_dry_idle_role(self):
        self.journal([rec("assistant", "stop")])
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "mc-role", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("(dry) would restart mc-role (mcode)", out)

    def test_dry_busy_refused_with_force_hint(self):
        self.journal([rec("user")])
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "mc-role", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertIn("--force restarts anyway", out)
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "mc-role", "--dry", "--force"])
        self.assertEqual(rc, 0, out)

    def test_not_live_role(self):
        with mock.patch.object(mcode, "windows", return_value=[]):
            rc, out = out_of(restart.main, ["run", "mc-role", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("no live session", out)

    def test_provider_and_then_are_refused(self):
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "mc-role", "--provider", "go"])
            self.assertEqual(rc, 2)
            self.assertIn("--provider is for Claude sessions", out)
            rc, out = out_of(restart.main, ["run", "mc-role", "--then", "/wake-up"])
            self.assertEqual(rc, 2)
            self.assertIn("--then is not supported", out)

    def test_run_closes_and_reopens_with_model_override(self):
        self.journal([rec("assistant", "stop")])
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]), \
                mock.patch.object(harness.get("mcode"), "close", return_value=0) as cl, \
                mock.patch.object(harness.get("mcode"), "up", return_value=0) as op:
            rc, out = out_of(restart.main, ["run", "mc-role", "--model", "minimax/M4"])
        self.assertEqual(rc, 0, out)
        self.assertIn("'mc-role' restarted (mcode)", out)
        self.assertEqual(cl.call_args[0][1:3], ("mc-role", True))
        self.assertEqual(op.call_args[0][1], "mc-role")
        self.assertEqual(op.call_args[0][4], "minimax/M4")

    def test_a_failed_stop_does_not_open_again(self):
        self.journal([rec("assistant", "stop")])
        with mock.patch.object(mcode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]), \
                mock.patch.object(harness.get("mcode"), "close", return_value=1), \
                mock.patch.object(harness.get("mcode"), "up", return_value=0) as op:
            rc, out = out_of(restart.main, ["run", "mc-role"])
        self.assertEqual(rc, 1)
        self.assertIn("not stopped", out)
        self.assertFalse(op.called)
