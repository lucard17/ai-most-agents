"""context spec — one window per session, from one function: `claude.session_window`, used by the budget hook,
`aia idle` and `aia stats`; `/session-config window`."""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import claude, config, hooks, idle, procs, session_config, stats

SLOT = "CLAUDE_CODE_MAX_CONTEXT_TOKENS"
LEGACY = "AIA_CONTEXT_WINDOW"
CLAUDE_PID = 700
ONE_M = "claude-sonnet-5-5"


def answer(tokens, model=ONE_M):
    return {"type": "assistant", "timestamp": "2026-11-27T10:00:00.000Z", "message": {
        "model": model, "usage": {"input_tokens": 1, "cache_read_input_tokens": tokens - 1,
                                  "cache_creation_input_tokens": 0}}}


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.cfg = config.load(self.project)

    def sw(self, pid=None, tokens=100000, model=ONE_M, sid=SID, own_env=False):
        return claude.session_window(self.cfg, sid, pid, tokens, model, own_env=own_env)

    def claude_proc(self, argv=None, env=None, pid=CLAUDE_PID):
        self.proc(pid, 1, argv or ["claude", "-n", "probe"], env or {})
        return pid

    def set_session(self, n):
        claude.set_session_setting(SID, n)

    def table(self, rows):
        self.config({"context": {"windows": rows}})
        self.cfg = config.load(self.project)

    def legacy_cfg(self, n):
        self.config({"idle": {"window": n}})
        self.cfg = config.load(self.project)


class EachSource(Base):
    def test_session(self):
        self.set_session(500000)
        self.assertEqual(self.sw(), (500000, "session"))

    def test_process_environ(self):
        pid = self.claude_proc(env={SLOT: "253952"})
        self.assertEqual(self.sw(pid), (253952, "process"))

    def test_process_settings_json_in_argv(self):
        pid = self.claude_proc(["claude", "--settings", json.dumps({"env": {SLOT: "172000"}})])
        self.assertEqual(self.sw(pid), (172000, "process"))

    def test_process_settings_file(self):
        f = os.path.join(self.tmp, "s.json")
        self.write(f, json.dumps({"env": {SLOT: "181000"}}))
        pid = self.claude_proc(["claude", "--settings=" + f])
        self.assertEqual(self.sw(pid), (181000, "process"))

    def test_model_1m_argv(self):
        pid = self.claude_proc(["claude", "--model", "sonnet[1m]"])
        self.assertEqual(self.sw(pid), (1_000_000, "model-1m"))

    def test_model_1m_argv_equals(self):
        pid = self.claude_proc(["claude", "--model=claude-sonnet-5-5[1m]"])
        self.assertEqual(self.sw(pid), (1_000_000, "model-1m"))

    def test_model_1m_environ(self):
        pid = self.claude_proc(env={"ANTHROPIC_MODEL": "sonnet[1m]"})
        self.assertEqual(self.sw(pid), (1_000_000, "model-1m"))

    def test_model_without_1m_mark_does_not_answer(self):
        pid = self.claude_proc(["claude", "--model", "sonnet"], {"ANTHROPIC_MODEL": "sonnet"})
        self.assertEqual(self.sw(pid, tokens=100000), (200000, "model"))

    def test_config_table(self):
        self.table([["claude-sonnet-5*", 1000000]])
        self.assertEqual(self.sw(), (1000000, "config"))

    def test_config_table_first_match_wins(self):
        self.table([["claude-sonnet-5*", 400000], ["claude-sonnet-5-5", 900000]])
        self.assertEqual(self.sw(), (400000, "config"))

    def test_config_table_glob_not_matching_is_skipped(self):
        self.table([["claude-opus-*", 400000]])
        self.assertEqual(self.sw(), (200000, "model"))

    def test_legacy_process_environ(self):
        pid = self.claude_proc(env={LEGACY: "300000"})
        self.assertEqual(self.sw(pid), (300000, "legacy"))

    def test_legacy_own_environ_only_when_inside(self):
        os.environ[LEGACY] = "1000000"
        self.assertEqual(self.sw(), (200000, "model"))  # a daemon's own env is not the session's
        self.assertEqual(self.sw(own_env=True), (1000000, "legacy"))

    def test_legacy_idle_window_config(self):
        self.legacy_cfg(400000)
        self.assertEqual(self.sw(), (400000, "legacy"))

    def test_model_rule(self):
        self.assertEqual(self.sw(tokens=100000), (200000, "model"))
        self.assertEqual(self.sw(tokens=100000, model="claude-opus-5"), (1_000_000, "model"))
        self.assertEqual(self.sw(tokens=300000), (1_000_000, "model"))

    def test_invalid_values_skip_to_the_next_source(self):
        claude.set_session_setting(SID, 0)
        self.table([["claude-sonnet-5*", -5]])
        pid = self.claude_proc(env={SLOT: "0", LEGACY: "abc"})
        self.assertEqual(self.sw(pid), (200000, "model"))
        pid = self.claude_proc(env={SLOT: "junk", LEGACY: "300000"}, pid=701)
        self.assertEqual(self.sw(pid), (300000, "legacy"))

    def test_no_pid_skips_process_sources(self):
        self.claude_proc(env={SLOT: "253952"}, argv=["claude", "--model", "x[1m]"])
        self.assertEqual(self.sw(None), (200000, "model"))


class AdjacentOrder(Base):
    def test_session_beats_process(self):
        pid = self.claude_proc(env={SLOT: "253952"})
        self.set_session(500000)
        self.assertEqual(self.sw(pid), (500000, "session"))

    def test_process_beats_model_1m(self):
        pid = self.claude_proc(["claude", "--model", "sonnet[1m]"], {SLOT: "253952"})
        self.assertEqual(self.sw(pid), (253952, "process"))

    def test_model_1m_beats_config(self):
        pid = self.claude_proc(["claude", "--model", "sonnet[1m]"])
        self.table([["claude-sonnet-5*", 400000]])
        self.assertEqual(self.sw(pid), (1_000_000, "model-1m"))

    def test_config_beats_legacy(self):
        self.table([["claude-sonnet-5*", 400000]])
        pid = self.claude_proc(env={LEGACY: "1000000"})
        self.legacy_cfg(900000)
        self.assertEqual(self.sw(pid, own_env=True), (400000, "config"))

    def test_legacy_env_beats_legacy_config(self):
        pid = self.claude_proc(env={LEGACY: "300000"})
        self.legacy_cfg(900000)
        self.assertEqual(self.sw(pid), (300000, "legacy"))

    def test_legacy_beats_model_rule(self):
        self.legacy_cfg(400000)
        self.assertEqual(self.sw(model="claude-opus-5"), (400000, "legacy"))

    def test_slot_beats_legacy_and_table(self):
        pid = self.claude_proc(env={SLOT: "253952", LEGACY: "1000000"})
        self.table([["claude-sonnet-5*", 1000000]])
        self.assertEqual(self.sw(pid), (253952, "process"))


class Scenarios(Base):
    """The spec: a slot beats the machine-wide legacy variable in the hook, idle and stats alike — 50 %."""

    def setUp(self):
        super().setUp()
        os.environ[LEGACY] = "1000000"  # the machine-wide variable of the caller (the hook's own env)
        self.pid = self.claude_proc(env={SLOT: "253952", LEGACY: "1000000"})
        self.transcript(SID, [{"type": "custom-title", "customTitle": "probe"}, answer(127000)])
        self.world["agents"] = [{"kind": "interactive", "name": "probe", "status": "idle", "sessionId": SID,
                                 "pid": self.pid}]
        self.save_world()

    def test_hook_says_50(self):
        # the hook runs inside the session: python (the test) -> claude (700)
        self.proc(os.getpid(), self.pid, ["python3"])
        os.environ["AIA_CONTEXT_TIERS"] = "20 35 50"
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": SID, "hook_event_name": "PostToolUse"}))
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                hooks.main(["budget"])
        finally:
            sys.stdin = old
        self.assertIn("Context 50 %", json.loads(out.getvalue())["hookSpecificOutput"]["additionalContext"])

    def test_hook_without_claude_ancestor_uses_legacy_own_env(self):
        os.environ["AIA_CONTEXT_TIERS"] = "20 35 50"
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": SID, "hook_event_name": "PostToolUse"}))
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                hooks.main(["budget"])
        finally:
            sys.stdin = old
        self.assertEqual(out.getvalue(), "")  # 12 % of 1M: below the first threshold

    def test_idle_says_50(self):
        u = idle.usage(self.cfg, SID, self.pid)
        self.assertEqual((u["window"], u["pct"], u["window_source"]), (253952, 50, "process"))

    def test_stats_says_50(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(stats.main(["--since", "2026-11-27", "--json"]), 0)
        row = json.loads(out.getvalue())[0]
        self.assertEqual((row["window"], row["pct"], row["window_source"]), (253952, 50, "process"))

    def test_model_table(self):
        os.environ.pop(LEGACY)
        self.transcript("s2", [answer(170000)])
        self.table([["claude-sonnet-5*", 1000000]])
        w, src = claude.session_window(self.cfg, "s2", None, 170000, "claude-sonnet-5-5")
        self.assertEqual((w, 100 * 170000 // w, src), (1000000, 17, "config"))

    def test_session_beats_slot_in_every_caller(self):
        self.set_session(500000)
        u = idle.usage(self.cfg, SID, self.pid)
        self.assertEqual((u["window"], u["window_source"]), (500000, "session"))
        out = io.StringIO()
        with redirect_stdout(out):
            stats.main(["--since", "2026-11-27", "--json"])
        self.assertEqual(json.loads(out.getvalue())[0]["window_source"], "session")

    def test_stats_table_has_source_column_and_legacy_deprecation_line(self):
        def table():
            out = io.StringIO()
            with redirect_stdout(out):
                stats.main(["--since", "2026-11-27"])
            return out.getvalue()
        t = table()
        self.assertIn("window", t.splitlines()[0])
        self.assertIn("process", t)
        self.assertNotIn("deprecated", t)
        self.proc(self.pid, 1, ["claude", "-n", "probe"], {LEGACY: "400000"})
        t = table()
        self.assertIn("legacy", t)
        self.assertEqual(t.count("deprecated"), 1)


class SessionConfigWindow(Base):
    def setUp(self):
        super().setUp()
        self.named(SID, "probe")

    def say(self, prompt):
        return session_config.handle({"session_id": SID, "prompt": prompt, "cwd": self.project})

    def test_set_show_default(self):
        self.assertIn("context window: 200000 (from model)", self.say("/session-config"))
        self.assertIn("context window: 1000000 (from session)", self.say("/session-config window 1000000"))
        self.assertIn("context window: 1000000 (from session)", self.say("/session-config"))
        self.assertEqual(claude.session_setting(SID), 1000000)
        self.assertIn("context window: 200000 (from model)", self.say("/session-config window default"))
        self.assertEqual(claude.session_setting(SID), 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "window", SID)))

    def test_default_falls_to_the_next_source(self):
        self.table([["claude-sonnet-5*", 400000]])
        self.transcript(SID, [answer(1000)])
        self.say("/session-config window 900000")
        self.assertIn("context window: 400000 (from config)", self.say("/session-config window default"))

    def test_out_of_range_refused_with_the_range(self):
        for bad in ("999", "10000001", "0", "-5", "abc", "1e6", ""):
            out = self.say("/session-config window " + bad)
            self.assertIn("from 1000 to 10000000", out, bad)
            self.assertEqual(claude.session_setting(SID), 0, bad)
        self.assertIn("(from session)", self.say("/session-config window 1000"))
        self.assertIn("(from session)", self.say("/session-config window 10000000"))
        self.assertEqual(claude.session_setting(SID), 10000000)

    def test_a_refused_value_keeps_the_old_one(self):
        self.say("/session-config window 500000")
        self.say("/session-config window 5")
        self.assertEqual(claude.session_setting(SID), 500000)

    def test_setting_is_per_session(self):
        self.say("/session-config window 500000")
        self.assertEqual(claude.session_setting("other-sid"), 0)

    def test_show_uses_the_transcript_model_and_process(self):
        pid = self.claude_proc(env={SLOT: "253952"})
        self.world["agents"] = [{"kind": "interactive", "name": "probe", "status": "idle", "sessionId": SID, "pid": pid}]
        self.save_world()
        self.assertIn("context window: 253952 (from process)", self.say("/session-config"))


if __name__ == "__main__":
    unittest.main()
