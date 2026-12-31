"""compact spec + terminal spec (tmux). Oracle: self-compact.test.sh, self-compact-stop.test.sh."""

from __future__ import annotations

import io
import json
import os
import threading
import time
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import SCREEN_BUSY, SCREEN_EMPTY, SCREEN_NOFRAME, SID, Isolated

from aia import compact, config, hooks, quiet, terminal

FAKE_AIMOST = '''#!/usr/bin/env python3
import json, os, sys
with open(os.path.join(os.environ["AIA_TEST_DIR"], "calls"), "a") as f:
    f.write(json.dumps(["aimost"] + sys.argv[1:]) + "\\n")
'''


def run(fn, *a):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a)
    return rc, out.getvalue(), err.getvalue()


def stop_hook(sid):
    import sys
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps({"session_id": sid, "hook_event_name": "Stop"}))
    try:
        return run(hooks.main, ["stop"])
    finally:
        sys.stdin = old


class Titles(unittest.TestCase):
    def test_title_table(self):
        yes = ["job-queue", "bash -ic cd /x && claude -n job-queue; exec bash", "claude --name job-queue"]
        no = ["bash -ic claude -n job-queue-2; exec bash", "claude -n other", "Pane #3", "build-graph"]
        for t in yes:
            self.assertTrue(terminal.names_pane(t, "job-queue"), t)
        for t in no:
            self.assertFalse(terminal.names_pane(t, "job-queue"), t)

    def test_launcher_pattern_and_resume(self):
        self.assertTrue(terminal.names_pane("my-agent job-queue --x", "job-queue", patterns=["my-agent {name}"]))
        self.assertFalse(terminal.names_pane("my-agent job-queue-2", "job-queue", patterns=["my-agent {name}"]))
        self.assertFalse(terminal.names_pane("my-agent job-queue", "job-queue"))
        self.assertTrue(terminal.names_pane("claude --resume " + SID, "x", sid=SID))
        self.assertFalse(terminal.names_pane("claude --resume " + SID, "x", sid=SID.replace("1", "9")))

    def test_input_of_screen(self):
        self.assertEqual(terminal.input_of_screen(SCREEN_EMPTY), "")
        self.assertEqual(terminal.input_of_screen(SCREEN_BUSY), "please also che")
        self.assertIsNone(terminal.input_of_screen(SCREEN_NOFRAME))

    def test_a_dim_placeholder_in_the_empty_input_is_not_typed_text(self):
        # what Claude Code shows in the input after a model error: `❯` then the hint in dim (first letter reversed)
        hint = ("out\n" + "─" * 40 + "\n" +
                "\x1b[39m❯\xa0\x1b[7mO\x1b[0;2mnce fixed, resend your message\x1b[0m\n" + "─" * 40 + "\n")
        styled_busy = ("out\n" + "─" * 40 + "\n" +
                       "\x1b[39m❯ please also che\x1b[0m\n" + "─" * 40 + "\n")
        colored = ("out\n" + "─" * 40 + "\n" +
                   "\x1b[38;5;2m❯ /exit\x1b[0m\n" + "─" * 40 + "\n")  # a colour code `5;2` is not the dim attribute
        self.assertEqual(terminal.input_of_styled_screen(hint), "")
        self.assertEqual(terminal.input_of_styled_screen(styled_busy), "please also che")
        self.assertEqual(terminal.input_of_styled_screen(colored), "/exit")
        self.assertEqual(terminal.input_of_styled_screen(SCREEN_EMPTY), "")
        self.assertEqual(terminal.input_of_styled_screen(SCREEN_BUSY), "please also che")
        self.assertIsNone(terminal.input_of_styled_screen(SCREEN_NOFRAME))

        class FakeAdapter:
            def __init__(self, styled):
                self.styled = styled

            def screen(self, session, pane):
                return None  # only the styled capture is available, as in tmux

            def screen_styled(self, session, pane):
                return self.styled

        addr = {"adapter": "tmux", "session": "s", "pane": "%1"}
        self.assertTrue(terminal.input_free(FakeAdapter(hint), addr, 1, 0))
        self.assertFalse(terminal.input_free(FakeAdapter(styled_busy), addr, 1, 0))


class TmuxCompact(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["tmux"] = {
            "dev": {"panes": [{"id": "%11", "window": "hash", "title": "hash", "screen": SCREEN_EMPTY}]},
            "other": {"panes": [{"id": "%11", "window": "Tab #1", "title": "Pane #1", "screen": SCREEN_EMPTY}]},
        }
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%11"})

    def typed(self, sess="dev"):
        return self.load_world()["tmux"][sess]["panes"][0].get("typed", [])

    def test_request_finds_the_pane_by_its_id_and_title(self):  # oracle 1
        rc, out, _ = run(compact.request, ["focus here"])
        self.assertEqual(rc, 0, out)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertEqual((req["adapter"], req["session"], req["pane"]), ("tmux", "dev", "%11"))

    def test_stop_of_another_session_types_nothing(self):  # oracle 2
        run(compact.request, ["focus"])
        stop_hook("99999999-2222-3333-4444-555555555555")
        self.assertEqual(self.typed(), [])

    def test_stop_types_compact_then_wake_up_once(self):  # oracle 3, 4
        run(compact.request, ["focus here"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact focus here", "<ENTER>", "/wake-up focus here", "<ENTER>"])
        # live 2026-11-28: with "enter": "chat:newline" a bare Enter left /compact in the input
        self.assertEqual(self.load_world()["tmux"]["dev"]["panes"][0]["keys"], ["submit", "submit"])
        stop_hook(SID)
        self.assertEqual(len(self.typed()), 4)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "compact", SID + ".json")))

    def test_a_focus_starting_with_a_dash_is_typed_literally(self):
        run(compact.request, ["-focus starting with dash"])
        stop_hook(SID)
        self.assertEqual(self.typed()[0], "/compact -focus starting with dash")

    def test_no_wake(self):
        run(compact.request, ["--no-wake", "f"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact f", "<ENTER>"])

    def test_pane_reused_is_not_typed_into(self):  # oracle 5
        run(compact.request, ["focus"])
        self.world = self.load_world()
        self.world["tmux"]["dev"]["panes"] = [{"id": "%11", "window": "htop", "title": "htop", "screen": SCREEN_EMPTY}]
        self.save_world()
        stop_hook(SID)
        self.assertEqual(self.typed(), [])
        self.assertIn("no longer the same", self.log())

    def test_a_pane_listed_by_two_sessions_is_one_pane(self):  # 14.12: a window linked into another session was refused
        self.world["tmux"]["other"]["panes"][0]["title"] = "hash"
        self.save_world()
        rc, out, _ = run(compact.request, ["focus here"])
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "state", "compact", SID + ".json")))

    def test_not_in_multiplexer_gives_manual_line(self):  # oracle 7
        for k in ("TMUX", "TMUX_PANE"):
            os.environ.pop(k)
        rc, out, _ = run(compact.request, ["a\nb\tc"])
        self.assertEqual(rc, 3)
        self.assertEqual(out.strip().splitlines()[-2:], ["/compact a b c", "/wake-up a b c"])

    def test_the_last_focus_is_kept(self):
        # the brief for /wake-up must survive as a file: the summary is not its only carrier
        run(compact.request, ["keep me: home, PRs, alarms"])
        rec = json.load(open(os.path.join(self.tmp, "state", "compact", "last-focus.json"), encoding="utf-8"))
        self.assertEqual(rec["focus"], "keep me: home, PRs, alarms")
        self.assertEqual(rec["sid"], SID)

    def test_unnamed_session_gives_manual_line(self):
        os.unlink(os.path.join(self.tmp, "projects", "p", SID + ".jsonl"))
        rc, out, _ = run(compact.request, ["f"])
        self.assertEqual(rc, 3)

    def test_stale_request_not_executed(self):  # oracle 8
        run(compact.request, ["f"])
        req = os.path.join(self.tmp, "state", "compact", SID + ".json")
        old = time.time() - 2000
        os.utime(req, (old, old))
        stop_hook(SID)
        self.assertEqual(self.typed(), [])
        self.assertTrue(os.path.exists(req + ".stale"))

    def test_busy_input_is_not_typed_over(self):
        self.world["tmux"]["dev"]["panes"][0]["screen"] = SCREEN_BUSY
        self.save_world()
        run(compact.request, ["f"])
        stop_hook(SID)
        self.assertEqual(self.typed(), [])
        self.assertIn("input busy", self.log())

    def test_no_input_frame_is_not_typed_blind(self):
        self.world["tmux"]["dev"]["panes"][0]["screen"] = SCREEN_NOFRAME
        self.save_world()
        run(compact.request, ["f"])
        stop_hook(SID)
        self.assertEqual(self.typed(), [])

    def test_long_focus_is_chunked(self):
        focus = "x" * 300
        run(compact.request, ["--no-wake", focus])
        stop_hook(SID)
        t = self.typed()
        self.assertEqual(t[-1], "<ENTER>")
        self.assertEqual("".join(t[:-1]), "/compact " + focus)
        self.assertTrue(all(len(c) <= 64 for c in t[:-1]))
        self.assertEqual(len(t) - 1, 5)
        writes = [c for c in self.calls("tmux") if "send-keys" in c and "-l" in c]
        self.assertTrue(writes and all(c[c.index("-l") + 1] == "--" for c in writes))  # a chunk starting with "-" is not a flag

    def test_untitled_pane_fallback_only_for_pane_n(self):
        self.world["tmux"] = {"dev": {"panes": [{"id": "%11", "window": "Tab #1", "title": "Pane #1",
                                                 "screen": SCREEN_EMPTY}]}}
        self.save_world()
        rc, _, _ = run(compact.request, ["f"])
        self.assertEqual(rc, 0)
        self.world["tmux"]["dev"]["panes"][0]["title"] = "build-graph"
        self.save_world()
        rc, _, _ = run(compact.request, ["f"])
        self.assertEqual(rc, 3)


class Home(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["tmux"] = {"dev": {"panes": [{"id": "%11", "window": "hash", "title": "hash",
                                                 "screen": SCREEN_EMPTY}]}}
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%11"})
        self.config({"home": {"pin": "temp/agent-state/session-folder-{session_id}"}})
        os.makedirs(os.path.join(self.project, "temp", "agent-state"))
        os.makedirs(os.path.join(self.project, "temp", "billing"))
        with open(os.path.join(self.project, "temp", "agent-state", "session-folder-" + SID), "w") as f:
            f.write("temp/billing\n")
        self.ctx = os.path.join(self.project, "temp", "billing", "context.md")

    def test_missing_context_md_is_code_4(self):
        rc, _, err = run(compact.request, ["f"])
        self.assertEqual(rc, 4)
        self.assertIn("context.md", err)

    def test_stale_context_md_is_code_4(self):
        self.write(self.ctx, "state")
        old = time.time() - 1200
        os.utime(self.ctx, (old, old))
        rc, _, err = run(compact.request, ["f"])
        self.assertEqual(rc, 4)
        self.assertIn("20 min", err)

    def test_fresh_context_md_accepted(self):
        self.write(self.ctx, "state")
        rc, _, _ = run(compact.request, ["f"])
        self.assertEqual(rc, 0)

    def test_no_argument_reads_focus_md_of_the_home(self):
        self.write(self.ctx, "state")
        self.write(os.path.join(self.project, "temp", "billing", "focus.md"),
                   "# Фокус\n\n- **Цель:** проверить go-b\n- **Шаг:** `aia limits --refresh`\n")
        rc, _, err = run(compact.request, [])
        self.assertEqual(rc, 0, err)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertEqual(req["focus"], "# Фокус - **Цель:** проверить go-b - **Шаг:** `aia limits --refresh`")

    def test_an_explicit_argument_wins_over_focus_md(self):
        self.write(self.ctx, "state")
        self.write(os.path.join(self.project, "temp", "billing", "focus.md"), "from file")
        self.assertEqual(run(compact.request, ["from arg"])[0], 0)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertEqual(req["focus"], "from arg")

    def test_no_argument_and_no_focus_md_is_code_2(self):
        self.write(self.ctx, "state")
        rc, _, err = run(compact.request, [])
        self.assertEqual(rc, 2)
        self.assertIn("focus.md", err)


class Background(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "worker-2")
        self.world["agents"] = [{"id": SID[:8], "sessionId": SID, "name": "worker-2", "kind": "background",
                                 "status": "idle", "state": "done", "cwd": self.project}]
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "AIA_FORCE_BG": "1"})
        self.config({"context": {"tiers": [["worker-*", 20, 35, 50]]}})
        # a resume repeats the program the session's own hook recorded (the pid of a background session is the daemon's)
        from aia import config as aia_config, recipe
        recipe.record(aia_config.load(), SID, self.project, None, "background", {})

    def test_background_is_resumed_with_compact_then_wake_up(self):
        os.makedirs(self.pins())
        with open(self.pins(SID), "w") as f:
            f.write("work/x\n")
        os.makedirs(os.path.join(self.project, "work", "x"))
        self.write(os.path.join(self.project, "work", "x", "context.md"), "s")
        rc, out, _ = run(compact.request, ["the focus"])
        self.assertEqual(rc, 0, out)
        stop_hook(SID)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual(len(resumes), 2)
        self.assertEqual(resumes[0][-1], "/compact the focus")
        self.assertEqual(resumes[1][-1], "/wake-up the focus")
        rec = json.load(open(os.path.join(self.tmp, "state", "compact", "last-focus.json"), encoding="utf-8"))
        self.assertEqual(rec["focus"], "the focus")
        self.assertIn("--settings", resumes[0])
        settings = json.loads(resumes[0][resumes[0].index("--settings") + 1])
        self.assertEqual(settings["env"]["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"], "50")
        self.assertIn(["claude", "stop", SID[:8]], self.calls("claude"))
        pins = os.listdir(self.pins())
        self.assertEqual(len(pins), 1)
        self.assertNotEqual(pins[0], SID)  # the pin followed the new id (twice)

    def test_session_settings_go_into_the_resume(self):
        from aia import recipe
        os.makedirs(self.pins())
        self.write(self.pins(SID), "work/x\n")
        os.makedirs(os.path.join(self.project, "work", "x"))
        self.write(os.path.join(self.project, "work", "x", "context.md"), "s")
        recipe.set_settings("worker-2", {"window": 700000, "tiers": [10, 20, 30]})
        self.assertEqual(run(compact.request, ["f"])[0], 0)
        stop_hook(SID)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertTrue(resumes)
        env = json.loads(resumes[0][resumes[0].index("--settings") + 1])["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "700000")
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "10 20 30")

    def test_the_bg_args_are_the_builders(self):
        """compact's resume of a provider session carries the provider's profile merged with the tiers (ONE --settings)."""
        from aia import config as aia_config, launch, recipe
        self.provider("go")
        path = self.launcher("claude-go")
        rec = recipe.read("worker-2")
        recipe._write(dict(rec, launcher=path, user_set=["launcher"]))
        cfg = aia_config.load()
        want = launch.build(cfg, "worker-2", path, bypass=True).args
        run(compact.request, ["f"])
        stop_hook(SID)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertTrue(resumes)
        got = resumes[0][1:]
        self.assertEqual(got.count("--settings"), 1)
        self.assertEqual(got[got.index("--settings") + 1], want[want.index("--settings") + 1])
        self.assertEqual(got.count("--dangerously-skip-permissions"), 1)

    def test_the_bypass_stays_when_the_shell_wrapper_would_add_it(self):
        """compact starts the binary through claude.run, not the shell's wrapper (blind review)."""
        self.config({"restart": {"wrapper_adds": ["--dangerously-skip-permissions"]}})
        run(compact.request, ["f"])
        stop_hook(SID)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertTrue(resumes)
        self.assertIn("--dangerously-skip-permissions", resumes[0])

    def test_no_boundary_no_wake_up(self):
        self.world["compact_writes_boundary"] = False
        self.save_world()
        run(compact.request, ["f"])
        stop_hook(SID)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual([r[-1] for r in resumes], ["/compact f"])
        self.assertIn("no compaction boundary", self.log())

    def test_relaunch_bg_passes_the_provider_claude_dir(self):
        from aia import config as aia_config, recipe
        cdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "go-b", "claude")
        os.makedirs(cdir)
        self.provider("go-b")
        rec = recipe.read("worker-2")
        recipe._write(dict(rec, launcher=self.launcher("claude-go-b"), user_set=["launcher"]))
        compact.relaunch_bg(aia_config.load(), SID, self.project, "worker-2", "/wake-up", lambda m: None)
        calls = self.calls("claude")
        vals = self.env_values("claude")
        idx = max(i for i, c in enumerate(calls) if "--resume" in c)
        self.assertEqual(vals[idx]["CLAUDE_CONFIG_DIR"], cdir)

    def test_relaunch_bg_reconciles_the_files_before_the_resume(self):
        from unittest import mock
        from aia import config as aia_config, session_move
        seen = []
        real = session_move.reconcile

        def spy(cfg, name, launcher, dry, say, **kw):
            seen.append((launcher, kw.get("files"), kw.get("sid")))
            return real(cfg, name, launcher, dry, say, **kw)

        with mock.patch.object(session_move, "reconcile", side_effect=spy):
            compact.relaunch_bg(aia_config.load(), SID, self.project, "worker-2", "/wake-up", lambda m: None)
        self.assertEqual(seen, [("claude", False, SID), ("claude", True, SID)])

    def test_relaunch_bg_with_a_model_puts_it_before_resume(self):
        from aia import config
        new = compact.relaunch_bg(config.load(), SID, self.project, "worker-2", "/wake-up", lambda m: None, model="m-new")
        self.assertTrue(new)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual(len(resumes), 1)
        args = resumes[0]
        self.assertIn("--model", args)
        self.assertEqual(args[args.index("--model") + 1], "m-new")
        self.assertLess(args.index("--model"), args.index("--resume"))


    def _relaunch_with_session_model(self, **kw):
        from aia import config, session_settings
        session_settings.set_value("worker-2", "model", "m-session")
        compact.relaunch_bg(config.load(), SID, self.project, "worker-2", "/wake-up", lambda m: None, **kw)
        return [c for c in self.calls("claude") if "--resume" in c][-1]

    def test_relaunch_bg_uses_the_session_model(self):
        args = self._relaunch_with_session_model()
        self.assertEqual(args.count("--model"), 1)
        self.assertEqual(args[args.index("--model") + 1], "m-session")

    def test_relaunch_bg_carries_the_extras_of_the_recipe(self):
        from aia import config, recipe
        recipe._write({"name": "worker-2", "session_id": SID, "cwd": self.project, "agent": None, "kind": "background",
                       "args": ["--add-dir", "/extra", "--settings", '{"permissions":{"allow":["Bash(ls)"]}}'],
                       "args_observed": True, "env_read": True, "user_set": []})
        logs = []
        compact.relaunch_bg(config.load(), SID, self.project, "worker-2", "/wake-up", logs.append)
        args = [c for c in self.calls("claude") if "--resume" in c][-1:] or [[]]
        args = args[0]
        self.assertTrue(args, logs)
        self.assertEqual(args[args.index("--add-dir") + 1], "/extra")
        self.assertEqual(args.count("--settings"), 1)
        self.assertIn("permissions", args[args.index("--settings") + 1])
        self.assertEqual(args[-2:], [SID, "/wake-up"][-2:])

    def test_relaunch_bg_resume_carries_the_role_of_the_recipe(self):
        """review 2026-12-25: recipe_extras strips `--agent` and the builder does not add it — the resume lost the role."""
        from aia import config, recipe
        recipe._write(dict(recipe.read("worker-2"), agent="worker"))
        self.assertTrue(compact.relaunch_bg(config.load(), SID, self.project, "worker-2", "/wake-up", lambda m: None))
        args = [c for c in self.calls("claude") if "--resume" in c][-1]
        self.assertEqual(args.count("--agent"), 1)
        self.assertEqual(args[args.index("--agent") + 1], "worker")
        self.assertLess(args.index("--agent"), args.index("--resume"))

    def test_relaunch_bg_explicit_model_beats_the_session_one(self):
        args = self._relaunch_with_session_model(model="m-call")
        self.assertEqual(args.count("--model"), 1)
        self.assertEqual(args[args.index("--model") + 1], "m-call")


if __name__ == "__main__":
    unittest.main()


class InheritedEnvironment(Isolated):
    """The environment is inherited by everything started inside a pane; the process tree decides which multiplexer
    a process really runs in, the environment is only a fallback without /proc."""

    BOTH = {"TMUX": "/tmp/t,1,0", "TMUX_PANE": "%5"}

    def tree(self, server_argv):
        self.proc(10, 1, server_argv)
        self.proc(20, 10, ["bash", "-ic", "claude -n probe"])
        self.proc(30, 20, ["/usr/bin/claude", "-n", "probe"], self.BOTH)

    def test_tmux_server_is_tmux(self):
        self.tree(["tmux", "-L", "x", "new-session", "-d"])
        self.assertEqual(terminal.detect(self.BOTH, "", 30), "tmux")

    def test_no_multiplexer_above_despite_environment(self):
        self.tree(["/usr/lib/systemd/systemd", "--user"])
        self.assertEqual(terminal.detect(self.BOTH, "", 30), "")

    def test_without_proc_the_environment_decides(self):
        self.assertEqual(terminal.detect({"TMUX": "/t,1,0", "TMUX_PANE": "%5"}, "", 999), "tmux")

    def test_locate_other_session_by_its_tree(self):
        from aia import config, deliver
        self.tree(["tmux", "-L", "x", "new-session", "-d"])
        self.world["tmux@/tmp/t"] = {"live": {"panes": [{"id": "%5", "window": "probe", "title": "probe",
                                                         "screen": SCREEN_EMPTY}]}}
        self.save_world()
        addr = deliver.locate(config.load(), {"pid": 30, "name": "probe", "sessionId": SID})
        self.assertEqual((addr["adapter"], addr["server"], addr["session"], addr["pane"]),
                         ("tmux", "/tmp/t", "live", "%5"))

    def test_typing_goes_to_the_sessions_own_tmux_server(self):
        """Same live check: the probe ran on `tmux -L aia-live`; the default server has its own %1."""
        self.world["tmux"] = {"main": {"panes": [{"id": "%1", "window": "probe", "title": "probe",
                                                  "screen": SCREEN_EMPTY}]}}
        self.world["tmux@/tmp/tmux-1/aia-live"] = {"live": {"panes": [
            {"id": "%1", "window": "probe", "title": "probe", "screen": SCREEN_EMPTY}]}}
        self.save_world()
        self.named(SID, "probe")
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/aia-live,7,0", "TMUX_PANE": "%1"})
        rc, out, _ = run(compact.request, ["focus"])
        self.assertEqual(rc, 0, out)
        stop_hook(SID)
        w = self.load_world()
        self.assertTrue(w["tmux@/tmp/tmux-1/aia-live"]["live"]["panes"][0].get("typed"))
        self.assertFalse(w["tmux"]["main"]["panes"][0].get("typed"))


class TmuxGroupedSessions(unittest.TestCase):
    """A browser view of a tmux window is a grouped session: it must not make the pane ambiguous (workbench, 14.12)."""

    def test_one_session_per_group_the_oldest(self):
        from aia.terminal.tmux import Tmux

        class Fake(Tmux):
            def run(self, args, timeout=3):
                return "\n".join(["agents\tagents\t100", "view-5\tagents\t300", "view-9\tagents\t200", "solo\t\t150", "x\tother\t50", "y\tother\t60"])

        got = Fake({}).live_sessions()
        self.assertEqual(sorted(got), ["agents", "solo", "x"])


# The real Codex 0.174 TUI: the composer row (and the rows around it) end with a box-drawing border `│`.
CODEX_EMPTY = ("› Ask Codex to do anything                                                  │\n\n"
               "  GPT-6.3-Astra high · ~/work                                              │\n"
               "  ← for agents · ? for shortcuts                                          │\n")
CODEX_TYPED = ("› something typed                                                          │\n\n"
               "  GPT-6.3-Astra high · ~/work                                              │\n")
CODEX_REFUSED = ("› Ask Codex to do anything                                                  │\n\n"
                 "  ■ '/compact' is disabled while a task is in progress.                       │\n"
                 "  GPT-6.3-Astra high · ~/work                                              │\n")
# With the TUI's right sidebar open the composer row carries the sidebar's text after the column divider `│`.
CODEX_SIDEBAR_EMPTY = ("› Ask Codex to do anything                                                  │ • Отдельно согласовать сбор метрик\n"
                       "                                                                            │   и старые цели\n"
                       "  GPT-6.3-Astra high · Context 63% used · 258K window                      │\n"
                       "  ← for agents · ? for shortcuts                                          │ ^x s focus sidebar\n")
CODEX_SIDEBAR_TYPED = ("› something typed                                                          │ • Отдельно согласовать сбор метрик\n"
                       "  GPT-6.3-Astra high · Context 63% used · 258K window                      │\n")


def codex_stop(sid, turn_id="t1"):
    import sys
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps({"session_id": sid, "turn_id": turn_id,
                                        "hook_event_name": "Stop", "cwd": ""}))
    try:
        return run(hooks.main, ["stop"])
    finally:
        sys.stdin = old


class CodexCompact(Isolated):
    """A Codex role: request by AIMOST_ROLE and the session map, the Stop hook (turn_id payload) types /compact in
    Codex's composer (the bare `/compact` picked from the slash popup with Ctrl+Enter as a key event: a trailing focus
    would be sent as an ordinary user message), waits for the `{"type":"compacted"}` event in its rollout, then types
    the wake-up skill mention."""

    def setUp(self):
        super().setUp()
        self._saved = {k: os.environ.get(k) for k in ("AIA_CODEX_CONFIG", "AIMOST_ROLE", "CODEX_HOME")}
        os.environ.pop("CODEX_HOME", None)
        os.environ["AIA_CODEX_CONFIG"] = os.path.join(self.tmp, "codex-config.toml")
        self.write(os.environ["AIA_CODEX_CONFIG"], '[tui.keymap.composer]\nsubmit = ["enter"]\n')
        os.environ["AIMOST_ROLE"] = "infra"
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "infra"\nadapter = "codex"\nrelaunch = "on"\n'
                   'args = ["-C", "%s"]\n' % self.project)
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"infra": SID}))
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "12", "20")
        os.makedirs(d, exist_ok=True)
        self.roll = os.path.join(d, "rollout-2026-12-20T10-00-00-%s.jsonl" % SID)
        self.write(self.roll, '{"type":"event_msg","payload":{"type":"task_started"}}\n')
        # the pane title is Codex's thread title; the role is known by the window name (as on the real pane)
        self.world["tmux"] = {"dev": {"panes": [
            {"id": "%11", "window": "infra", "title": "thread title", "screen": CODEX_EMPTY}]}}
        self.save_world()
        os.environ.update({"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%11"})
        self.config({"compact": {"codex_compact_timeout": 0.5, "poll": 0.02}}, user=True)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def typed(self):
        return self.load_world()["tmux"]["dev"]["panes"][0].get("typed", [])

    def keys(self):
        return self.load_world()["tmux"]["dev"]["panes"][0].get("keys", [])

    def append_compacted(self, after=0.02):
        def add():
            deadline = time.time() + 2  # wait until /compact was typed, then append the compaction event
            while time.time() < deadline:
                try:
                    if self.load_world()["tmux"]["dev"]["panes"][0].get("typed"):
                        break
                except (OSError, ValueError, KeyError, IndexError):
                    pass
                time.sleep(0.01)
            time.sleep(after)
            with open(self.roll, "ab") as f:
                f.write(b'{"type":"compacted","payload":{"message":""}}\n')
        t = threading.Thread(target=add)
        t.start()
        return t

    def request(self, *args):
        return run(compact.request, list(args))

    def test_request_and_stop_hook_type_compact_then_wake_skill(self):
        rc, out, err = self.request("focus here")
        self.assertEqual(rc, 0, out + err)
        reqp = os.path.join(self.tmp, "state", "compact", SID + ".json")
        req = json.loads(self.read(reqp))
        self.assertEqual((req["harness"], req["adapter"], req["session"], req["pane"]),
                         ("codex", "tmux", "dev", "%11"))
        t = self.append_compacted()
        codex_stop(SID)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter",
                                        "$ai-most-agents:wake-up focus here", "<ENTER>"])
        self.assertEqual(self.keys(), ["enter"])
        self.assertFalse(os.path.exists(reqp))

    def test_the_composer_submit_follows_the_codex_keymap(self):
        self.write(os.environ["AIA_CODEX_CONFIG"], '[tui.keymap.composer]\nsubmit = ["ctrl-enter"]\n')
        self.assertEqual(self.request("focus")[0], 0)
        t = self.append_compacted()
        codex_stop(SID)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter",
                                        "$ai-most-agents:wake-up focus", "\x1b[13;5u"])
        self.assertEqual(self.keys(), [])

    def test_busy_codex_composer_is_not_typed_over(self):
        self.world["tmux"]["dev"]["panes"][0]["screen"] = CODEX_TYPED
        self.save_world()
        self.assertEqual(self.request("focus")[0], 0)
        codex_stop(SID)
        self.assertEqual(self.typed(), [])
        self.assertIn("codex input busy", self.log())

    def test_compact_refused_while_a_task_is_in_progress_goes_back_to_busy(self):
        self.assertEqual(self.request("focus")[0], 0)

        def refuse():
            deadline = time.time() + 2  # wait until /compact was typed, then the TUI shows its refusal
            while time.time() < deadline:
                try:
                    if self.load_world()["tmux"]["dev"]["panes"][0].get("typed"):
                        break
                except (OSError, ValueError, KeyError, IndexError):
                    pass
                time.sleep(0.01)
            time.sleep(0.02)
            self.load_world()
            self.world["tmux"]["dev"]["panes"][0]["screen"] = CODEX_REFUSED
            self.save_world()
        t = threading.Thread(target=refuse)
        t.start()
        codex_stop(SID)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter"])
        self.assertIn("codex refused /compact", self.log())
        reqp = os.path.join(self.tmp, "state", "compact", SID + ".json")
        self.assertFalse(os.path.exists(reqp))
        self.assertTrue(os.path.exists(reqp + ".busy"))

    def test_an_old_refusal_in_the_scrollback_is_not_this_refusal(self):
        # /compact went through after an earlier refusal is still on the screen: the compaction event comes and the
        # wake-up is typed, the request is not sent back to .busy
        self.world["tmux"]["dev"]["panes"][0]["screen"] = CODEX_REFUSED
        self.save_world()
        self.assertEqual(self.request("focus")[0], 0)
        t = self.append_compacted()
        codex_stop(SID)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter",
                                        "$ai-most-agents:wake-up focus", "<ENTER>"])
        self.assertNotIn("codex refused /compact", self.log())

    def test_without_a_compaction_event_the_wake_up_is_not_typed(self):
        self.config({"compact": {"codex_compact_timeout": 0.08}}, user=True)
        self.assertEqual(self.request("f")[0], 0)
        codex_stop(SID)
        self.assertEqual(self.typed(), ["/compact", "C-Enter"])
        self.assertIn("compacted event not seen", self.log())

    def append_lines(self, lines, after=0.02):
        """Append rollout records once /compact was typed (the real Codex writes its turn events as it runs)."""
        def add():
            deadline = time.time() + 2
            while time.time() < deadline:
                try:
                    if self.load_world()["tmux"]["dev"]["panes"][0].get("typed"):
                        break
                except (OSError, ValueError, KeyError, IndexError):
                    pass
                time.sleep(0.01)
            time.sleep(after)
            with open(self.roll, "ab") as f:
                for o in lines:
                    f.write((json.dumps(o) + "\n").encode())
        t = threading.Thread(target=add)
        t.start()
        return t

    def test_an_interrupted_compaction_turn_goes_back_to_busy_at_once(self):
        """A person stops the compaction turn (`turn_aborted`): the lock is released and the request is retried,
        not held for the whole codex_compact_timeout."""
        self.config({"compact": {"codex_compact_timeout": 30}}, user=True)
        self.assertEqual(self.request("f")[0], 0)
        t = self.append_lines([{"type": "event_msg", "payload": {"type": "task_started"}},
                               {"type": "event_msg", "payload": {"type": "turn_aborted", "reason": "interrupted"}}])
        t0 = time.time()
        codex_stop(SID)
        self.assertLess(time.time() - t0, 5)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter"])
        self.assertIn("compaction turn was interrupted", self.log())
        reqp = os.path.join(self.tmp, "state", "compact", SID + ".json")
        self.assertTrue(os.path.exists(reqp + ".busy"))
        self.assertFalse(os.path.exists(reqp + ".fired"))

    def test_a_compaction_turn_ended_without_the_event_goes_back_to_busy(self):
        self.config({"compact": {"codex_compact_timeout": 30}}, user=True)
        self.assertEqual(self.request("f")[0], 0)
        t = self.append_lines([{"type": "event_msg", "payload": {"type": "task_started"}},
                               {"type": "event_msg", "payload": {"type": "task_complete"}}])
        t0 = time.time()
        codex_stop(SID)
        self.assertLess(time.time() - t0, 5)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter"])
        self.assertIn("ended without a compaction event", self.log())
        reqp = os.path.join(self.tmp, "state", "compact", SID + ".json")
        self.assertTrue(os.path.exists(reqp + ".busy"))

    def test_an_old_task_complete_before_the_compaction_turn_does_not_end_the_wait(self):
        """A `task_complete` of the previous turn landing after the offset (a flush race) is not the compaction's end."""
        self.config({"compact": {"codex_compact_timeout": 30}}, user=True)
        self.assertEqual(self.request("f")[0], 0)
        t = self.append_lines([{"type": "event_msg", "payload": {"type": "task_complete"}},
                               {"type": "event_msg", "payload": {"type": "task_started"}},
                               {"type": "compacted", "payload": {"message": ""}}])
        codex_stop(SID)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter", "$ai-most-agents:wake-up f", "<ENTER>"])

    def test_mentions_of_the_event_name_in_tool_output_do_not_count(self):
        """A tool output that merely says `context_compacted` is not Codex's compaction event."""
        self.config({"compact": {"codex_compact_timeout": 0.15}}, user=True)
        self.assertEqual(self.request("f")[0], 0)

        def add():
            deadline = time.time() + 2
            while time.time() < deadline:
                try:
                    if self.load_world()["tmux"]["dev"]["panes"][0].get("typed"):
                        break
                except (OSError, ValueError, KeyError, IndexError):
                    pass
                time.sleep(0.01)
            with open(self.roll, "ab") as f:
                f.write(b'{"type":"event_msg","payload":{"type":"item_completed",'
                        b'"text":"context_compacted"}}\n')
        t = threading.Thread(target=add)
        t.start()
        codex_stop(SID)
        t.join(1)
        self.assertEqual(self.typed(), ["/compact", "C-Enter"])
        self.assertIn("compacted event not seen", self.log())

    def test_no_wake_types_only_compact(self):
        self.assertEqual(self.request("--no-wake", "f")[0], 0)
        codex_stop(SID)
        self.assertEqual(self.typed(), ["/compact", "C-Enter"])


class CodexScreen(unittest.TestCase):
    def test_codex_composer_detection(self):
        self.assertEqual(terminal.codex_input_of_screen(CODEX_EMPTY), "")
        self.assertEqual(terminal.codex_input_of_screen(CODEX_TYPED), "something typed")
        self.assertIsNone(terminal.codex_input_of_screen("Session status\n  Model: gpt\n"))

    def test_a_sidebar_to_the_right_of_the_composer_does_not_make_a_free_input_busy(self):
        self.assertEqual(terminal.codex_input_of_screen(CODEX_SIDEBAR_EMPTY), "")
        self.assertEqual(terminal.codex_input_of_screen(CODEX_SIDEBAR_TYPED), "something typed")


class ClearTmux(Isolated):
    """Action clear: /clear instead of /compact, wait for the new session id, then /wake-up."""

    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["tmux"] = {"dev": {"panes": [{"id": "%11", "window": "hash", "title": "hash",
                                                 "screen": SCREEN_EMPTY}]}}
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%11"})
        self.config({"compact": {"clear_timeout": 2, "poll": 0.01}})

    def typed(self):
        return self.load_world()["tmux"]["dev"]["panes"][0].get("typed", [])

    def test_clear_request_types_clear_waits_for_new_id_then_wake_up(self):
        rc, out, _ = run(compact.clear_main, ["request", "focus here"])
        self.assertEqual(rc, 0, out)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertEqual(req.get("action"), "clear")
        new = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

        def bump():  # the SessionStart:clear hook re-records the recipe with the new id
            time.sleep(0.15)
            self.write(os.path.join(self.tmp, "data", "recipes", "hash.json"),
                       json.dumps({"name": "hash", "session_id": new, "cwd": self.project, "args": [],
                                   "args_observed": True}))

        th = threading.Thread(target=bump)
        th.start()
        stop_hook(SID)
        th.join()
        self.assertEqual(self.typed(), ["/clear", "<ENTER>", "/wake-up focus here", "<ENTER>"])
        self.assertIn("new session id " + new, self.log())

    def test_the_config_action_clear_makes_a_plain_request_clear(self):
        self.config({"compact": {"action": "clear"}})
        rc, out, _ = run(compact.request, ["focus"])
        self.assertEqual(rc, 0, out)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertEqual(req.get("action"), "clear")

    def test_default_request_stays_compact(self):
        rc, _, _ = run(compact.request, ["focus"])
        self.assertEqual(rc, 0)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertNotIn("action", req)

    def test_no_new_id_means_no_wake_up(self):
        self.config({"compact": {"clear_timeout": 0.2}})
        run(compact.clear_main, ["request", "focus"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/clear", "<ENTER>"])


class ClearBackground(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "worker-2")
        self.world["agents"] = [{"id": SID[:8], "sessionId": SID, "name": "worker-2", "kind": "background",
                                 "status": "idle", "state": "done", "cwd": self.project}]
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "AIA_FORCE_BG": "1"})
        from aia import config as aia_config, recipe
        recipe.record(aia_config.load(), SID, self.project, None, "background", {})
        self.config({"compact": {"action": "clear", "poll": 0.01}})

    def test_background_clear_starts_a_fresh_session_without_resume(self):
        os.makedirs(self.pins())
        self.write(self.pins(SID), "work/x\n")
        os.makedirs(os.path.join(self.project, "work", "x"))
        self.write(os.path.join(self.project, "work", "x", "context.md"), "s")
        rc, out, _ = run(compact.request, ["the focus"])
        self.assertEqual(rc, 0, out)
        stop_hook(SID)
        cl = self.calls("claude")
        self.assertFalse(any("--resume" in c for c in cl))
        fresh = [c for c in cl if "--bg" in c]
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0][-1], "/wake-up the focus")
        self.assertIn(["claude", "stop", SID[:8]], cl)
        pins = os.listdir(self.pins())
        self.assertEqual(len(pins), 1)
        self.assertNotEqual(pins[0], SID)

    def test_background_clear_starts_the_fresh_session_with_its_role(self):
        """review 2026-12-25: /self-clear of a background session started the new one without `--agent` (no role)."""
        from aia import recipe
        recipe._write(dict(recipe.read("worker-2"), agent="worker"))
        os.makedirs(os.path.join(self.project, "work", "x"), exist_ok=True)
        self.write(os.path.join(self.project, "work", "x", "context.md"), "s")
        os.makedirs(self.pins(), exist_ok=True)
        self.write(self.pins(SID), "work/x\n")
        rc, out, _ = run(compact.request, ["the focus"])
        self.assertEqual(rc, 0, out)
        stop_hook(SID)
        fresh = [c for c in self.calls("claude") if "--bg" in c]
        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0].count("--agent"), 1)
        self.assertEqual(fresh[0][fresh[0].index("--agent") + 1], "worker")
        self.assertEqual(fresh[0][-1], "/wake-up the focus")


class ClearSessionStart(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        os.makedirs(self.pins())
        self.write(self.pins(SID), "work/home\n")
        self.write(os.path.join(self.tmp, "data", "recipes", "hash.json"),
                   json.dumps({"name": "hash", "session_id": SID, "cwd": self.project, "args": [],
                               "args_observed": True, "env_read": True, "launcher": "claude"}))

    def test_session_start_on_clear_moves_the_home_pin_and_rerecords_the_recipe(self):
        new = "abcabcab-1111-2222-3333-444444444444"
        self.named(new, "hash")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            hooks.session_start({"session_id": new, "source": "clear", "cwd": self.project})
        self.assertTrue(os.path.exists(self.pins(new)))
        self.assertFalse(os.path.exists(self.pins(SID)))
        self.assertIn("Work home", out.getvalue())
        rec = json.loads(self.read(os.path.join(self.tmp, "data", "recipes", "hash.json")))
        self.assertEqual(rec["session_id"], new)


class ClearSettings(unittest.TestCase):
    def test_remind_text_says_self_clear_in_clear_action(self):
        from aia import idle as aia_idle
        self.assertIn("/self-clear", aia_idle.remind_text("x", 50, "12:00", 0, "clear"))
        self.assertIn("/self-compact", aia_idle.remind_text("x", 50, "12:00", 0))

    def test_ping_action_setting_accepts_only_compact_or_clear(self):
        from aia import session_settings
        s = {}
        session_settings._apply(s, "ping.action", "clear")
        self.assertEqual(s, {"ping": {"action": "clear"}})
        self.assertEqual(session_settings.ping_in(s).get("action"), "clear")
        with self.assertRaises(ValueError):
            session_settings._apply({}, "ping.action", "wipe")


class BusyRetry(Isolated):
    """A request whose /compact met a busy input line (`<sid>.json.busy`) is retried by the idle pass, and told to the
    limit-notify role when it expires."""

    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["tmux"] = {
            "dev": {"panes": [{"id": "%11", "window": "hash", "title": "hash", "screen": SCREEN_BUSY}]},
        }
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%11"})
        self.cfg = config.load()
        self.row = {"name": "hash", "status": "idle", "sessionId": SID, "kind": "interactive"}

    def busy_path(self):
        return os.path.join(self.tmp, "state", "compact", SID + ".json.busy")

    def typed(self):
        return self.load_world()["tmux"]["dev"]["panes"][0].get("typed", [])

    def free(self):
        self.world["tmux"]["dev"]["panes"][0]["screen"] = SCREEN_EMPTY
        self.save_world()

    def test_a_busy_input_keeps_the_request_for_the_idle_pass(self):
        rc, out, _ = run(compact.request, ["focus here"])
        self.assertEqual(rc, 0, out)
        stop_hook(SID)
        self.assertEqual(self.typed(), [])
        self.assertTrue(os.path.exists(self.busy_path()))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "compact", SID + ".json")))

    def prompt_hook(self, text):
        import sys
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": text}))
        try:
            return run(hooks.main, ["prompt"])
        finally:
            sys.stdin = old

    def file_busy(self):
        run(compact.request, ["focus here"])
        stop_hook(SID)
        with open(self.busy_path(), encoding="utf-8") as f:
            req = json.load(f)
        req["at"] = time.time() - 100  # filed a while ago
        with open(self.busy_path(), "w", encoding="utf-8") as f:
            json.dump(req, f)

    def test_a_person_who_wrote_after_the_request_supersedes_it_and_the_session_is_nudged(self):
        # 26.12: filed at 00:38 while the person typed, retried at 00:43 in the middle of the conversation
        path = os.path.join(self.tmp, "aimost")
        self.write(path, FAKE_AIMOST)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        self.file_busy()
        self.prompt_hook("let us talk about something else")
        self.free()
        cfg = config.load()
        cfg["limits"]["notify_role"] = "owner"
        n = compact.retry_busy(cfg, [self.row])
        self.assertEqual(n, 1)
        self.assertEqual(self.typed(), [])
        self.assertTrue(os.path.exists(self.busy_path()[:-len(".busy")] + ".superseded"))
        self.assertFalse(os.path.exists(self.busy_path()))
        calls = self.calls("aimost")
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0][1:4], ["inbox", "put", "hash"])
        self.assertIn("/self-compact", calls[0][4])

    def test_a_busy_request_with_no_later_prompt_is_typed_as_before(self):
        self.file_busy()
        self.free()
        n = compact.retry_busy(self.cfg, [self.row])
        self.assertEqual(n, 1)
        self.assertEqual(self.typed(), ["/compact focus here", "<ENTER>", "/wake-up focus here", "<ENTER>"])

    def test_the_commands_aia_types_itself_are_not_a_person_prompt(self):
        self.file_busy()
        self.prompt_hook("/wake-up focus here")
        self.free()
        compact.retry_busy(self.cfg, [self.row])
        self.assertEqual(self.typed()[:1], ["/compact focus here"])

    def test_the_idle_pass_retries_and_types_once_the_input_is_free(self):
        run(compact.request, ["focus here"])
        stop_hook(SID)
        self.free()
        n = compact.retry_busy(self.cfg, [self.row])
        self.assertEqual(n, 1)
        self.assertEqual(self.typed(), ["/compact focus here", "<ENTER>", "/wake-up focus here", "<ENTER>"])
        self.assertFalse(os.path.exists(self.busy_path()))
        self.assertIn("trying again", self.log())

    def test_a_request_still_busy_stays_for_the_next_pass(self):
        run(compact.request, ["f"])
        stop_hook(SID)
        n = compact.retry_busy(self.cfg, [self.row])
        self.assertEqual(n, 1)  # tried again; the input was busy once more
        self.assertTrue(os.path.exists(self.busy_path()))
        self.assertEqual(self.typed(), [])

    def test_a_running_turn_is_not_typed_into(self):
        run(compact.request, ["f"])
        stop_hook(SID)
        self.free()
        before = len(self.calls("tmux"))
        n = compact.retry_busy(self.cfg, [dict(self.row, status="busy")])
        self.assertEqual(n, 0)
        self.assertEqual(len(self.calls("tmux")), before)
        self.assertTrue(os.path.exists(self.busy_path()))

    def test_dry_run_types_nothing(self):
        run(compact.request, ["f"])
        stop_hook(SID)
        self.free()
        before = len(self.calls("tmux"))
        n, out, _ = run(compact.retry_busy, self.cfg, [self.row], True)
        self.assertEqual(n, 1)
        self.assertIn("would type /compact again", out)
        self.assertEqual(len(self.calls("tmux")), before)
        self.assertTrue(os.path.exists(self.busy_path()))

    def test_a_new_request_supersedes_the_busy_one(self):
        run(compact.request, ["first"])
        stop_hook(SID)
        self.assertTrue(os.path.exists(self.busy_path()))
        run(compact.request, ["second"])
        self.assertFalse(os.path.exists(self.busy_path()))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "state", "compact", SID + ".json")))

    def test_an_expired_busy_request_is_told_to_the_notify_role(self):
        path = os.path.join(self.tmp, "aimost")
        self.write(path, FAKE_AIMOST)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        run(compact.request, ["f"])
        stop_hook(SID)
        old = time.time() - 1000
        os.utime(self.busy_path(), (old, old))
        cfg = config.load()
        cfg["limits"]["notify_role"] = "owner"
        n = compact.retry_busy(cfg, [])
        self.assertEqual(n, 1)
        self.assertTrue(os.path.exists(self.busy_path()[:-len(".busy")] + ".expired"))
        self.assertFalse(os.path.exists(self.busy_path()))
        calls = self.calls("aimost")
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0][1:4], ["inbox", "put", "owner"])
        self.assertIn("hash", calls[0][4])
        self.assertIn("/self-compact", calls[0][4])
        self.assertIn("expired", self.log())

    def test_a_typing_run_that_raises_puts_the_request_back_to_busy(self):
        run(compact.request, ["f"])
        with mock.patch.object(terminal, "still_same", side_effect=RuntimeError("boom")):
            stop_hook(SID)
        self.assertTrue(os.path.exists(self.busy_path()))
        self.assertFalse(os.path.exists(self.busy_path()[:-len(".busy")] + ".fired"))
        self.assertIn("boom", self.log())

    def test_an_orphaned_fired_request_expires_and_is_told_to_the_notify_role(self):
        path = os.path.join(self.tmp, "aimost")
        self.write(path, FAKE_AIMOST)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        run(compact.request, ["f"])
        fired = self.busy_path()[:-len(".busy")] + ".fired"
        os.replace(self.busy_path()[:-len(".busy")], fired)
        old = time.time() - 1000
        os.utime(fired, (old, old))
        cfg = config.load()
        cfg["limits"]["notify_role"] = "owner"
        n = compact.retry_busy(cfg, [])
        self.assertEqual(n, 1)
        self.assertFalse(os.path.exists(fired))
        self.assertTrue(os.path.exists(self.busy_path()[:-len(".busy")] + ".expired"))
        calls = self.calls("aimost")
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("hash", calls[0][4])

    def test_an_old_fired_request_whose_typing_run_still_holds_the_lock_is_left_alone(self):
        # 26.12: a retry typed /compact at 00:43 and waited for the compaction; at 00:53 the old mtime made the request
        # look orphaned, it expired and the notify role got a false "compaction did not start"
        import test_locks_typing as tl
        run(compact.request, ["f"])
        fired = self.busy_path()[:-len(".busy")] + ".fired"
        os.replace(self.busy_path()[:-len(".busy")], fired)
        old = time.time() - 1000
        os.utime(fired, (old, old))
        with open(fired, encoding="utf-8") as f:
            title = json.load(f)["title"]
        p = tl.hold_lock("session-" + title)
        try:
            self.assertEqual(compact.retry_busy(self.cfg, []), 0)
        finally:
            tl.release(p)
        self.assertTrue(os.path.exists(fired))
        self.assertFalse(os.path.exists(self.busy_path()[:-len(".busy")] + ".expired"))

    def test_a_young_fired_request_is_left_alone(self):
        run(compact.request, ["f"])
        fired = self.busy_path()[:-len(".busy")] + ".fired"
        os.replace(self.busy_path()[:-len(".busy")], fired)
        self.assertEqual(compact.retry_busy(self.cfg, [self.row]), 0)
        self.assertTrue(os.path.exists(fired))

    def quiet_path(self):
        return os.path.join(self.tmp, "state", "quiet", SID + ".json")

    def test_the_quiet_window_opens_on_retry_and_closes_on_a_person_prompt(self):
        self.file_busy()
        self.assertFalse(os.path.exists(self.quiet_path()), "the busy input closed the window")
        self.free()
        self.assertEqual(compact.retry_busy(self.cfg, [self.row]), 1)
        self.assertTrue(os.path.exists(self.quiet_path()), "the typed /wake-up waits in the input while compaction runs")
        self.prompt_hook("let us talk")
        self.assertFalse(os.path.exists(self.quiet_path()))

    def test_an_expired_request_closes_the_window(self):
        self.file_busy()
        old = time.time() - 1000
        os.utime(self.busy_path(), (old, old))
        quiet.open_window(SID, "hash")
        cfg = config.load()
        cfg["limits"]["notify_role"] = ""
        self.assertEqual(compact.retry_busy(cfg, [self.row]), 1)
        self.assertFalse(os.path.exists(self.quiet_path()))

    def test_a_superseded_request_closes_the_window(self):
        self.file_busy()
        quiet.open_window(SID, "hash")
        os.makedirs(os.path.join(self.tmp, "state", "prompt"), exist_ok=True)
        with open(os.path.join(self.tmp, "state", "prompt", SID), "w") as f:
            f.write("%f\n" % (time.time() + 10))
        self.assertEqual(compact.retry_busy(self.cfg, [self.row]), 1)
        self.assertFalse(os.path.exists(self.quiet_path()))


class QuietWindow(Isolated):
    """compact spec, quiet: while a session compacts itself the bridge (ai-most) hands it no messages; the marker
    opens in `compact.request` and closes when the typing is done — on an interactive /compact the typed /wake-up
    waits in the input while the compaction runs, so the window lives until the session's own start after the
    compaction (or its next prompt but /compact and /clear)."""

    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["tmux"] = {
            "dev": {"panes": [{"id": "%11", "window": "hash", "title": "hash", "screen": SCREEN_EMPTY}]},
        }
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%11"})

    def marker(self):
        return os.path.join(self.tmp, "state", "quiet", SID + ".json")

    def typed(self):
        return self.load_world()["tmux"]["dev"]["panes"][0].get("typed", [])

    def prompt_hook(self, text):
        import sys
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": SID, "prompt": text, "cwd": self.project}))
        try:
            return run(hooks.main, ["prompt"])
        finally:
            sys.stdin = old

    def session_start(self, source):
        out = io.StringIO()
        with redirect_stdout(out):
            hooks.session_start({"session_id": SID, "source": source, "cwd": self.project})

    def test_a_request_opens_the_window_named_after_the_session(self):
        run(compact.request, ["focus here"])
        self.assertTrue(os.path.exists(self.marker()))
        m = json.loads(self.read(self.marker()))
        self.assertEqual((m["sid"], m["title"], m["action"]), (SID, "hash", "compact"))

    def test_interactive_compact_keeps_the_window_until_the_compaction_ends(self):
        run(compact.request, ["focus here"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact focus here", "<ENTER>", "/wake-up focus here", "<ENTER>"])
        self.assertTrue(os.path.exists(self.marker()), "the typed /wake-up waits while compaction runs")
        self.prompt_hook("/compact focus here")
        self.assertTrue(os.path.exists(self.marker()), "the typed commands keep the window")
        self.prompt_hook("/clear")
        self.assertTrue(os.path.exists(self.marker()))
        self.prompt_hook("/wake-up focus here")
        self.assertFalse(os.path.exists(self.marker()))

    def test_the_session_start_after_the_compaction_closes_the_window(self):
        run(compact.request, ["focus here"])
        stop_hook(SID)
        self.session_start("compact")
        self.assertFalse(os.path.exists(self.marker()))

    def test_a_plain_resume_start_keeps_the_window(self):
        run(compact.request, ["focus here"])
        stop_hook(SID)
        self.session_start("resume")
        self.assertTrue(os.path.exists(self.marker()))

    def test_no_wake_closes_the_window_when_typed(self):
        run(compact.request, ["--no-wake", "focus here"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact focus here", "<ENTER>"])
        self.assertFalse(os.path.exists(self.marker()), "nothing waits in the input")

    def test_a_stale_request_closes_the_window(self):
        run(compact.request, ["f"])
        req = os.path.join(self.tmp, "state", "compact", SID + ".json")
        old = time.time() - 2000
        os.utime(req, (old, old))
        stop_hook(SID)
        self.assertTrue(os.path.exists(req + ".stale"))
        self.assertFalse(os.path.exists(self.marker()))

    def test_a_busy_input_closes_the_window(self):
        self.world["tmux"]["dev"]["panes"][0]["screen"] = SCREEN_BUSY
        self.save_world()
        run(compact.request, ["f"])
        self.assertTrue(os.path.exists(self.marker()))
        stop_hook(SID)
        self.assertFalse(os.path.exists(self.marker()))

    def test_the_window_follows_clear_and_closes_by_title(self):
        quiet.open_window(SID, "hash", "clear")
        quiet.carry(SID, "NEW-SID")
        self.assertFalse(os.path.exists(self.marker()))
        new = os.path.join(self.tmp, "state", "quiet", "NEW-SID.json")
        self.assertTrue(os.path.exists(new))
        quiet.close(title="hash")
        self.assertFalse(os.path.exists(new))
        quiet.open_window("A", "hash")
        rapid = os.path.join(self.tmp, "state", "quiet", "B.json")
        with open(rapid, "w") as f:
            json.dump({"sid": "B", "title": "other", "at": time.time()}, f)
        quiet.close(title="hash")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "quiet", "A.json")))
        self.assertTrue(os.path.exists(rapid), "another session's window stays")

    def test_a_marker_older_than_the_term_is_pruned(self):
        t0 = time.time()
        os.environ["AIA_NOW"] = str(t0)
        quiet.open_window("OLD", "hash")
        old = os.path.join(self.tmp, "state", "quiet", "OLD.json")
        self.assertTrue(os.path.exists(old))
        os.environ["AIA_NOW"] = str(t0 + quiet.TTL + 60)
        quiet.open_window("NEW", "hash")
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "state", "quiet", "NEW.json")))
        os.environ.pop("AIA_NOW", None)

    def test_the_marker_never_breaks_the_engine(self):
        blocker = os.path.join(self.tmp, "blocker")
        self.write(blocker, "a file where the directory would be")
        os.environ["AIA_STATE_DIR"] = os.path.join(blocker, "sub")
        quiet.open_window(SID, "hash")  # must not raise
        self.assertFalse(quiet.is_open(SID))
        quiet.close(sid=SID, title="hash")
        quiet.carry("a", "b")
