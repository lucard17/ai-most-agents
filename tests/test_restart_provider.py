"""restart spec (change restart-keeps-provider) — a return repeats the provider of the live process; one warning when the
role file and the process disagree. Red before the change: the role's `launch:` was used for every return."""

from __future__ import annotations

import io
import json
import os
import shlex
import stat
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import SID, Isolated

from aia import cli_recipe, compact, config, hooks, recipe, restart
from test_restart import BG, OLD, RestartWorld, run

SECRET_URL = "https://provider.invalid/v1-secret-path"
SECRET_KEY = "sk-secret-value-123"
TENV = {"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%5"}


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_recipe.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def on_path(case, *names, body="#!/bin/sh\nexit 0\n"):
    """Executables on this test's PATH (a launcher must exist before a return stops anything)."""
    d = os.path.join(case.tmp, "bin")
    os.makedirs(d, exist_ok=True)
    for n in names:
        p = os.path.join(d, n)
        with open(p, "w") as f:
            f.write(body)
        os.chmod(p, stat.S_IRWXU)
    old = os.environ["PATH"]
    os.environ["PATH"] = d + os.pathsep + old
    case.addCleanup(os.environ.__setitem__, "PATH", old)
    return d


class Provider(RestartWorld):
    """The role file says `launch: wrapper-x …`; the live process is what the person started by hand."""

    def setUp(self):
        super().setUp()
        self.config({"restart": {"up_timeout": 1, "fresh_env": False}, "context": {"tiers": [["probe", 20, 35, 50]]}})
        self.write(os.path.join(self.project, ".claude", "agents", "probe-role.md"),
                   "---\nname: probe-role\nlaunch: wrapper-x --wait --agent {role} -n {name}\n---\nx\n")
        self.bin = on_path(self, "wrapper-x", "wrapper-go", "wrapper-chosen")
        self.exe = os.path.join(self.bin, "wrapper-chosen")

    def live(self, env=None):
        self.proc(100, 1, ["/usr/bin/claude", "--agent", "probe-role", "-n", "probe", "--model", "sonnet",
                           "--resume", "probe"], dict(TENV, **(env or {})), start="500")

    def back(self):
        return self.lines()[-1]

    def hook_recipe(self, env, pid=100):
        """What the SessionStart hook writes: the session's own environment is the hook's."""
        recipe.record(config.load(), OLD, self.wd, pid, "interactive", env)
        return recipe.read("probe")

    def no_environ(self):
        """The environment of the process cannot be read now (the pane is still found by the multiplexer)."""
        patcher = mock.patch.object(restart.procs, "environ_known", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)


class ReturnProgram(Provider):
    def test_an_interactive_provider_session_without_the_bypass_restarts(self):
        on_path(self, "claude-go")
        self.provider("go")
        self.live({"AIA_LAUNCHER": "claude-go"})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)

    def test_a_restart_that_lost_the_bypass_is_refused_before_anything_is_stopped(self):
        on_path(self, "claude-go")
        self.provider("go")
        self.proc(100, 1, ["/usr/bin/claude", "--dangerously-skip-permissions", "--agent", "probe-role", "-n", "probe",
                           "--resume", "probe"], dict(TENV, AIA_LAUNCHER="claude-go"), start="500")
        real = restart.return_command
        with mock.patch.object(restart, "return_command",
                               side_effect=lambda *a, **k: [x for x in real(*a, **k) if x != "--dangerously-skip-permissions"]):
            rc, _, err = run("run", "probe")
        self.assertNotEqual(rc, 0)
        self.assertIn("--dangerously-skip-permissions", err)
        self.assertFalse([c for c in self.calls("tmux") if "send-keys" in c and "/exit" in c])

    def test_the_live_model_picks_the_ceiling_of_the_return(self):
        self.provider("go", aia={"max_context": {"m1": 500000, "m2": 100000}}, model="m1")
        self.config({"context": {"tiers": [["probe", 20, 35, 50]]}})
        self.proc(100, 1, ["claude-go", "--model", "m2", "-n", "probe"], dict(TENV))
        recipe.record(config.load(), OLD, self.wd, 100, "interactive", dict(TENV))  # the hook: the live line becomes the recipe
        got = restart.return_command(config.load(), 100, OLD, "probe", program="claude-go")
        env = json.loads(got[got.index("--settings") + 1])["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "100000")

    def test_a_settings_of_the_roles_launch_line_is_merged_not_doubled(self):
        self.write(os.path.join(self.project, ".claude", "agents", "probe-role.md"),
                   "---\nname: probe-role\nlaunch: wrapper-x --settings '{\"env\":{\"MINE\":\"1\"}}' --agent {role} -n {name}\n---\nx\n")
        self.proc(100, 1, ["wrapper-x", "--agent", "probe-role", "-n", "probe"], dict(TENV))
        recipe.record(config.load(), OLD, self.wd, 100, "interactive", dict(TENV))
        got = restart.return_command(config.load(), 100, OLD, "probe", program="wrapper-x")
        self.assertEqual(got.count("--settings"), 1, got)
        s = json.loads(got[got.index("--settings") + 1])
        self.assertEqual(s["env"]["MINE"], "1")
        self.assertIn("AIA_CONTEXT_TIERS", s["env"])

    def test_subscription_role_stays_plain_claude_with_its_model(self):
        self.live()  # no AIA_LAUNCHER, no ANTHROPIC_BASE_URL
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        back = self.back()
        self.assertTrue(back.startswith("cd %s && claude --model sonnet --agent probe-role -n probe " %
                                        shlex.quote(self.wd)), back)
        self.assertTrue(back.endswith("--resume " + OLD), back)
        self.assertNotIn("wrapper-x", back)

    def test_a_wrapper_that_says_its_name_is_repeated(self):
        self.live({"AIA_LAUNCHER": "wrapper-go"})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        # the role file names another launcher: the flags of the process are kept as they are (no `--wait` of wrapper-x)
        self.assertTrue(self.back().startswith("cd %s && wrapper-go --model sonnet --agent probe-role -n probe " %
                                               shlex.quote(self.wd)), self.back())
        self.assertNotIn("--wait", self.back())

    def test_the_launcher_of_the_role_strips_only_what_it_adds_itself(self):
        # same program as the role's launcher (by name, the process may say it with a path): `--agent` and `-n` are
        # added by the launcher itself, so they are not repeated; the program is the one the process came through
        path = os.path.join(self.bin, "wrapper-x")
        self.live({"AIA_LAUNCHER": path})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && %s --wait --agent probe-role -n probe --model sonnet " %
                                               (shlex.quote(self.wd), path)), self.back())

    def test_an_unnamed_provider_is_refused_and_no_value_is_printed(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL, "ANTHROPIC_AUTH_TOKEN": SECRET_KEY})
        before = self.typed()
        rc, out, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertIn("ANTHROPIC_AUTH_TOKEN", err)
        self.assertIn("aia recipe set probe launcher", err)
        log = os.path.join(self.tmp, "state", "restart.log")
        for text in (out, err, self.read(log) if os.path.exists(log) else ""):
            self.assertNotIn(SECRET_URL, text)
            self.assertNotIn(SECRET_KEY, text)
        self.assertEqual(self.typed(), before)  # nothing typed: the session was not stopped

    def test_the_persons_launcher_wins_over_the_process(self):
        self.live({"AIA_LAUNCHER": "wrapper-go", "ANTHROPIC_BASE_URL": SECRET_URL})
        self.assertEqual(self.hook_recipe({"AIA_LAUNCHER": "wrapper-go"})["launcher"], "wrapper-go")
        recipe.set_field("probe", "launcher", self.exe)
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && %s --model sonnet --agent probe-role" % (shlex.quote(self.wd), self.exe)),
                        self.back())

    def test_the_persons_plain_claude_unblocks_an_unnamed_provider(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL})
        self.hook_recipe({"ANTHROPIC_BASE_URL": SECRET_URL})
        recipe.set_field("probe", "launcher", "claude")
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && claude --model sonnet --agent probe-role" % shlex.quote(self.wd)),
                        self.back())

    def test_self_restart_refuses_in_the_turn(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL})
        self.proc(os.getpid(), 100, ["python3", "-m", "aia", "restart", "self"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = OLD
        os.environ["ANTHROPIC_BASE_URL"] = SECRET_URL  # the session's own environment: what the command runs in
        self.named(OLD, "probe")
        rc, out, err = run("self")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertNotIn(SECRET_URL, out + err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "restart", "self-%s.json" % OLD)))

    def test_background_resume_refuses_an_unnamed_provider(self):
        # a bg row's pid is the daemon's spare, not the session: the recipe (written inside the session) answers
        self.proc(200, 1, ["/usr/bin/claude", "--bg", "--agent", "worker", "-n", "worker-1"],
                  {"ANTHROPIC_BASE_URL": SECRET_URL})
        rc, out, err = run("run", "worker-1")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertNotIn(SECRET_URL, out + err)
        self.assertFalse([c for c in self.calls("claude") if "--resume" in c or c[:1] == ["stop"]])

    def test_idle_compaction_resume_refuses_an_unknown_provider(self):
        self.proc(200, 1, ["claude bg-spare"])
        log = []
        self.assertEqual(compact.relaunch_bg(config.load(), BG, self.wd, "worker-1", "/wake-up", log.append), "")
        self.assertIn("recipe", " ".join(log))
        self.assertFalse([c for c in self.calls("claude") if "--resume" in c or c[:1] == ["stop"]])

    def test_background_resume_goes_through_the_programs_launcher(self):
        mark = os.path.join(self.tmp, "launcher-used")
        self.write(self.exe, "#!/bin/sh\necho used >> %s\nexec \"$AIA_CLAUDE\" \"$@\"\n" % shlex.quote(mark))
        os.chmod(self.exe, 0o755)
        # the session's own recipe, written by its hook, names the launcher
        self.proc(200, 1, ["claude bg-spare"], {"ANTHROPIC_BASE_URL": SECRET_URL})
        self.named(BG, "worker-1")
        recipe.record(config.load(), BG, self.wd, None, "background", {"AIA_LAUNCHER": self.exe})
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.exists(mark))


class UnknownEnvironment(Provider):
    """An environment that cannot be read is not "no provider" (dead process, no pid, a bg-spare, no /proc)."""

    def test_recorded_launcher_answers(self):
        self.live({"AIA_LAUNCHER": "wrapper-go"})
        rec = self.hook_recipe({"AIA_LAUNCHER": "wrapper-go"})
        self.assertEqual(rec["launcher"], "wrapper-go")
        self.assertEqual(restart.return_program(config.load(), None, rec, "probe"), "wrapper-go")
        self.assertEqual(restart.return_program(config.load(), 99999, rec, "probe"), "wrapper-go")
        self.no_environ()
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && wrapper-go " % shlex.quote(self.wd)), self.back())

    def test_recipe_of_a_read_plain_claude_answers_plain(self):
        self.live()
        rec = self.hook_recipe({})
        self.assertNotIn("launcher_unknown", rec)
        self.no_environ()
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && claude " % shlex.quote(self.wd)), self.back())

    def test_launcher_unknown_recipe_refuses(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL})
        self.assertTrue(self.hook_recipe({"ANTHROPIC_BASE_URL": SECRET_URL})["launcher_unknown"])
        self.no_environ()
        before = self.typed()
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("aia recipe set probe launcher", err)
        self.assertEqual(self.typed(), before)

    def test_no_recipe_refuses(self):
        self.live()
        self.no_environ()
        before = self.typed()
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("cannot be read", err)
        self.assertEqual(self.typed(), before)

    def test_a_bg_spare_process_is_not_read(self):
        # the spare's environment is the daemon's: neither its provider variables nor its AIA_LAUNCHER mean anything
        self.proc(200, 1, ["claude bg-spare"], {"ANTHROPIC_BASE_URL": SECRET_URL, "AIA_LAUNCHER": "wrapper-go"})
        rec = {"name": "worker-1", "user_set": [], "env_read": True}
        self.assertEqual(restart.return_program(config.load(), 200, rec, "worker-1"), "claude")
        with self.assertRaises(restart.Refused):
            restart.return_program(config.load(), 200, {"name": "worker-1", "launcher_unknown": True}, "worker-1")
        with self.assertRaises(restart.Refused):
            restart.return_program(config.load(), 200, None, "worker-1")

    def test_the_hook_without_a_pid_or_environment_records_unknown(self):
        self.named(OLD, "probe")
        recipe.record(config.load(), OLD, self.wd, None, "interactive")
        rec = recipe.read("probe")
        self.assertTrue(rec["launcher_unknown"])
        self.assertTrue(rec["command"].startswith("# launcher unknown"), rec["command"])


class OlderRecipes(Provider):
    """A recipe written before the hook read the environment (origin/main format: no `env_read`, and `launcher`, when
    present, was the role file's) is not "verified plain claude" — 11 live background recipes look like this."""

    OLD_FORMAT = {"name": "worker-1", "session_id": BG, "cwd": "/w", "agent": "worker", "kind": "background",
                  "args": ["--origin", "--spawned-by"], "user_set": []}

    def test_a_recipe_without_the_mark_refuses_when_the_environment_is_unknown(self):
        recipe._write(dict(self.OLD_FORMAT))
        with self.assertRaises(restart.Refused):
            restart.return_program(config.load(), None, recipe.read("worker-1"), "worker-1")
        with self.assertRaises(restart.Refused):  # a bg row's pid: the spare
            self.proc(200, 1, ["claude bg-spare"])
            restart.return_program(config.load(), 200, recipe.read("worker-1"), "worker-1")

    def test_an_old_role_file_launcher_is_not_trusted_either(self):
        recipe._write(dict(self.OLD_FORMAT, launcher="wrapper-x"))
        with self.assertRaises(restart.Refused):
            restart.return_program(config.load(), None, recipe.read("worker-1"), "worker-1")

    def test_the_next_session_start_makes_it_answer(self):
        recipe._write(dict(self.OLD_FORMAT))
        self.named(BG, "worker-1")
        rec = recipe.record(config.load(), BG, self.wd, None, "background", {})
        rec = recipe.read("worker-1")
        self.assertTrue(rec["env_read"])
        self.assertEqual(restart.return_program(config.load(), None, rec, "worker-1"), "claude")

    def test_a_record_without_any_environment_does_not_vouch(self):
        self.named(BG, "worker-1")
        recipe.record(config.load(), BG, self.wd, None, "background")  # no pid, no environment
        rec = recipe.read("worker-1")
        self.assertTrue(rec["launcher_unknown"])
        self.assertNotIn("env_read", rec)

    def test_the_unknown_mark_beats_the_env_read_mark(self):
        recipe._write(dict(self.OLD_FORMAT, env_read=True, launcher_unknown=True))
        with self.assertRaises(restart.Refused):
            restart.return_program(config.load(), None, recipe.read("worker-1"), "worker-1")

    def test_a_persons_launcher_is_not_a_read_environment(self):
        self.named(BG, "worker-1")
        recipe.record(config.load(), BG, self.wd, None, "background", {})
        recipe.set_field("worker-1", "launcher", os.path.join(self.bin, "wrapper-chosen"))
        rec = recipe.read("worker-1")
        rec.pop("env_read", None)
        recipe._write(rec)
        recipe.record(config.load(), BG, self.wd, None, "background")  # nothing seen this time
        self.assertNotIn("env_read", recipe.read("worker-1"))

    def test_a_person_set_launcher_missing_from_the_hooks_path_stays(self):
        self.named(BG, "worker-1")
        recipe.record(config.load(), BG, self.wd, None, "background", {})
        recipe.set_field("worker-1", "launcher", os.path.join(self.bin, "wrapper-chosen"))
        os.unlink(os.path.join(self.bin, "wrapper-chosen"))  # gone from where the hook runs
        recipe.record(config.load(), BG, self.wd, None, "background", {})
        rec = recipe.read("worker-1")
        self.assertEqual(rec["launcher"], os.path.join(self.bin, "wrapper-chosen"))
        self.assertNotIn("launcher_unknown", rec)
        self.assertTrue(rec["command"].startswith("cd "), rec["command"])
        with self.assertRaises(restart.Refused):  # checked when it matters: at the return
            restart.return_program(config.load(), None, rec, "worker-1")


class DaemonIsNotTheSession(Provider):
    def test_the_background_daemon_is_not_claude_and_its_environment_is_not_read(self):
        from aia import procs
        self.proc(300, 1, ["/x/claude.exe", "daemon", "run"], {"ANTHROPIC_BASE_URL": SECRET_URL})
        self.proc(301, 300, ["bash"])
        self.proc(302, 301, ["python3"])
        self.assertFalse(procs.is_claude(300))
        self.assertIsNone(procs.claude_ancestor(302))
        self.assertIsNone(restart.known_env(300))
        self.assertTrue(procs.is_claude(100))

    def test_self_restart_uses_the_sessions_own_environment(self):
        # inside a background session: the nearest claude-looking ancestor is the daemon; its environment is not read
        self.proc(300, 1, ["/x/claude.exe", "daemon", "run"], {"ANTHROPIC_BASE_URL": SECRET_URL})
        self.proc(os.getpid(), 300, ["python3", "-m", "aia", "restart", "self"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = BG
        self.named(BG, "worker-1")
        recipe.record(config.load(), BG, self.wd, None, "background", {})  # a plain-claude session, read by its hook
        rc, _, err = run("self")
        self.assertEqual(rc, 0, err)

    def test_self_restart_in_a_session_on_an_unnamed_provider_refuses_whatever_the_recipe_says(self):
        self.proc(300, 1, ["/x/claude.exe", "daemon", "run"])
        self.proc(os.getpid(), 300, ["python3", "-m", "aia", "restart", "self"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = BG
        os.environ["ANTHROPIC_BASE_URL"] = SECRET_URL
        self.named(BG, "worker-1")
        recipe._write({"name": "worker-1", "session_id": BG, "cwd": "/w", "agent": None, "kind": "background",
                       "args": [], "user_set": [], "env_read": True})
        rc, _, err = run("self")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)


class InTheSession(Provider):
    """/self-restart and /self-compact of a session whose process the plugin cannot read (background): the request is
    judged in the turn, by the recipe rewritten from the session's own environment; and a recipe of older code mends
    itself on the next prompt."""

    OLD_FORMAT = {"name": "worker-1", "session_id": BG, "cwd": "/w", "agent": None, "kind": "background",
                  "args": ["--origin", "--spawned-by"], "user_set": []}

    def bg_session(self, env=None):
        self.proc(300, 1, ["/x/claude.exe", "daemon", "run"])
        self.proc(os.getpid(), 300, ["python3", "-m", "aia"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = BG
        os.environ["AIA_FORCE_BG"] = "1"
        self.named(BG, "worker-1")
        for k, v in (env or {}).items():
            os.environ[k] = v
            self.addCleanup(os.environ.pop, k, None)

    def test_self_restart_of_a_session_with_an_old_recipe_is_accepted_after_the_rewrite(self):
        self.bg_session()
        recipe._write(dict(self.OLD_FORMAT))  # without env_read: the deferred run would refuse it
        rc, out, err = run("self")
        self.assertEqual(rc, 0, err)
        self.assertTrue(recipe.read("worker-1")["env_read"])

    def test_self_restart_of_a_session_on_an_unnamed_provider_is_refused_in_the_turn(self):
        self.bg_session({"ANTHROPIC_BASE_URL": SECRET_URL})
        recipe._write(dict(self.OLD_FORMAT, env_read=True))
        rc, out, err = run("self")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertNotIn("accepted", out)
        self.assertNotIn(SECRET_URL, out + err)

    def with_home(self):
        os.makedirs(self.pins(), exist_ok=True)
        self.write(self.pins(BG), "work/x\n")
        self.write(os.path.join(self.project, "work", "x", "context.md"), "s")

    def test_compact_request_of_a_background_session_is_judged_in_the_turn(self):
        from aia import compact
        self.bg_session({"ANTHROPIC_BASE_URL": SECRET_URL})
        self.with_home()
        rc_out, rc_err = io.StringIO(), io.StringIO()
        with redirect_stdout(rc_out), redirect_stderr(rc_err):
            rc = compact.request(["the focus"])
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", rc_err.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "compact", BG + ".json")))

    def test_compact_request_of_a_healthy_background_session_is_accepted(self):
        from aia import compact
        self.bg_session()
        self.with_home()
        self.world["agents"] = [{"id": BG[:8], "sessionId": BG, "name": "worker-1", "kind": "background",
                                 "status": "idle", "state": "done", "cwd": self.wd}]
        self.save_world()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            rc = compact.request(["the focus"])
        self.assertEqual(rc, 0, out.getvalue())
        self.assertTrue(recipe.read("worker-1")["env_read"])

    def prompt(self, sid=BG):
        with redirect_stdout(io.StringIO()):
            hooks.prompt({"session_id": sid, "prompt": "hello", "cwd": self.wd})

    def test_every_prompt_mends_an_old_recipe_from_the_sessions_own_environment(self):
        self.bg_session()
        recipe._write(dict(self.OLD_FORMAT))
        self.prompt()
        rec = recipe.read("worker-1")
        self.assertTrue(rec["env_read"])
        self.assertEqual(restart.return_program(config.load(), None, rec, "worker-1"), "claude")

    def test_a_prompt_is_cheap_when_the_recipe_already_says_so(self):
        self.bg_session()
        recipe.record(config.load(), BG, self.wd, None, "background", dict(os.environ))
        before = os.stat(recipe.path("worker-1")).st_mtime_ns
        self.prompt()
        self.assertEqual(os.stat(recipe.path("worker-1")).st_mtime_ns, before)

    def test_a_prompt_follows_a_changed_environment(self):
        self.bg_session()
        recipe.record(config.load(), BG, self.wd, None, "background", dict(os.environ))
        os.environ["AIA_LAUNCHER"] = "wrapper-go"
        self.addCleanup(os.environ.pop, "AIA_LAUNCHER", None)
        self.prompt()
        self.assertEqual(recipe.read("worker-1")["launcher"], "wrapper-go")

    def test_a_prompt_reads_no_transcript_and_finds_its_recipe_by_the_session_id(self):
        self.bg_session()
        recipe._write(dict(self.OLD_FORMAT))
        with mock.patch("aia.claude.session_title", side_effect=AssertionError("transcript parsed on a prompt")):
            self.prompt()
        self.assertTrue(recipe.read("worker-1")["env_read"])

    def test_a_prompt_of_an_unknown_session_does_nothing(self):
        self.bg_session()
        with mock.patch("aia.claude.session_title", side_effect=AssertionError("transcript parsed")):
            self.assertFalse(recipe.refresh(config.load(), BG))  # a raise here would be the transcript being read
            self.prompt()
        self.assertIsNone(recipe.read("worker-1"))

    def test_a_recipe_of_another_session_with_the_same_name_is_not_rewritten(self):
        self.bg_session()
        other = "dddddddd-0000-0000-0000-000000000004"
        recipe._write(dict(self.OLD_FORMAT, session_id=other))
        self.prompt()
        rec = recipe.read("worker-1")
        self.assertEqual((rec["session_id"], "env_read" in rec), (other, False))
        self.assertFalse(recipe.refresh(config.load(), BG, force=True))  # nor by a command

    def test_a_forced_refresh_without_a_process_keeps_agent_args_and_cwd(self):
        self.bg_session()
        recipe._write(dict(self.OLD_FORMAT, agent="worker", args=["--model", "sonnet"], cwd="/w"))
        self.assertTrue(recipe.refresh(config.load(), BG, force=True))
        rec = recipe.read("worker-1")
        self.assertEqual((rec["agent"], rec["args"], rec["cwd"], rec["env_read"]), ("worker", ["--model", "sonnet"], "/w", True))

    def test_the_person_is_told_again_when_the_bridge_did_not_take_it(self):
        from aia import compact
        log = os.path.join(self.tmp, "bridge.log")
        bridge = os.path.join(self.tmp, "aimost-fake")
        self.write(bridge, "#!/bin/sh\necho \"$@\" >> %s\n[ -f %s ] && exit 0\nexit 1\n" % (
            shlex.quote(log), shlex.quote(os.path.join(self.tmp, "bridge-up"))))
        os.chmod(bridge, 0o755)
        os.environ["AIA_AIMOST"] = bridge
        self.proc(200, 1, ["claude bg-spare"])
        relaunch = lambda: compact.relaunch_bg(config.load(), BG, self.wd, "worker-1", "/wake-up", lambda m: None)
        relaunch()
        self.assertEqual(self.read(log).count("not resumed"), 1)
        self.assertEqual(len(restart.pending_refusals(config.load())), 1)  # the ls line is there either way
        self.write(os.path.join(self.tmp, "bridge-up"), "")
        relaunch()  # failed before: tried again, and now it went
        relaunch()  # told: not again
        self.assertEqual(self.read(log).count("not resumed"), 2)

    def stale_and_current(self, stale_newer=False):
        """Two recipe files for one session id (a rename, an old `<name>-NNNN`): the stale one sorts first."""
        a, b = ("2026-01-01T00:00:00+0000", "2026-02-01T00:00:00+0000")
        for name, upd in (("worker-1-1719", b if stale_newer else a), ("worker-1", a if stale_newer else b)):
            rec = dict(self.OLD_FORMAT, name=name, updated=upd, version=1)
            self.write(recipe.path(name), json.dumps(rec))

    def test_two_recipes_for_one_session_the_second_prompt_does_nothing(self):
        self.bg_session()
        self.stale_and_current()
        self.prompt()
        self.assertEqual(sorted(os.listdir(os.path.dirname(recipe.path("worker-1")))), ["worker-1.json"])
        self.assertTrue(recipe.read("worker-1")["env_read"])
        with mock.patch("aia.claude.session_title", side_effect=AssertionError("transcript parsed")), \
                mock.patch("aia.recipe.record", side_effect=AssertionError("record again")):
            self.prompt()

    def test_the_same_with_a_process_of_its_own_and_the_stale_one_newer(self):
        self.proc(100, 1, ["/usr/bin/claude", "-n", "worker-1"], {})
        self.proc(os.getpid(), 100, ["python3"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = BG
        self.named(BG, "worker-1")
        self.stale_and_current(stale_newer=True)
        self.prompt()  # record writes under the session's current name and the stale file goes
        self.assertEqual(sorted(os.listdir(os.path.dirname(recipe.path("worker-1")))), ["worker-1.json"])
        with mock.patch("aia.claude.session_title", side_effect=AssertionError("transcript parsed")), \
                mock.patch("aia.recipe.record", side_effect=AssertionError("record again")):
            self.prompt()

    def test_a_forced_refresh_without_a_process_keeps_the_real_name_when_the_stale_one_is_newer(self):
        self.bg_session()
        self.stale_and_current(stale_newer=True)
        self.assertTrue(recipe.refresh(config.load(), BG, force=True))
        self.assertEqual(os.listdir(os.path.dirname(recipe.path("worker-1"))), ["worker-1.json"])
        self.assertTrue(recipe.read("worker-1")["env_read"])

    def test_a_prompt_without_a_process_does_the_same_when_the_files_disagree(self):
        self.bg_session()
        self.stale_and_current(stale_newer=True)
        self.prompt()
        self.assertEqual(os.listdir(os.path.dirname(recipe.path("worker-1"))), ["worker-1.json"])
        self.assertTrue(recipe.read("worker-1")["env_read"])

    def test_on_equal_times_the_shorter_name_wins_not_the_alphabetical_first(self):
        same = "2026-02-01T00:00:00+0000"
        found = [dict(self.OLD_FORMAT, name="worker-1-1719", updated=same), dict(self.OLD_FORMAT, name="worker-1", updated=same)]
        self.assertEqual(recipe._pick(found)["name"], "worker-1")
        self.assertEqual(recipe._pick(found, "worker-1-1719")["name"], "worker-1-1719")  # the exact name beats all

    def test_what_the_person_set_in_a_stale_duplicate_is_kept(self):
        self.bg_session()
        self.stale_and_current()
        stale = recipe.read("worker-1-1719")
        stale.update(user_set=["cwd"], cwd="/elsewhere")
        self.write(recipe.path("worker-1-1719"), json.dumps(stale))
        self.prompt()
        rec = recipe.read("worker-1")
        self.assertEqual((rec["cwd"], rec["user_set"]), ("/elsewhere", ["cwd"]))

    def test_a_stuck_background_session_is_told_once_to_the_person(self):
        from aia import compact
        log = os.path.join(self.tmp, "bridge.log")
        bridge = os.path.join(self.tmp, "aimost-fake")
        self.write(bridge, "#!/bin/sh\necho \"$@\" >> %s\n" % shlex.quote(log))
        os.chmod(bridge, 0o755)
        os.environ["AIA_AIMOST"] = bridge
        self.proc(200, 1, ["claude bg-spare"])
        msgs = []
        for _ in range(2):
            self.assertEqual(compact.relaunch_bg(config.load(), BG, self.wd, "worker-1", "/wake-up", msgs.append), "")
        sent = self.read(log)
        self.assertEqual(sent.count("not resumed"), 1)  # once per session id
        self.assertIn("aia recipe set worker-1 launcher", sent)
        self.assertEqual([n for n, _ in restart.pending_refusals(config.load())], ["worker-1"])
        recipe._write({"name": "worker-1", "session_id": BG, "cwd": "/w", "agent": None, "kind": "background",
                       "args": [], "user_set": [], "env_read": True})
        self.assertEqual(restart.pending_refusals(config.load()), [])  # answered: gone
        self.assertEqual(os.listdir(restart._refused_dir()), [])  # and its file with it


class ProgramMustExist(Provider):
    def test_a_missing_program_is_refused_before_anything_is_stopped(self):
        self.live({"AIA_LAUNCHER": "wrapper-not-installed"})
        before = self.typed()
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("wrapper-not-installed", err)
        self.assertIn("not an executable on PATH", err)
        self.assertEqual(self.typed(), before)  # /exit was not typed

    def test_a_relative_path_is_refused(self):
        # `./wrapper-go` exists and is executable relative to the working directory — still not a program to trust
        cwd = os.getcwd()
        os.chdir(self.bin)
        self.addCleanup(os.chdir, cwd)
        self.live({"AIA_LAUNCHER": "./wrapper-go"})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertEqual(self.typed(), [])

    def test_a_missing_background_program_does_not_stop_the_session(self):
        self.proc(200, 1, ["claude bg-spare"])
        self.named(BG, "worker-1")
        recipe.record(config.load(), BG, self.wd, None, "background", {"AIA_LAUNCHER": "wrapper-go"})
        rec = recipe.read("worker-1")
        self.assertEqual(rec["launcher"], "wrapper-go")
        os.environ["PATH"] = "/nonexistent-dir"  # restored by the cleanup of on_path
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 1)
        self.assertFalse([c for c in self.calls("claude") if c[1:2] == ["stop"] or c[:1] == ["stop"]])


class PlainClaudeEnvironment(Provider):
    """Plain claude must not inherit the provider of whoever runs the restart (a session on another provider)."""

    def setUp(self):
        super().setUp()
        seen = os.path.join(self.tmp, "seen-env")
        self.seen = seen
        real = os.environ["AIA_CLAUDE"]
        self.write(os.path.join(self.tmp, "claude-spy"), "#!/bin/sh\ncase \" $* \" in *\" --resume \"*) env > %s;; esac\nexec %s \"$@\"\n"
                   % (shlex.quote(seen), shlex.quote(real)))
        os.chmod(os.path.join(self.tmp, "claude-spy"), 0o755)
        os.environ["AIA_CLAUDE"] = os.path.join(self.tmp, "claude-spy")
        os.environ.update({"ANTHROPIC_BASE_URL": SECRET_URL, "ANTHROPIC_AUTH_TOKEN": SECRET_KEY, "ANTHROPIC_MODEL": "m",
                           "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "245000"})
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL")])
        self.proc(200, 1, ["claude bg-spare"])
        self.named(BG, "worker-1")
        self.hook_bg = recipe.record(config.load(), BG, self.wd, None, "background", {})

    def test_the_callers_provider_variables_do_not_reach_plain_claude(self):
        self.config({"restart": {"fresh_env": False}})
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        seen = self.read(self.seen)
        self.assertNotIn("ANTHROPIC_", seen)
        self.assertNotIn("CLAUDE_CODE_MAX_CONTEXT_TOKENS", seen)

    def test_nor_through_the_fresh_environment_fallback(self):
        self.config({"restart": {"fresh_env": True}})  # no manager: the caller's environment is the fallback
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("ANTHROPIC_", self.read(self.seen))

    def test_a_launcher_gets_the_environment_as_it_is(self):
        self.write(os.path.join(self.bin, "wrapper-go"), "#!/bin/sh\nenv > %s\nexec \"$AIA_CLAUDE\" \"$@\"\n"
                   % shlex.quote(self.seen))
        recipe.record(config.load(), BG, self.wd, None, "background", {"AIA_LAUNCHER": "wrapper-go"})
        self.config({"restart": {"fresh_env": False}})
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        self.assertIn("ANTHROPIC_AUTH_TOKEN", self.read(self.seen))  # left to the launcher

    def test_an_interactive_plain_return_script_has_no_provider_variables(self):
        self.live()
        self.edit(lambda w: w.update(manager_env={"HOME": "/home/u", "PATH": "/usr/bin:/bin",
                                                  "ANTHROPIC_AUTH_TOKEN": SECRET_KEY, "ANTHROPIC_BASE_URL": SECRET_URL}))
        self.config({"restart": {"up_timeout": 1, "fresh_env": True}, "context": {"tiers": [["probe", 20, 35, 50]]}})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("ANTHROPIC_", self.load_world()["scripts"][0]["body"])


    def test_an_api_key_without_a_base_url_is_the_users_own_and_stays(self):
        os.environ.pop("ANTHROPIC_BASE_URL")
        self.config({"restart": {"fresh_env": False}})
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        seen = self.read(self.seen)
        self.assertIn("ANTHROPIC_AUTH_TOKEN=" + SECRET_KEY, seen)
        self.assertNotIn("CLAUDE_CODE_MAX_CONTEXT_TOKENS", seen)  # only this one is dropped


class RecipeLauncher(Isolated):
    def start(self, argv, env=None):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"] + argv)
        with mock.patch.dict(os.environ, env or {}), redirect_stdout(io.StringIO()):
            hooks.session_start({"session_id": SID, "cwd": self.project, "source": "startup"})

    def setUp(self):
        super().setUp()
        self.bin = on_path(self, "wrapper-go", "wrapper-chosen")
        self.exe = os.path.join(self.bin, "wrapper-chosen")
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "probe")

    def test_set_launcher_checks_the_path(self):
        self.start(["-n", "probe"])
        self.assertEqual(cli("set", "launcher", "no-such-program-xyz")[0], 2)
        self.assertEqual(cli("set", "launcher", os.path.join(self.tmp, "absent"))[0], 2)
        self.assertNotIn("launcher", recipe.read("probe")["user_set"])
        self.assertEqual(cli("set", "launcher", self.exe)[0], 0)
        rec = recipe.read("probe")
        self.assertEqual((rec["launcher"], "launcher" in rec["user_set"]), (self.exe, True))
        self.assertTrue(rec["command"].startswith("cd %s && %s " % (shlex.quote(self.project), self.exe)), rec["command"])
        self.assertEqual(cli("set", "launcher", "claude")[0], 0)  # plain claude: the person's word as well
        rec = recipe.read("probe")
        self.assertEqual((rec["launcher"], "launcher" in rec["user_set"]), (None, True))
        self.assertTrue(rec["command"].startswith("cd %s && claude " % shlex.quote(self.project)), rec["command"])

    def test_set_by_name_from_another_session(self):
        self.start(["-n", "probe"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = "other"
        self.assertEqual(cli("set", "probe", "launcher", self.exe)[0], 0)
        self.assertEqual(recipe.read("probe")["launcher"], self.exe)

    def test_the_hook_keeps_the_persons_launcher(self):
        self.start(["-n", "probe"])
        cli("set", "launcher", self.exe)
        self.start(["-n", "probe"], {"AIA_LAUNCHER": "wrapper-go"})
        self.assertEqual(recipe.read("probe")["launcher"], self.exe)

    def test_the_hook_records_the_launcher_from_its_own_environment(self):
        # the process of a background session is the daemon's spare: only the hook's environment is the session's
        self.start(["-n", "probe"], {"AIA_LAUNCHER": "wrapper-go"})
        self.assertEqual(recipe.read("probe")["launcher"], "wrapper-go")

    def test_apply_honours_the_launcher(self):
        rec = {"user_set": ["launcher"], "launcher": "wrapper-go"}
        self.assertEqual(recipe.apply(rec, ["claude", "-n", "a", "--resume", "x"], "/w")[0],
                         ["wrapper-go", "-n", "a", "--resume", "x"])
        rec = {"user_set": ["launcher"], "launcher": None}
        self.assertEqual(recipe.apply(rec, ["wrapper-go", "-n", "a"], "/w")[0], ["claude", "-n", "a"])
        self.assertEqual(recipe.apply({"user_set": []}, ["wrapper-go", "-n", "a"], "/w")[0], ["wrapper-go", "-n", "a"])

    def test_the_hook_records_an_unnamed_provider_without_claiming_plain_claude(self):
        self.start(["-n", "probe"], {"ANTHROPIC_BASE_URL": SECRET_URL})
        rec = recipe.read("probe")
        self.assertTrue(rec["launcher_unknown"])
        self.assertNotIn("launcher", rec)
        self.assertTrue(rec["command"].startswith("# launcher unknown"), rec["command"])
        self.assertNotIn(SECRET_URL, json.dumps(rec))
        # the person answers once: the flag goes, the command is real
        cli("set", "launcher", self.exe)
        rec = recipe.read("probe")
        self.assertNotIn("launcher_unknown", rec)
        self.assertTrue(rec["command"].startswith("cd "), rec["command"])


class Warning(Isolated):
    def setUp(self):
        super().setUp()
        self.write(os.path.join(self.project, ".claude", "agents", "role-a.md"),
                   "---\nname: role-a\nlaunch: wrapper-x --agent {role} -n {name}\n---\nx\n")
        self.bin = on_path(self, "wrapper-x", "wrapper-go")

    def start(self, env=None, argv=None, sid=SID):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"] + (argv or ["--agent", "role-a", "-n", "probe"]))
        out = io.StringIO()
        with mock.patch.dict(os.environ, env or {}), redirect_stdout(out):
            hooks.session_start({"session_id": sid, "cwd": self.project, "source": "startup"})
        return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]

    def test_one_line_once_per_session(self):
        first = self.start()
        self.assertIn("role-a runs on claude, its role file says wrapper-x", first)
        self.assertIn("aia recipe set probe launcher", first)
        self.assertNotIn("wrapper-x", self.start())  # the second SessionStart of the session: silent

    def test_a_new_session_id_warns_again(self):
        self.start()
        self.assertIn("wrapper-x", self.start(sid="22222222-0000-0000-0000-000000000000"))

    def test_an_unnamed_provider_is_not_called_claude(self):
        text = self.start({"ANTHROPIC_BASE_URL": SECRET_URL})
        self.assertIn("runs on an unnamed provider (ANTHROPIC_BASE_URL)", text)
        self.assertNotIn("runs on claude", text)
        self.assertNotIn(SECRET_URL, text)

    def test_the_session_title_is_read_once_by_the_hook(self):
        from aia import claude
        with mock.patch("aia.claude.session_title", wraps=claude.session_title) as m:
            self.start()
        self.assertEqual(m.call_count, 1)

    def test_a_renamed_session_finds_its_recipe(self):
        # the process was started with -n old-name; /rename made the transcript title `probe`, whose recipe has the choice
        self.named(SID, "probe")
        self.start()
        os.remove(os.path.join(self.tmp, "state", "restart", "provider-note-%s" % SID))
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.assertEqual(cli("set", "launcher", "claude")[0], 0)
        self.assertNotIn("role file says", self.start(argv=["--agent", "role-a", "-n", "old-name"]))

    def test_silent_when_the_process_runs_the_roles_launcher(self):
        self.assertNotIn("role file says", self.start({"AIA_LAUNCHER": os.path.join(self.bin, "wrapper-x")}))

    def test_silent_when_the_person_has_chosen(self):
        self.start()
        os.remove(os.path.join(self.tmp, "state", "restart", "provider-note-%s" % SID))
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "probe")
        self.assertEqual(cli("set", "launcher", "claude")[0], 0)
        self.assertNotIn("role file says", self.start())

    def test_silent_without_a_role_launch_line(self):
        self.write(os.path.join(self.project, ".claude", "agents", "role-b.md"), "---\nname: role-b\n---\nx\n")
        self.assertNotIn("role file says", self.start(argv=["--agent", "role-b", "-n", "probe"]))

    def test_a_failing_note_never_fails_the_hook(self):
        with mock.patch.object(restart.state, "state_dir", side_effect=OSError("disk")):
            text = self.start()
        self.assertIn("work home", text.lower())
        self.assertNotIn("role file says", text)


class ProviderChangeRefused(Provider):
    """`aia restart run X --provider P` on a session that refuses the restart (busy): the old process keeps running on
    the old provider, so the transcript and the recipe stay with it. Red before the fix: they already belonged to P."""

    def setUp(self):
        super().setUp()
        on_path(self, "claude-pa", "claude-pb")
        self.config({"providers": {"pa": "claude-pa", "pb": "claude-pb"},
                     "pa": {"base_url": "https://pa.invalid/anthropic", "model": "m-a", "family": "fam-a"},
                     "pb": {"base_url": "https://pb.invalid/anthropic", "model": "m-b", "family": "fam-b"}})
        self.pb = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "pb", "claude")
        os.makedirs(self.pb, exist_ok=True)
        self.src = os.path.join(os.environ["AIA_PROJECTS"], "-work-dir", OLD + ".jsonl")
        self.write(self.src, '{"type":"user","message":{"content":"hi"}}\n')
        self.write(recipe.path("probe"), json.dumps({"name": "probe", "session_id": OLD, "cwd": self.wd,
                                                     "launcher": "claude-pa", "settings": {"model": "m-a"}}))
        with open(recipe.path("probe"), "rb") as f:
            self.before = f.read()

    def test_a_busy_session_keeps_its_provider_transcript_and_recipe(self):
        self.status("probe", "busy")
        rc, out, err = run("run", "probe", "--provider", "pb")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("not idle", err)
        self.assertTrue(os.path.isfile(self.src), "the transcript left the old provider's dir")
        self.assertFalse(os.path.exists(os.path.join(self.pb, "projects", "-work-dir", OLD + ".jsonl")))
        with open(recipe.path("probe"), "rb") as f:
            self.assertEqual(f.read(), self.before)   # launcher, model and who set them: as before
        self.assertEqual(self.typed(), [])            # and nothing was typed into the pane

    def test_a_restart_that_went_through_keeps_the_new_provider(self):
        with mock.patch.object(restart, "run", return_value=0), \
                mock.patch("aia.sessions.check_wrapper", return_value=0):
            rc, out, err = run("run", "probe", "--provider", "pb")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(recipe.read("probe")["launcher"], "claude-pb")
        # choosing the provider only records the desired state; the real start (run, here mocked) moves the files
        self.assertTrue(os.path.isfile(self.src))
        self.assertFalse(os.path.exists(os.path.join(self.pb, "projects", "-work-dir", OLD + ".jsonl")))

    def test_a_restart_that_failed_after_the_stop_keeps_the_new_provider(self):
        # the old process is gone (stopped by the restart), the return failed: the next start runs on the new provider
        with mock.patch.object(restart, "run", return_value=1), \
                mock.patch.object(restart.procs, "alive", return_value=False):
            rc, out, err = run("run", "probe", "--provider", "pb")
        self.assertEqual(rc, 1, out + err)
        self.assertEqual(recipe.read("probe")["launcher"], "claude-pb")
        self.assertTrue(os.path.isfile(self.src))                  # files follow at the next real start


class ReconcileAtStart(Provider):
    """Every start reconciles the files with the desired provider: once before the old process is stopped (the model of
    another family reset, a conflict refused), once after it is gone (the transcript and its sidecar move)."""

    def test_a_restart_reconciles_before_the_launch(self):
        from aia import session_move
        on_path(self, "claude-go")
        self.provider("go")
        self.live({"AIA_LAUNCHER": "claude-go"})
        self.hook_recipe({"AIA_LAUNCHER": "claude-go"})
        calls = []
        real = session_move.reconcile

        def spy(cfg, name, launcher, dry, say, **kw):
            calls.append((launcher, kw.get("files"), kw.get("warn")))
            return real(cfg, name, launcher, dry, say, **kw)

        with mock.patch.object(session_move, "reconcile", side_effect=spy):
            rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertEqual(calls, [("claude-go", False, True), ("claude-go", True, False)])

    def test_a_refused_reconcile_stops_the_restart_before_the_exit(self):
        from aia import session_move
        self.live({"AIA_LAUNCHER": "wrapper-go"})
        before = self.typed()
        err = session_move.MoveError("target already has /x/%s.jsonl (newer or the same age as /y/%s.jsonl)" % (OLD, OLD))
        with mock.patch.object(session_move, "reconcile", side_effect=err):
            rc, _, stderr = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("target already has", stderr)
        self.assertEqual(self.typed(), before)                     # /exit was not typed: the session is untouched
