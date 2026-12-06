"""restart spec (change restart-keeps-provider) — a return repeats the provider of the live process; one warning when the
role file and the process disagree. Red before the change: the role's `launch:` was used for every return."""

from __future__ import annotations

import io
import json
import os
import shlex
import stat
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import cli_recipe, config, hooks, recipe, restart
from test_restart import OLD, RestartWorld, run

SECRET_URL = "https://provider.invalid/v1-secret-path"
SECRET_KEY = "sk-secret-value-123"
ZENV = {"ZELLIJ": "0", "ZELLIJ_PANE_ID": "5", "ZELLIJ_SESSION_NAME": "zs1"}


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_recipe.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Provider(RestartWorld):
    """The role file says `launch: wrapper-x …`; the live process is what the person started by hand."""

    def setUp(self):
        super().setUp()
        self.config({"restart": {"up_timeout": 1, "fresh_env": False}, "context": {"tiers": [["probe", 20, 35, 50]]}})
        self.write(os.path.join(self.project, ".claude", "agents", "probe-role.md"),
                   "---\nname: probe-role\nlaunch: wrapper-x --wait --agent {role} -n {name}\n---\nx\n")
        self.exe = os.path.join(self.tmp, "wrapper-chosen")
        self.write(self.exe, "#!/bin/sh\nexit 0\n")
        os.chmod(self.exe, 0o755)

    def live(self, env=None):
        self.proc(100, 1, ["/usr/bin/claude", "--agent", "probe-role", "-n", "probe", "--model", "sonnet",
                           "--resume", "probe"], dict(ZENV, **(env or {})), start="500")

    def back(self):
        return self.lines()[-1]


class ReturnProgram(Provider):
    def test_subscription_role_stays_plain_claude_with_its_model(self):
        self.live()  # no AIA_LAUNCHER, no ANTHROPIC_BASE_URL
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        back = self.back()
        self.assertTrue(back.startswith("cd %s && claude --agent probe-role -n probe --model sonnet " %
                                        shlex.quote(self.wd)), back)
        self.assertTrue(back.endswith("--resume " + OLD), back)
        self.assertNotIn("wrapper-x", back)

    def test_a_wrapper_that_says_its_name_is_repeated(self):
        self.live({"AIA_LAUNCHER": "wrapper-go"})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        # the role file names another launcher: the flags of the process are kept as they are (no `--wait` of wrapper-x)
        self.assertTrue(self.back().startswith("cd %s && wrapper-go --agent probe-role -n probe --model sonnet " %
                                               shlex.quote(self.wd)), self.back())
        self.assertNotIn("--wait", self.back())

    def test_the_launcher_of_the_role_strips_only_what_it_adds_itself(self):
        # same program as the role's launcher (by name, the process may say it with a path): `--agent` and `-n` are
        # added by the launcher itself, so they are not repeated; the program is the one the process came through
        self.live({"AIA_LAUNCHER": "/opt/wrappers/wrapper-x"})
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && /opt/wrappers/wrapper-x --wait --agent probe-role -n probe "
                                               "--model sonnet " % shlex.quote(self.wd)), self.back())

    def test_an_unnamed_provider_is_refused_and_no_value_is_printed(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL, "ANTHROPIC_AUTH_TOKEN": SECRET_KEY})
        before = self.typed()
        rc, out, err = run("run", "probe")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertIn("ANTHROPIC_AUTH_TOKEN", err)
        self.assertIn("aia recipe set probe launcher", err)
        for text in (out, err, self.read(os.path.join(self.tmp, "state", "restart.log"))
                     if os.path.exists(os.path.join(self.tmp, "state", "restart.log")) else ""):
            self.assertNotIn(SECRET_URL, text)
            self.assertNotIn(SECRET_KEY, text)
        self.assertEqual(self.typed(), before)  # nothing typed: the session was not stopped

    def test_the_persons_launcher_wins_over_the_process(self):
        self.live({"AIA_LAUNCHER": "wrapper-go", "ANTHROPIC_BASE_URL": SECRET_URL})
        recipe.record(config.load(), OLD, self.wd, 100, "interactive")  # refused? no: AIA_LAUNCHER names it
        self.assertEqual(recipe.read("probe")["launcher"], "wrapper-go")
        recipe.set_field("probe", "launcher", self.exe)
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && %s --agent probe-role" % (shlex.quote(self.wd), self.exe)),
                        self.back())

    def test_the_persons_plain_claude_unblocks_an_unnamed_provider(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL})
        recipe.record(config.load(), OLD, self.wd, 100, "interactive")
        recipe.set_field("probe", "launcher", "claude")
        rc, _, err = run("run", "probe")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.back().startswith("cd %s && claude --agent probe-role" % shlex.quote(self.wd)),
                        self.back())

    def test_self_restart_refuses_in_the_turn(self):
        self.live({"ANTHROPIC_BASE_URL": SECRET_URL})
        self.proc(os.getpid(), 100, ["python3", "-m", "aia", "restart", "self"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = OLD
        self.named(OLD, "probe")
        rc, out, err = run("self")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertNotIn(SECRET_URL, out + err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "restart", "self-%s.json" % OLD)))

    def test_background_resume_refuses_an_unnamed_provider(self):
        self.proc(200, 1, ["/usr/bin/claude", "--bg", "--agent", "worker", "-n", "worker-1"],
                  {"ANTHROPIC_BASE_URL": SECRET_URL})
        rc, out, err = run("run", "worker-1")
        self.assertEqual(rc, 1)
        self.assertIn("ANTHROPIC_BASE_URL", err)
        self.assertNotIn(SECRET_URL, out + err)
        self.assertFalse([c for c in self.calls("claude") if "--resume" in c])  # not stopped, not resumed

    def test_idle_compaction_resume_refuses_an_unnamed_provider(self):
        from aia import compact
        self.proc(200, 1, ["/usr/bin/claude", "--bg", "--agent", "worker", "-n", "worker-1"],
                  {"ANTHROPIC_BASE_URL": SECRET_URL})
        log = []
        self.assertEqual(compact.relaunch_bg(config.load(), "cccccccc-0000-0000-0000-000000000003", self.wd, "worker-1",
                                             "/wake-up", log.append), "")
        self.assertIn("ANTHROPIC_BASE_URL", " ".join(log))
        self.assertNotIn(SECRET_URL, " ".join(log))
        self.assertFalse([c for c in self.calls("claude") if "--resume" in c or c[:1] == ["stop"]])

    def test_background_resume_goes_through_the_programs_launcher(self):
        mark = os.path.join(self.tmp, "launcher-used")
        self.write(self.exe, "#!/bin/sh\necho used >> %s\nexec \"$AIA_CLAUDE\" \"$@\"\n" % shlex.quote(mark))
        os.chmod(self.exe, 0o755)
        self.proc(200, 1, ["/usr/bin/claude", "--bg", "--agent", "worker", "-n", "worker-1"],
                  {"AIA_LAUNCHER": self.exe})
        rc, _, err = run("run", "worker-1")
        self.assertEqual(rc, 0, err)
        self.assertTrue(os.path.exists(mark))


class RecipeLauncher(Isolated):
    def start(self, argv, env=None):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"] + argv, env)
        with redirect_stdout(io.StringIO()):
            hooks.session_start({"session_id": SID, "cwd": self.project, "source": "startup"})

    def setUp(self):
        super().setUp()
        self.exe = os.path.join(self.tmp, "wrapper-chosen")
        self.write(self.exe, "#!/bin/sh\nexit 0\n")
        os.chmod(self.exe, stat.S_IRWXU)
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

    def start(self, env=None, argv=None):
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        self.proc(900, 1, ["/usr/bin/claude"] + (argv or ["--agent", "role-a", "-n", "probe"]), env)
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.session_start({"session_id": SID, "cwd": self.project, "source": "startup"})
        return json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"]

    def test_one_line_once_per_session(self):
        first = self.start()
        self.assertIn("role-a runs on claude, its role file says wrapper-x", first)
        self.assertIn("aia recipe set probe launcher", first)
        self.assertNotIn("wrapper-x", self.start())  # the second SessionStart of the session: silent

    def test_a_new_session_id_warns_again(self):
        self.start()
        self.proc(os.getpid(), 900, ["python3", "-m", "aia", "hook", "session-start"])
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.session_start({"session_id": "22222222-0000-0000-0000-000000000000", "cwd": self.project})
        self.assertIn("wrapper-x", out.getvalue())

    def test_silent_when_the_process_runs_the_roles_launcher(self):
        self.assertNotIn("role file says", self.start({"AIA_LAUNCHER": "/opt/bin/wrapper-x"}))

    def test_silent_when_the_person_has_chosen(self):
        self.start()
        os.remove(os.path.join(self.tmp, "state", "restart", "provider-note-%s" % SID))
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "probe")
        exe = os.path.join(self.tmp, "w")
        self.write(exe, "#!/bin/sh\n")
        os.chmod(exe, 0o755)
        self.assertEqual(cli("set", "launcher", "claude")[0], 0)
        self.assertNotIn("role file says", self.start())

    def test_silent_without_a_role_launch_line(self):
        self.write(os.path.join(self.project, ".claude", "agents", "role-b.md"), "---\nname: role-b\n---\nx\n")
        self.assertNotIn("role file says", self.start(argv=["--agent", "role-b", "-n", "probe"]))

    def test_a_failing_note_never_fails_the_hook(self):
        from unittest import mock
        with mock.patch.object(restart.state, "state_dir", side_effect=OSError("disk")):
            text = self.start()
        self.assertIn("work home", text.lower())
        self.assertNotIn("role file says", text)
