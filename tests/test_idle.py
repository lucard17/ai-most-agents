"""idle spec. Oracle: agents-compact.test.sh (fake claude, inbox, tmux, /proc and transcripts)."""

from __future__ import annotations

import datetime
import io
import json
import os
import sys
import textwrap
import time
from contextlib import redirect_stderr, redirect_stdout

from helpers import SCREEN_BUSY, SCREEN_EMPTY, Isolated

from aia import idle

NOW = 2000000000
FAKE_AIMOST = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    T = os.environ["AIA_TEST_DIR"]
    with open(os.path.join(T, "calls"), "a") as f:
        f.write(json.dumps(["aimost"] + sys.argv[1:]) + "\\n")
    w = os.path.join(T, "world.json")
    sys.exit(json.load(open(w)).get("aimost_rc", 0) if os.path.exists(w) else 0)
''')


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = idle.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def sid(n: int) -> str:
    return "%08x-0000-0000-0000-%012x" % (0xa0000000 + n, n)


class Base(Isolated):
    def setUp(self):
        super().setUp()
        # hermetic: no real `aimost` from the user's PATH
        self._path = os.environ.get("PATH")
        os.environ["PATH"] = os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"])
        os.environ.pop("AIA_AIMOST", None)
        os.environ["AIA_NOW"] = str(NOW)
        self.roles = os.path.join(self.tmp, "roles")
        os.makedirs(self.roles)
        self.config({"tab": {"agent_dirs": [self.roles]}}, user=True)
        self.world["tmux"] = {"zs1": {"panes": [{"id": "%5", "window": "fz", "title": "fz", "screen": SCREEN_EMPTY}]}}
        self.save_world()

    def tearDown(self):
        if self._path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = self._path
        os.environ.pop("AIA_AIMOST", None)
        super().tearDown()

    # fixtures
    def tr(self, s: str, tokens: int, ago: int, kind: str = "1h", model: str = "claude-sonnet-5"):
        at = datetime.datetime.fromtimestamp(NOW - ago, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        key = "ephemeral_5m_input_tokens" if kind == "5m" else "ephemeral_1h_input_tokens"
        path = os.path.join(self.tmp, "projects", "p", s + ".jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"timestamp": at, "message": {"model": model, "usage": {
                "input_tokens": 2, "cache_read_input_tokens": tokens - 12, "cache_creation_input_tokens": 10,
                "cache_creation": {key: 10}}}}) + "\n")

    def agents(self, *rows):
        self.load_world()
        self.world["agents"] = list(rows)
        self.save_world()

    @staticmethod
    def i(name, status, s, pid=None):
        r = {"kind": "interactive", "name": name, "status": status, "sessionId": s}
        if pid:
            r["pid"] = pid
        return r

    @staticmethod
    def bg(name, status, st, s):
        return {"kind": "background", "name": name, "status": status, "state": st, "sessionId": s, "id": s[:8]}

    def recipe_for(self, name, s):
        """The recipe the session's own SessionStart hook wrote: a resume repeats it (the pid of a bg session is the daemon's)."""
        from aia import recipe
        recipe._write({"name": name, "session_id": s, "cwd": self.tmp, "agent": None, "kind": "background", "args": [],
                       "user_set": [], "env_read": True})

    def with_aimost(self):
        path = os.path.join(self.tmp, "aimost")
        with open(path, "w") as f:
            f.write(FAKE_AIMOST)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path

    def pane_proc(self, pid=100, role="ops", name="fz"):
        self.proc(1, 0, ["tmux", "-L", "x", "new-session", "-d"])  # the pane's multiplexer, by the process tree
        self.proc(pid, 1, ["claude", "--agent", role, "-n", name],
                  {"TMUX": "/tmp/tmux-1/default,1,0", "TMUX_PANE": "%5"})

    def role(self, name, mode):
        self.write(os.path.join(self.roles, name + ".md"), "---\nname: %s\nidle-compact: %s\n---\nbody\n" % (name, mode))

    def reset_calls(self):
        p = os.path.join(self.tmp, "calls")
        if os.path.exists(p):
            os.unlink(p)

    def acted(self) -> list:
        """Calls that reach a session: inbox, typing, resume."""
        out = []
        for c in self.calls():
            if c[0] == "aimost" or (c[0] == "tmux" and "send-keys" in c) or (
                    c[0] == "claude" and "--resume" in c):
                out.append(c)
        return out

    def typed(self, sess="zs1"):
        return self.load_world()["tmux"][sess]["panes"][0].get("typed", [])

    def done(self) -> dict:
        p = os.path.join(self.tmp, "state", "idle", "done.json")
        return json.loads(self.read(p)) if os.path.exists(p) else {}


class Remind(Base):
    def setUp(self):
        super().setUp()
        self.with_aimost()

    def test_remind_by_default_then_once_per_answer(self):  # oracle 1
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("a1", "idle", sid(1)))
        rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertIn("a1: remind", out)
        calls = self.acted()
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0][:4], ["aimost", "inbox", "put", "a1"])
        text = calls[0][4]
        exp = time.strftime("%H:%M", time.localtime(NOW + 300))
        for part in ("context 75 %", "expires at " + exp, "/self-compact", "step boundary", "aia idle set a1 off"):
            self.assertIn(part, text)
        self.assertIn("remind a1 via aimost", self.log("idle"))
        # same answer again — silence
        self.reset_calls()
        run("once")
        self.assertEqual(self.acted(), [])
        # a new answer, the same size — silence: nothing to gain by compacting what has not grown
        self.tr(sid(1), 150000, 3290)
        run("once")
        self.assertEqual(self.acted(), [])
        # a new answer, 50k bigger, again in the window — reminded again
        self.tr(sid(1), 200000, 3280)
        run("once")
        self.assertEqual(len(self.acted()), 1)

    def test_a_compacted_session_at_its_baseline_is_left_alone(self):  # 15.12: pings every hour at 10 %
        self.tr(sid(1), 600000, 100, "5m")  # 60 % of the 1M window, over its 50 % default threshold
        self.agents(self.i("a1", "idle", sid(1)))
        run("once")
        self.assertEqual(len(self.acted()), 1)
        self.reset_calls()
        self.tr(sid(1), 500000, 90, "5m")      # compacted: back at the 500k baseline, at the threshold
        run("once")
        self.assertEqual(self.acted(), [], "the baseline is not worth a ping")
        self.tr(sid(1), 540000, 80, "5m")      # +40k past the floor: still not
        run("once")
        self.assertEqual(self.acted(), [])
        self.tr(sid(1), 550000, 70, "5m")      # +50k: asked again
        run("once")
        self.assertEqual(len(self.acted()), 1)

    def test_early_small_five_minute_expired_untouched(self):  # oracle 2; spec "early, small, expired — under threshold"
        self.config({"idle": {"compact_tokens": 0}}, user=True)  # the oracle predates the token trigger
        cases = [(150000, 1800, "1h", "early"), (120000, 3300, "1h", "small"), (150000, 100, "5m", "5-minute cache"),
                 (150000, 3700, "1h", "expired")]
        for n, (tokens, ago, kind, why) in enumerate(cases, 2):
            self.tr(sid(n), tokens, ago, kind)
            self.agents(self.i("x%d" % n, "idle", sid(n)))
            self.reset_calls()
            run("once")
            self.assertEqual(self.acted(), [], why)
        self.assertEqual(self.log("idle"), "", "sessions outside the window are not logged")
        self.assertEqual(self.done(), {})

    def test_lead_boundary(self):
        self.config({"idle": {"compact_tokens": 0}}, user=True)  # the lead edge alone; oracle 2
        self.tr(sid(2), 150000, 3000)  # expires in exactly 600 s
        self.agents(self.i("edge", "idle", sid(2)))
        run("once")
        self.assertEqual(len(self.acted()), 1)
        self.tr(sid(3), 150000, 2999)  # 601 s
        self.agents(self.i("early", "idle", sid(3)))
        self.reset_calls()
        run("once")
        self.assertEqual(self.acted(), [])

    def test_pct_boundary(self):
        self.tr(sid(2), 140000, 3300)  # exactly 70 %
        self.agents(self.i("p70", "idle", sid(2)))
        run("once")
        self.assertEqual(len(self.acted()), 1)
        self.tr(sid(3), 139999, 3300)
        self.agents(self.i("p69", "idle", sid(3)))
        self.reset_calls()
        run("once")
        self.assertEqual(self.acted(), [])

    def test_opus_window_is_1m(self):  # oracle 3
        self.tr(sid(6), 300000, 3300, model="claude-opus-5")
        self.agents(self.i("x6", "idle", sid(6)))
        run("once")
        self.assertEqual(self.acted(), [])
        self.tr(sid(7), 750000, 3300, model="claude-opus-5")
        self.agents(self.i("x7", "idle", sid(7)))
        _, out, _ = run("once")
        self.assertIn("x7: remind", out)

    def test_over_200k_means_1m_window_and_override(self):
        self.tr(sid(6), 300000, 3300)  # sonnet over 200k → 1M window → 30 %
        self.agents(self.i("x6", "idle", sid(6)))
        run("once")
        self.assertEqual(self.acted(), [])
        self.config({"context": {"windows": [["*", 400000]]}})
        run("once")  # 75 % of 400k
        self.assertEqual(len(self.acted()), 1)

    def test_busy_logged_waiting_untouched(self):  # oracle 4
        self.tr(sid(7), 150000, 3300)
        self.agents(self.i("b7", "busy", sid(7)))
        run("once")
        self.assertEqual(self.acted(), [])
        self.assertIn("skip b7: busy (busy)", self.log("idle"))
        self.assertEqual(self.done(), {}, "busy is retried on the next pass")
        self.agents(self.i("w7", "waiting", sid(7)))
        run("once")
        self.assertEqual(self.acted(), [])
        self.agents(self.i("b7", "idle", sid(7)))
        run("once")
        self.assertEqual(len(self.acted()), 1, "busy earlier — reminded once idle")

    def test_mark_off_and_role_default(self):  # oracle 5
        self.tr(sid(8), 150000, 3300)
        self.agents(self.i("o8", "idle", sid(8)))
        self.assertEqual(run("set", "o8", "off")[0], 0)
        run("once")
        self.assertEqual(self.acted(), [])
        self.role("quiet-role", "off")
        self.proc(200, 1, ["claude", "--agent", "quiet-role", "-n", "rd"])
        self.tr(sid(9), 150000, 3300)
        self.agents(self.i("rd", "idle", sid(9), pid=200))
        run("once")
        self.assertEqual(self.acted(), [], "role idle-compact: off")
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^rd +off +\(role quiet-role\) +75 %")

    def test_mark_beats_role(self):  # spec "mark beats role"; oracle 5
        self.role("worker", "off")
        self.tr(sid(9), 150000, 3300)
        self.agents(self.i("worker", "idle", sid(9)))
        run("once")
        self.assertEqual(self.acted(), [])
        run("set", "worker", "remind")
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^worker +remind +\(mark\)")
        run("once")
        self.assertEqual(self.acted()[0][:4], ["aimost", "inbox", "put", "worker"])
        run("unset", "worker")
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^worker +off +\(role worker\)")

    def test_role_by_session_name_and_copy_suffix(self):
        self.role("reviewer", "off")
        self.tr(sid(9), 150000, 3300)
        self.agents(self.i("reviewer-2", "idle", sid(9)))
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^reviewer-2 +off +\(role reviewer\)")
        run("once")
        self.assertEqual(self.acted(), [])

    def test_frontmatter_only(self):
        self.write(os.path.join(self.roles, "worker.md"), "---\nname: worker\n---\nidle-compact: off\n")
        self.tr(sid(9), 150000, 3300)
        self.agents(self.i("worker", "idle", sid(9)))
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^worker +remind +\(default\)")

    def test_marks_survive_runtime_dir_and_live_in_persistent_state(self):
        rt = os.path.join(self.tmp, "runtime")
        os.makedirs(rt)
        os.environ.pop("AIA_STATE_DIR")
        os.environ["XDG_RUNTIME_DIR"] = rt
        old = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.tmp, "xdgstate")
        try:
            run("set", "w", "force")
            self.assertTrue(os.path.isfile(os.path.join(self.tmp, "xdgstate", "ai-most-agents", "idle",
                                                        "marks.json")))
            self.assertFalse(os.path.exists(os.path.join(rt, "ai-most-agents", "idle")))
        finally:
            if old is None:
                os.environ.pop("XDG_STATE_HOME", None)
            else:
                os.environ["XDG_STATE_HOME"] = old

    def test_background_force_is_remind(self):  # spec "force for a background session"; oracle 7
        self.pane_proc(name="bg")  # even with a pane-like environment nothing is typed
        self.world["tmux"]["zs1"]["panes"][0]["title"] = "bg"
        self.save_world()
        self.tr(sid(11), 150000, 3300)
        self.agents(dict(self.bg("bg", "idle", "done", sid(11)), pid=100))
        run("set", "bg", "force")
        _, out, _ = run("once")
        self.assertIn("bg: remind", out)
        self.assertEqual(self.acted()[0][:4], ["aimost", "inbox", "put", "bg"])
        self.assertEqual(self.typed(), [])

    def test_background_working_untouched(self):  # oracle 7
        self.tr(sid(12), 150000, 3300)
        self.agents(self.bg("bw", "busy", "working", sid(12)))
        run("once")
        self.assertEqual(self.acted(), [])
        self.assertIn("skip bw: background not done", self.log("idle"))

    def test_usage(self):  # oracle 8
        self.assertEqual(run("set", "x", "bad")[0], 2)
        self.assertEqual(run("set", "x")[0], 2)
        self.assertEqual(run("unset")[0], 2)
        self.assertEqual(run("bogus")[0], 2)

    def test_dry_run_writes_nothing(self):  # spec "dry run"; oracle 8
        self.tr(sid(1), 150000, 3300)
        self.tr(sid(7), 150000, 3300)
        self.agents(self.i("a1", "idle", sid(1)), self.i("b7", "busy", sid(7)))
        rc, out, _ = run("once", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("a1: remind (context 75 %", out)
        self.assertEqual(self.acted(), [])
        self.assertEqual(self.done(), {})
        self.assertEqual(self.log("idle"), "")


class Threshold(Base):
    """The token trigger and `check` — the same pass, threshold from CLI or config (spec "token threshold")."""

    def setUp(self):
        super().setUp()
        self.with_aimost()

    def test_boundary_is_the_threshold(self):  # spec "the threshold boundary is the threshold"
        self.tr(sid(1), 100000, 100, "5m")  # outside the cache window, 5-minute kind
        self.agents(self.i("at", "idle", sid(1)))
        rc, out, _ = run("once")
        self.assertEqual(rc, 0)
        self.assertIn("at: remind", out)
        text = self.acted()[0][4]
        self.assertIn("100k tokens in context, over the idle threshold", text)
        self.assertIn("remind at via aimost (context 50 %, 100k tokens over the threshold)", self.log("idle"))
        self.reset_calls()
        self.tr(sid(2), 99999, 100, "5m")
        self.agents(self.i("below", "idle", sid(2)))
        run("once")
        self.assertEqual(self.acted(), [], "one token below the threshold stays untouched")

    def test_default_threshold_is_half_of_the_window(self):
        self.config({"context": {"windows": [["claude-big", 1000000]]}}, user=True)
        self.tr(sid(11), 300000, 100, "5m", model="claude-big")  # 30 % of 1M
        self.agents(self.i("big-low", "idle", sid(11)))
        run("once")
        self.assertEqual(self.acted(), [], "30 % of 1M is under the default 50 % token threshold")
        self.tr(sid(12), 500000, 100, "5m", model="claude-big")  # 50 % of 1M
        self.agents(self.i("big-at", "idle", sid(12)))
        self.reset_calls()
        run("once")
        self.assertEqual(len(self.acted()), 1, "500k of 1M is the default 50 % threshold")

    def test_far_or_expired_cache_still_acts(self):  # spec "big and idle acts regardless of the cache window"
        for n, (tokens, ago, kind) in enumerate([(150000, 1800, "1h"), (150000, 3700, "1h"), (150000, 100, "5m")], 3):
            self.tr(sid(n), tokens, ago, kind)
            self.agents(self.i("x%d" % n, "idle", sid(n)))
            self.reset_calls()
            run("once")
            self.assertEqual(len(self.acted()), 1, "ago %d kind %s" % (ago, kind))

    def test_in_window_below_pct_untouched_even_over_threshold(self):  # the % rule alone decides inside
        self.tr(sid(3), 130000, 3300)  # 65 % of 200k (over the 100k threshold), inside the lead window
        self.agents(self.i("p60", "idle", sid(3)))
        for cmd in ("once", "check"):
            self.reset_calls()
            rc, _, _ = run(cmd)
            self.assertEqual(rc, 0)
            self.assertEqual(self.acted(), [], cmd)

    def test_zero_disables_the_threshold(self):
        self.config({"idle": {"compact_tokens": 0}}, user=True)
        self.tr(sid(3), 150000, 100, "5m")
        self.agents(self.i("z", "idle", sid(3)))
        run("once")
        self.assertEqual(self.acted(), [], "threshold 0 — the cache window alone")
        rc, _, err = run("check")
        self.assertEqual(rc, 2, "no threshold configured and none given")
        self.assertIn("no threshold", err)
        self.assertEqual(run("check", "--tokens", "0")[0], 0, "--tokens 0 — the cache window alone")

    def test_check_cli_threshold_overrides_the_config(self):
        self.tr(sid(3), 150000, 100, "5m")
        self.agents(self.i("c", "idle", sid(3)))
        rc, _, _ = run("check", "--tokens", "200000")
        self.assertEqual(rc, 0, "below the CLI threshold")
        self.assertEqual(self.acted(), [])
        rc, out, _ = run("check", "--tokens", "150000")
        self.assertEqual(rc, 10, "crossed — exit 10 for the timer")
        self.assertIn("c: remind", out)

    def test_check_dry_run_reports_without_touching(self):  # spec "dry run answers without touching"
        self.tr(sid(3), 150000, 100, "5m")
        self.agents(self.i("d", "idle", sid(3)))
        rc, out, _ = run("check", "--dry-run")
        self.assertEqual(rc, 10)
        self.assertIn("d: remind (context 75 %, 150k tokens over the threshold)", out)
        self.assertEqual(self.acted(), [])
        self.assertEqual(self.done(), {})
        self.assertEqual(self.log("idle"), "")

    def test_once_and_check_share_once_per_answer(self):  # spec "share the once-per-answer memory"
        self.tr(sid(3), 150000, 100, "5m")
        self.agents(self.i("s", "idle", sid(3)))
        self.assertEqual(run("once")[0], 0)
        self.assertEqual(len(self.acted()), 1)
        self.reset_calls()
        self.assertEqual(run("check")[0], 0, "the same answer was already handled")
        self.assertEqual(self.acted(), [])
        self.tr(sid(3), 200000, 90, "5m")  # a new answer, 50k bigger
        self.assertEqual(run("check")[0], 10)
        self.assertEqual(len(self.acted()), 1)

    def test_check_background_done(self):
        os.environ.pop("AIA_AIMOST")  # the resume delivery of NoBridge, but through check
        self.tr(sid(3), 150000, 100, "5m")
        self.agents(self.bg("b", "idle", "done", sid(3)))
        self.recipe_for("b", sid(3))
        rc, out, _ = run("check")
        self.assertEqual(rc, 10)
        self.assertIn("b: remind", out)
        res = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual(len(res), 1)
        self.assertIn("150k tokens", res[0][-1])

    def test_mark_off_means_off_under_the_threshold(self):  # spec "mark and role off still mean off"
        self.tr(sid(3), 150000, 100, "5m")
        self.agents(self.i("o", "idle", sid(3)))
        run("set", "o", "off")
        self.assertEqual(run("check")[0], 0)
        self.assertEqual(self.acted(), [])

    def test_no_transcript_invisible(self):
        self.agents(self.i("ghost", "idle", sid(3)))
        rc, out, _ = run("check")
        self.assertEqual(rc, 0)
        self.assertEqual(self.acted(), [])
        _, out, _ = run("ls")  # a session the pass cannot see is marked ?, not silent
        self.assertRegex(out, r"(?m)^ghost +remind +\(default\) +\? %")

    def test_check_usage_errors(self):
        for bad in (["--tokens"], ["--tokens", "x"], ["--tokens", "-5"], ["--tokens", "12k"], ["--tokens", "200000", "x"],
                    ["--bogus"]):
            self.assertEqual(run("check", *bad)[0], 2, bad)


class NoBridge(Base):
    def test_remind_typed_into_pane(self):  # spec "no bridge, tmux"
        self.pane_proc()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10), pid=100))
        _, out, _ = run("once")
        self.assertIn("fz: remind", out)
        t = self.typed()
        self.assertEqual(t[-1], "<ENTER>")
        text = "".join(x for x in t if x != "<ENTER>")
        self.assertIn("/self-compact", text)
        self.assertEqual(t.count("<ENTER>"), 1)
        self.assertIn("remind fz via pane", self.log("idle"))

    def test_bridge_failure_falls_back_to_pane(self):
        self.with_aimost()
        self.world["aimost_rc"] = 1
        self.save_world()
        self.pane_proc()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10), pid=100))
        run("once")
        self.assertIn("remind fz via pane", self.log("idle"))

    def test_nowhere_logged_not_retried(self):
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("a1", "idle", sid(1)))  # no pid → no pane, no bridge
        run("once")
        self.assertIn("remind a1: nowhere to deliver", self.log("idle"))
        n = len(self.log("idle").splitlines())
        run("once")
        self.assertEqual(len(self.log("idle").splitlines()), n, "not retried for this answer")

    def test_background_remind_via_resume(self):
        self.tr(sid(11), 150000, 3300)
        self.agents(self.bg("bg", "idle", "done", sid(11)))
        self.recipe_for("bg", sid(11))
        run("once")
        res = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual(len(res), 1, self.calls("claude"))
        self.assertEqual(res[0][res[0].index("--resume") + 1], sid(11))
        self.assertIn("/self-compact", res[0][-1])
        self.assertIn("remind bg via resume", self.log("idle"))

    def test_a_refused_background_wake_is_retried_not_lost(self):
        # no recipe → the resume is refused (the daemon's pid says nothing about the session); the reminder must not be
        # marked done, or the message is lost silently
        self.tr(sid(11), 150000, 3300)
        self.agents(self.bg("bg", "idle", "done", sid(11)))
        run("once")
        self.assertFalse([c for c in self.calls("claude") if "--resume" in c])
        self.assertIn("retried at every tick", self.log("idle"))
        rc, _, _ = run("check", "--tokens", "100000")  # a retry is not an action: the timer's exit code says "nothing acted"
        self.assertEqual(rc, 0)
        run("once")
        run("once")  # tried at every tick, told once per answer
        self.assertEqual(self.log("idle").count("retried at every tick"), 1)
        self.assertNotIn("not retried", self.log("idle"))
        rc, out, _ = run("ls")  # told to the person: the line stays until the recipe answers
        self.assertIn("! bg: not resumed", out)
        self.assertIn("aia recipe set bg launcher", out)
        self.recipe_for("bg", sid(11))
        self.assertNotIn("! bg", run("ls")[1])
        run("once")
        res = [c for c in self.calls("claude") if "--resume" in c]
        self.assertEqual(len(res), 1)
        run("once")
        self.assertEqual(len([c for c in self.calls("claude") if "--resume" in c]), 1, "done once delivered")

    def test_force_types_compact_then_wake_up(self):  # oracle 6
        self.pane_proc()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10), pid=100))
        run("set", "fz", "force")
        _, out, _ = run("once")
        self.assertIn("fz: force", out)
        t = self.typed()
        lines = "".join(t).split("<ENTER>")
        self.assertTrue(lines[0].startswith("/compact Idle compaction"), lines)
        self.assertEqual(lines[1], "/wake-up")
        self.assertIn("force fz: /compact typed", self.log("idle"))

    def test_force_busy_input_falls_back_to_remind(self):
        self.with_aimost()
        self.world["tmux"]["zs1"]["panes"][0]["screen"] = SCREEN_BUSY
        self.save_world()
        self.pane_proc()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10), pid=100))
        run("set", "fz", "force")
        _, out, _ = run("once")
        self.assertIn("fz: remind", out)
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.acted()[0][:4], ["aimost", "inbox", "put", "fz"])
        self.assertIn("force fz: no pane or busy input — remind", self.log("idle"))

    def test_force_without_pane_is_remind(self):
        self.with_aimost()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10)))
        run("set", "fz", "force")
        _, out, _ = run("once")
        self.assertIn("fz: remind", out)
        self.assertEqual(self.acted()[0][:2], ["aimost", "inbox"])

    def test_dry_run_force_types_nothing(self):
        self.pane_proc()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10), pid=100))
        run("set", "fz", "force")
        _, out, _ = run("once", "--dry-run")
        self.assertIn("fz: force (context 75 %", out)
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.done(), {})


class FreshnessGate(Base):
    """`aia idle` force/clear types only over a fresh work home (the rule of `aia compact request`, exit 4)."""

    def setUp(self):
        super().setUp()
        self.with_aimost()
        self.pane_proc()
        self.tr(sid(10), 150000, 3300)
        self.agents(self.i("fz", "idle", sid(10), pid=100))
        run("set", "fz", "force")
        self.home = os.path.join(self.tmp, "fz-home")
        self.write(os.path.join(self.home, "context.md"), "state\n")
        self.write(self.pins(sid(10)), self.home + "\n")

    def age(self, seconds):
        p = os.path.join(self.home, "context.md")
        os.utime(p, (NOW - seconds, NOW - seconds))

    def test_a_stale_context_is_not_typed_over_but_reminded(self):
        self.age(3600)
        _, out, _ = run("once")
        self.assertIn("fz: remind", out)
        self.assertEqual(self.typed(), [])
        self.assertEqual(self.acted()[0][:4], ["aimost", "inbox", "put", "fz"])
        self.assertIn("force fz: ", self.log("idle"))
        self.assertIn("not updated for 60 min", self.log("idle"))

    def test_a_missing_context_is_not_typed_over_either(self):
        os.remove(os.path.join(self.home, "context.md"))
        _, out, _ = run("once")
        self.assertIn("fz: remind", out)
        self.assertEqual(self.typed(), [])

    def test_a_fresh_context_is_typed_over(self):
        self.age(60)
        _, out, _ = run("once")
        self.assertIn("fz: force", out)
        self.assertTrue("".join(self.typed()).startswith("/compact"))

    def test_the_clear_action_is_gated_too(self):
        self.age(3600)
        self.config({"compact": {"action": "clear"}}, user=True)
        run("once")
        self.assertEqual(self.typed(), [])
        self.assertIn("not updated for 60 min", self.log("idle"))


class RegistryIterated(Base):
    """Idle rows come from every harness of the registry that has the `idle` capability."""

    def test_a_fake_harness_appears_in_the_idle_rows(self):
        from unittest import mock
        from aia import config, harness

        class Fake(harness.Harness):
            name = "fake"
            caps = frozenset({"idle"})

            def idle_rows(self, cfg):
                return [{"name": "fk", "sessionId": "s-fake", "harness": "fake", "status": "idle"}]

        with mock.patch.dict(harness.REGISTRY, {"fake": Fake()}):
            self.assertIn("fk", [r["name"] for r in idle._rows(config.load())])
        self.assertNotIn("fk", [r["name"] for r in idle._rows(config.load())])


class SessionSettings(Base):
    """Per-session ping options and mode in the recipe: what the session set wins over config, marks and CLI."""

    def setUp(self):
        super().setUp()
        self.with_aimost()

    def settings_for(self, name, s, settings):
        from aia import recipe
        recipe._write({"name": name, "session_id": s, "cwd": self.tmp, "agent": None, "kind": "interactive",
                       "args": [], "user_set": [], "settings": settings})

    def last_file(self):
        return os.path.join(self.tmp, "state", "idle", "last.json")

    def test_session_mode_off_beats_mark_and_role(self):
        self.role("ops", "force")
        self.settings_for("ops", sid(1), {"ping": {"mode": "off"}})
        self.write(os.path.join(self.tmp, "state", "idle", "marks.json"), json.dumps({"ops": "force"}))
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("ops", "idle", sid(1)))
        _, out, _ = run("once")
        self.assertEqual(self.acted(), [])
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^ops +off +\(session\)")

    def test_session_mode_beats_a_mark_even_when_not_off(self):
        # the recipe's ping.mode wins over a mark and the role whatever the mode is (not only `off`)
        self.role("ops", "off")
        self.settings_for("ops", sid(1), {"ping": {"mode": "remind"}})
        self.write(os.path.join(self.tmp, "state", "idle", "marks.json"), json.dumps({"ops": "off"}))
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("ops", "idle", sid(1)))
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^ops +remind +\(session\)")
        run("once")
        self.assertEqual(self.acted()[0][:4], ["aimost", "inbox", "put", "ops"])

    def test_idle_set_and_unset_change_the_recipe_ping_mode(self):
        from aia import session_settings
        self.settings_for("r", sid(1), {"ping": {"pct": 60}})
        self.agents(self.i("r", "idle", sid(1)))
        self.write(os.path.join(self.tmp, "state", "idle", "marks.json"), json.dumps({"r": "force"}))
        self.assertEqual(run("set", "r", "off")[0], 0)
        self.assertEqual(session_settings.of("r")["ping"], {"pct": 60, "mode": "off"})
        self.assertEqual(idle._load("marks.json"), {})
        self.assertEqual(run("unset", "r")[0], 0)
        self.assertNotIn("mode", session_settings.of("r").get("ping", {}))
        self.assertEqual(idle._load("marks.json"), {})
        _, out, _ = run("ls")
        self.assertRegex(out, r"(?m)^r +remind +\(default\)")

    def test_session_pct_overrides_config(self):
        self.config({"idle": {"pct": 70}})
        self.settings_for("p", sid(1), {"ping": {"pct": 40}})
        self.tr(sid(1), 90000, 3300)  # 45 % of 200k, inside the cache window, under compact_tokens
        self.agents(self.i("p", "idle", sid(1)))
        _, out, _ = run("once")
        self.assertIn("p: remind", out)

    def test_session_tokens_override_config_and_cli(self):
        self.config({"idle": {"compact_tokens": 100000}})
        self.settings_for("t", sid(1), {"ping": {"tokens": 200000}})
        self.tr(sid(1), 150000, 100, "5m")  # outside the cache window
        self.agents(self.i("t", "idle", sid(1)))
        rc, _, _ = run("check", "--tokens", "100000")
        self.assertEqual((rc, self.acted()), (0, []))
        rc, _, _ = run("check", "--tokens", "140000")  # the session setting still wins over the CLI
        self.assertEqual((rc, self.acted()), (0, []))
        self.settings_for("t", sid(1), {"ping": {"tokens": 50000}})
        rc, out, _ = run("check", "--tokens", "200000")
        self.assertEqual(rc, 10)
        self.assertIn("t: remind", out)

    def test_session_lead_overrides_config(self):
        self.config({"idle": {"compact_tokens": 0, "lead": 600}})
        self.settings_for("l", sid(1), {"ping": {"lead": 1200}})
        self.tr(sid(1), 150000, 2500)  # 1h cache expires in 1100 s: outside 600, inside 1200
        self.agents(self.i("l", "idle", sid(1)))
        _, out, _ = run("once")
        self.assertIn("l: remind", out)

    def test_session_growth_overrides_config(self):
        self.config({"idle": {"min_growth": 50000}})
        self.settings_for("g", sid(1), {"ping": {"growth": 10000}})
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("g", "idle", sid(1)))
        run("once")
        self.assertEqual(len(self.acted()), 1)
        self.reset_calls()
        self.tr(sid(1), 165000, 3290)  # +15k: over the session's 10k, under the config's 50k
        run("once")
        self.assertEqual(len(self.acted()), 1)

    def test_session_period_suppresses_a_second_action_until_elapsed(self):
        self.settings_for("p", sid(1), {"ping": {"period": 3600, "growth": 0}})
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("p", "idle", sid(1)))
        run("once")
        self.assertEqual(len(self.acted()), 1)
        self.assertIn("p", json.loads(self.read(self.last_file())))
        self.reset_calls()
        self.tr(sid(1), 150000, 3290)  # a new answer, inside the cooldown
        run("once")
        self.assertEqual(self.acted(), [])
        os.environ["AIA_NOW"] = str(NOW + 3600)  # the cooldown elapsed; now past the cache window, over tokens
        run("once")
        self.assertEqual(len(self.acted()), 1)

    def test_check_uses_a_session_tokens_threshold_when_config_has_none(self):
        self.config({"idle": {"compact_tokens": 0}})
        self.settings_for("t", sid(1), {"ping": {"tokens": 50000}})
        self.tr(sid(1), 60000, 100, "5m")  # outside the cache window, over the session threshold
        self.agents(self.i("t", "idle", sid(1)))
        rc, out, err = run("check")
        self.assertEqual(rc, 10, err)
        self.assertIn("t: remind", out)
        self.assertEqual(self.acted()[0][:4], ["aimost", "inbox", "put", "t"])
        self.agents(self.i("plain", "idle", sid(2)))  # no recipe tokens anywhere
        rc, _, err = run("check")
        self.assertEqual(rc, 2)
        self.assertIn("no threshold", err)

    def test_dry_run_writes_no_last_json(self):
        self.settings_for("d", sid(1), {"ping": {"period": 3600}})
        self.tr(sid(1), 150000, 3300)
        self.agents(self.i("d", "idle", sid(1)))
        rc, out, _ = run("once", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("d: remind", out)
        self.assertFalse(os.path.exists(self.last_file()))


class SlotWindow(Base):
    """The window of a session whose process carries CLAUDE_CODE_MAX_CONTEXT_TOKENS (a tesla-slot budget)."""

    def slot(self, env=True):
        self.agents(self.i("slot", "idle", sid(4), pid=440))
        self.proc(440, 1, ["claude", "-n", "slot"],
                  {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "245760"} if env else {})
        self.tr(sid(4), 150000, 3540)  # 1-hour cache, ending in a minute: inside the window

    def test_percent_and_pass_use_the_slot_window(self):
        self.slot()
        self.assertIn(" 61 %", run("ls")[1])  # 150k of 245760, not 75 % of 200k
        rc, out, err = run("once", "--dry-run")
        self.assertNotIn("slot:", out + err)  # 61 < 70 — no trigger fires

    def test_without_the_env_the_old_window_stands(self):
        self.slot(env=False)
        rc, out, err = run("once", "--dry-run")
        self.assertIn("slot: remind", out + err)  # 75 % of the default 200k window


class CodexIdle(Base):
    """Codex roles in the idle pass: token share of the rollout window, remind through the bridge, force typing."""

    def setUp(self):
        super().setUp()
        self.with_aimost()
        self.config({"idle": {"pct": 50, "min_growth": 50000}}, user=True)
        self.sid = sid(777)
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "12", "20")
        os.makedirs(d, exist_ok=True)
        self.roll = os.path.join(d, "rollout-2026-12-20T10-00-00-%s.jsonl" % self.sid)
        self.row = {"name": "infra", "sessionId": self.sid, "kind": "codex", "status": "idle",
                    "harness": "codex", "agent": "infra"}

    def write_tokens(self, tokens, window=100000):
        self.write(self.roll, json.dumps({"type": "event_msg", "timestamp": "2026-12-20T10:00:00.000Z",
                                          "payload": {"type": "token_count", "info": {
                                              "model_context_window": window,
                                              "last_token_usage": {"total_tokens": tokens}}}}) + "\n")

    def test_codex_idle_reminds_by_context_share_once(self):
        from unittest import mock
        from aia import harness, idle as ia
        self.write_tokens(60000)
        with mock.patch.object(harness.REGISTRY["codex"], "idle_rows", return_value=[self.row]):
            rc, out, err = run("once")
        self.assertEqual(rc, 0, err)
        calls = [c for c in self.calls() if c[0] == "aimost"]
        self.assertEqual(calls[0][:4], ["aimost", "inbox", "put", "infra"])
        self.assertIn("remind infra via aimost (context 60 % (window 100000))", self.log("idle"))
        with mock.patch.object(harness.REGISTRY["codex"], "idle_rows", return_value=[self.row]):
            run("once")
        self.assertEqual(len([c for c in self.calls() if c[0] == "aimost"]), 1)

    def test_codex_below_the_share_is_left_alone(self):
        from unittest import mock
        from aia import harness, idle as ia
        self.write_tokens(40000)
        with mock.patch.object(harness.REGISTRY["codex"], "idle_rows", return_value=[self.row]):
            run("once")
        self.assertEqual([c for c in self.calls() if c[0] == "aimost"], [])

    def test_codex_force_types_compact_then_wake_skill(self):
        from unittest import mock
        from aia import harness, idle as ia, terminal
        self.write_tokens(60000)
        ia.set_mode("infra", "force")
        seen, comds = [], []
        addr = {"adapter": "tmux", "session": "agents", "pane": "%1"}

        def fake_type(cfg, row, lines, log):
            seen.append(list(lines))
            return True

        def fake_cmd(adapter, a, command):
            comds.append(command)
            return True

        with mock.patch.object(harness.REGISTRY["codex"], "idle_rows", return_value=[self.row]), \
                mock.patch.object(ia.deliver, "locate", return_value=addr), \
                mock.patch.object(ia.deliver, "type_into", side_effect=fake_type), \
                mock.patch.object(terminal, "input_free_codex", return_value=True), \
                mock.patch.object(terminal, "type_codex_command", side_effect=fake_cmd), \
                mock.patch("aia.compact._wait_compacted", return_value=True):
            run("once")
        self.assertEqual(comds, ["/compact"])
        self.assertEqual(seen, [["$ai-most-agents:wake-up"]])
        self.assertIn("force infra: /compact typed", self.log("idle"))

    def test_codex_ping_settings_drive_the_idle_pass(self):
        from unittest import mock
        from aia import harness, idle as ia, session_settings
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "infra"\nadapter = "codex"\nrelaunch = "on"\n'
                   'args = ["-C", "%s"]\n' % self.project)
        self.write_tokens(60000)  # 60 % of the window
        session_settings.codex_set_value("infra", "ping.pct", 65)
        with mock.patch.object(harness.REGISTRY["codex"], "idle_rows", return_value=[self.row]):
            run("once")
        self.assertEqual([c for c in self.calls() if c[0] == "aimost"], [])
        session_settings.codex_set_value("infra", "ping.pct", 55)
        with mock.patch.object(harness.REGISTRY["codex"], "idle_rows", return_value=[self.row]):
            run("once")
        self.assertEqual(len([c for c in self.calls() if c[0] == "aimost"]), 1)
        ia.set_mode("infra", "off")
        self.assertEqual(session_settings.codex_of("infra")["ping"]["mode"], "off")
        self.assertEqual(ia._load("marks.json"), {})


class BusyRetry(Base):
    def setUp(self):
        super().setUp()
        self.with_aimost()
        self.pane_proc(pid=100, role="ops", name="fz")
        self.agents(self.i("fz", "idle", sid(1), pid=100))

    def busy_request(self):
        p = os.path.join(self.tmp, "state", "compact", sid(1) + ".json.busy")
        self.write(p, json.dumps({"adapter": "tmux", "server": "", "session": "zs1", "pane": "%5", "title": "fz",
                                  "sid": sid(1), "focus": "go", "wake": True, "pid": "", "start": ""}))
        os.utime(p, (NOW, NOW))
        return p

    def test_the_idle_pass_retries_a_busy_compact_request(self):
        p = self.busy_request()
        self.reset_calls()
        rc, out, _ = run("once")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.typed(), ["/compact go", "<ENTER>", "/wake-up go", "<ENTER>"])
        self.assertFalse(os.path.exists(p))
        self.assertIn("trying again", self.log("compact"))
        # nothing was reminded to the session itself: it was not asked twice
        self.assertEqual([c for c in self.acted() if c[0] == "aimost"], [])
