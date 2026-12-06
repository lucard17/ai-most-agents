"""compact spec + terminal spec (zellij, tmux). Oracle: self-compact.test.sh, self-compact-stop.test.sh."""

from __future__ import annotations

import io
import json
import os
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import SCREEN_BUSY, SCREEN_EMPTY, SCREEN_NOFRAME, SID, Isolated

from aia import compact, hooks, terminal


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


class ZellijCompact(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["zellij"] = {
            "dev": {"panes": [{"id": 11, "title": "hash", "tab_name": "hash"}], "screens": {"11": SCREEN_EMPTY}},
            "other": {"panes": [{"id": 11, "title": "Pane #1", "tab_name": "Tab #1"}], "screens": {"11": SCREEN_EMPTY}},
        }
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "ZELLIJ": "0", "ZELLIJ_PANE_ID": "11",
                           "ZELLIJ_SESSION_NAME": "renamed-away"})

    def typed(self, sess="dev", pane="11"):
        return self.load_world()["zellij"][sess].get("typed", {}).get(pane, [])

    def test_request_finds_pane_despite_stale_session_name(self):  # oracle 1
        rc, out, _ = run(compact.request, ["focus here"])
        self.assertEqual(rc, 0, out)
        req = json.loads(self.read(os.path.join(self.tmp, "state", "compact", SID + ".json")))
        self.assertEqual((req["adapter"], req["session"], req["pane"]), ("zellij", "dev", "11"))

    def test_stop_of_another_session_types_nothing(self):  # oracle 2
        run(compact.request, ["focus"])
        stop_hook("99999999-2222-3333-4444-555555555555")
        self.assertEqual(self.typed(), [])

    def test_stop_types_compact_then_wake_up_once(self):  # oracle 3, 4
        run(compact.request, ["focus here"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact focus here", "<ENTER>", "/wake-up focus here", "<ENTER>"])
        # live 2026-11-28: with "enter": "chat:newline" a bare Enter left /compact in the input
        self.assertEqual(self.load_world()["zellij"]["dev"]["keys"]["11"], ["submit", "submit"])
        stop_hook(SID)
        self.assertEqual(len(self.typed()), 4)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "compact", SID + ".json")))

    def test_no_wake(self):
        run(compact.request, ["--no-wake", "f"])
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact f", "<ENTER>"])

    def test_pane_reused_is_not_typed_into(self):  # oracle 5
        run(compact.request, ["focus"])
        self.world = self.load_world()
        self.world["zellij"]["dev"]["panes"] = [{"id": 11, "title": "htop", "tab_name": "htop"}]
        self.save_world()
        stop_hook(SID)
        self.assertEqual(self.typed(), [])
        self.assertIn("no longer the same", self.log())

    def test_ambiguous_pane_gives_manual_line(self):  # oracle 7
        self.world["zellij"]["other"]["panes"][0]["title"] = "hash"
        self.save_world()
        rc, out, _ = run(compact.request, ["focus here"])
        self.assertEqual(rc, 3)
        self.assertEqual(out.strip().splitlines()[-2:], ["/compact focus here", "/wake-up focus here"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "compact", SID + ".json")))

    def test_not_in_multiplexer_gives_manual_line(self):  # oracle 7
        for k in ("ZELLIJ", "ZELLIJ_PANE_ID", "ZELLIJ_SESSION_NAME"):
            os.environ.pop(k)
        rc, out, _ = run(compact.request, ["a\nb\tc"])
        self.assertEqual(rc, 3)
        self.assertEqual(out.strip().splitlines()[-2:], ["/compact a b c", "/wake-up a b c"])

    def test_the_last_focus_is_kept(self):
        # the brief for /wake-up must survive as a file: the summary is not its only carrier (l17 02.12)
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
        self.world["zellij"]["dev"]["screens"]["11"] = SCREEN_BUSY
        self.save_world()
        run(compact.request, ["f"])
        stop_hook(SID)
        self.assertEqual(self.typed(), [])
        self.assertIn("input busy", self.log())

    def test_no_input_frame_is_not_typed_blind(self):
        self.world["zellij"]["dev"]["screens"]["11"] = SCREEN_NOFRAME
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
        writes = [c for c in self.calls("zellij") if "write-chars" in c]
        self.assertTrue(writes and all(c[-2] == "--" for c in writes))  # a chunk starting with "-" is not a flag

    def test_untitled_pane_fallback_only_for_pane_n(self):
        self.world["zellij"] = {"dev": {"panes": [{"id": 11, "title": "Pane #1", "tab_name": "Tab #1"}],
                                       "screens": {"11": SCREEN_EMPTY}}}
        self.save_world()
        os.environ["ZELLIJ_SESSION_NAME"] = "dev"
        rc, _, _ = run(compact.request, ["f"])
        self.assertEqual(rc, 0)
        self.world["zellij"]["dev"]["panes"][0]["title"] = "build-graph"
        self.save_world()
        rc, _, _ = run(compact.request, ["f"])
        self.assertEqual(rc, 3)


class Home(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["zellij"] = {"dev": {"panes": [{"id": 11, "title": "hash"}], "screens": {"11": SCREEN_EMPTY}}}
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "ZELLIJ": "0", "ZELLIJ_PANE_ID": "11"})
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


class TmuxCompact(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "hash")
        self.world["tmux"] = {"work": {"panes": [{"id": "%5", "window": "hash", "title": "hash",
                                                  "screen": SCREEN_EMPTY}]}}
        self.save_world()
        os.environ.update({"CLAUDE_CODE_SESSION_ID": SID, "TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%5"})

    def typed(self):
        return self.load_world()["tmux"]["work"]["panes"][0].get("typed", [])

    def test_tmux_types_compact_and_wake_up(self):
        rc, out, _ = run(compact.request, ["-focus starting with dash"])
        self.assertEqual(rc, 0, out)
        stop_hook(SID)
        self.assertEqual(self.typed(), ["/compact -focus starting with dash", "<ENTER>", "/wake-up -focus starting with dash", "<ENTER>"])
        self.assertEqual(self.load_world()["tmux"]["work"]["panes"][0]["keys"], ["submit", "submit"])
        literal = [c for c in self.calls("tmux") if "send-keys" in c and "-l" in c]
        self.assertTrue(all(c[c.index("-l") + 1] == "--" for c in literal))

    def test_tmux_busy_input(self):
        self.world["tmux"]["work"]["panes"][0]["screen"] = SCREEN_BUSY
        self.save_world()
        run(compact.request, ["f"])
        stop_hook(SID)
        self.assertEqual(self.typed(), [])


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

    def test_no_boundary_no_wake_up(self):
        self.world["compact_writes_boundary"] = False
        self.save_world()
        run(compact.request, ["f"])
        stop_hook(SID)
        resumes = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual([r[-1] for r in resumes], ["/compact f"])
        self.assertIn("no compaction boundary", self.log())


if __name__ == "__main__":
    unittest.main()


class InheritedEnvironment(Isolated):
    """2026-11-28 live incident: a tmux server started from a zellij pane passes ZELLIJ_PANE_ID to everything inside
    it; a request filed in tmux was typed into the zellij pane of the session that had started that tmux."""

    BOTH = {"ZELLIJ": "0", "ZELLIJ_PANE_ID": "2", "ZELLIJ_SESSION_NAME": "outer", "TMUX": "/tmp/t,1,0",
            "TMUX_PANE": "%5"}

    def tree(self, server_argv):
        self.proc(10, 1, server_argv)
        self.proc(20, 10, ["bash", "-ic", "claude -n probe"])
        self.proc(30, 20, ["/usr/bin/claude", "-n", "probe"], self.BOTH)

    def test_tmux_inside_zellij_is_tmux(self):
        self.tree(["tmux", "-L", "x", "new-session", "-d"])
        self.assertEqual(terminal.detect(self.BOTH, "", 30), "tmux")

    def test_zellij_server_is_zellij(self):
        self.tree(["/home/u/.local/bin/zellij", "--server", "/run/zellij/sock"])
        self.assertEqual(terminal.detect(self.BOTH, "", 30), "zellij")

    def test_no_multiplexer_above_despite_environment(self):
        self.tree(["/usr/lib/systemd/systemd", "--user"])
        self.assertEqual(terminal.detect(self.BOTH, "", 30), "")

    def test_without_proc_the_environment_decides(self):
        self.assertEqual(terminal.detect({"TMUX": "/t,1,0", "TMUX_PANE": "%5"}, "", 999), "tmux")

    def test_locate_other_session_by_its_tree(self):
        from aia import config, deliver
        self.tree(["tmux", "-L", "x", "new-session", "-d"])
        self.world["zellij"] = {"outer": {"panes": [{"id": 2, "title": "Pane #1", "tab_name": "mine"}],
                                          "screens": {"2": SCREEN_EMPTY}}}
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
