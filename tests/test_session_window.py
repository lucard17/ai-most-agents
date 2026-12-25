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

    def recipe_for(self, name="probe", sid=SID, **extra):
        from aia import recipe
        recipe._write(dict({"name": name, "session_id": sid, "cwd": self.project, "agent": None,
                            "kind": "interactive", "args": [], "user_set": []}, **extra))


class EachSource(Base):
    def test_session(self):
        self.set_session(500000)
        self.assertEqual(self.sw(), (500000, "session"))

    def test_recipe_window_is_the_session_source(self):
        from aia import recipe
        self.recipe_for("probe", settings={"window": 600000})
        self.assertEqual(self.sw(), (600000, "session"))

    def test_recipe_window_above_the_model_ceiling_is_capped(self):
        # haiku on plain Claude Code / OAuth runs on 200k whatever the settings say: tiers must count from 200k
        self.recipe_for("probe", settings={"window": 1000000})
        self.assertEqual(self.sw(model="claude-haiku-4-5"), (200000, "session"))

    def test_recipe_window_above_the_ceiling_of_the_settings_model_is_capped(self):
        self.recipe_for("probe", settings={"window": 1000000, "model": "claude-haiku-4-5"})
        self.assertEqual(self.sw(model=ONE_M), (200000, "session"))

    def test_recipe_window_under_the_ceiling_is_unchanged(self):
        self.recipe_for("probe", settings={"window": 150000})
        self.assertEqual(self.sw(model="claude-haiku-4-5"), (150000, "session"))
        self.recipe_for("probe", settings={"window": 600000})
        self.assertEqual(self.sw(model=ONE_M), (600000, "session"))

    def test_recipe_window_with_no_known_ceiling_is_unchanged(self):
        self.recipe_for("probe", settings={"window": 1000000})
        self.assertEqual(self.sw(model="sonnet"), (1000000, "session"))

    def test_recipe_window_beats_the_legacy_state_file(self):
        self.set_session(400000)
        self.recipe_for("probe", settings={"window": 600000})
        self.assertEqual(self.sw(), (600000, "session"))

    def test_process_environ(self):
        pid = self.claude_proc(env={SLOT: "253952"})
        self.assertEqual(self.sw(pid), (253952, "process"))

    def test_process_settings_json_in_argv(self):
        pid = self.claude_proc(["claude", "--settings", json.dumps({"env": {SLOT: "172000"}})])
        self.assertEqual(self.sw(pid), (172000, "process"))

    def test_process_settings_last_wins(self):
        # sl-clients: the provider profile (200000) then the session's inline settings (1000000) — a later one wins
        f = os.path.join(self.tmp, "go.json")
        self.write(f, json.dumps({"env": {SLOT: "200000"}}))
        pid = self.claude_proc(["claude", "--settings", f, "--settings", json.dumps({"env": {SLOT: "1000000"}})])
        self.assertEqual(self.sw(pid), (1000000, "process"))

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


def run_budget():
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps({"session_id": SID, "hook_event_name": "PostToolUse"}))
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            hooks.main(["budget"])
    finally:
        sys.stdin = old
    return out.getvalue()


class OwnEnv(Base):
    """The hook's own environment fills what /proc does not say, and idle and stats read it back."""

    def test_no_ancestor_own_slot_beats_own_legacy(self):
        os.environ[SLOT], os.environ[LEGACY] = "253952", "1000000"
        self.assertEqual(self.sw(None, own_env=True), (253952, "process"))

    def test_own_env_fills_a_slot_the_process_does_not_say(self):
        pid = self.claude_proc()
        os.environ[SLOT] = "253952"
        self.assertEqual(self.sw(pid, own_env=True), (253952, "process"))

    def test_own_env_comes_before_proc_in_a_hook(self):
        # the settings files' env reaches the hook and overrides the launch env that /proc shows
        pid = self.claude_proc(env={SLOT: "172000"})
        os.environ[SLOT] = "253952"
        self.assertEqual(self.sw(pid, own_env=True), (253952, "process"))
        os.environ.pop(SLOT)
        self.assertEqual(self.sw(pid, own_env=True), (172000, "process"))  # nothing of its own: /proc answers

    def test_own_model_1m(self):
        os.environ["ANTHROPIC_MODEL"] = "sonnet[1m]"
        self.assertEqual(self.sw(None, own_env=True), (1_000_000, "model-1m"))
        # a daemon's own env is not the session's: another session never saw that hook
        self.assertEqual(self.sw(None, sid="22222222-2222-3333-4444-555555555555"), (200000, "model"))

    def test_not_own_env_ignores_the_callers_environment(self):
        os.environ[SLOT] = "253952"
        self.assertEqual(self.sw(None), (200000, "model"))

    def test_the_cache_keeps_three_values_only(self):
        os.environ.update({SLOT: "253952", LEGACY: "400000", "ANTHROPIC_MODEL": "x[1m]", "SECRET_TOKEN": "s3cret"})
        try:
            self.sw(None, own_env=True)
            raw = self.read(os.path.join(self.tmp, "state", "window", SID + ".env.json"))
        finally:
            os.environ.pop("SECRET_TOKEN")
        self.assertEqual(json.loads(raw), {"slot": 253952, "model_1m": True, "legacy": 400000,
                                         "pid": 0, "start": ""})

    def test_idle_and_stats_read_what_the_hook_saw(self):
        pid = self.claude_proc()  # its environ says nothing: the variable came from a settings file
        self.proc(os.getpid(), pid, ["python3"])
        self.transcript(SID, [{"type": "custom-title", "customTitle": "probe"}, answer(127000)])
        self.world["agents"] = [{"kind": "interactive", "name": "probe", "status": "idle", "sessionId": SID,
                                 "pid": pid}]
        self.save_world()
        os.environ["AIA_CONTEXT_TIERS"] = "20 35 50"
        os.environ[LEGACY] = "400000"
        self.assertEqual(idle.usage(self.cfg, SID, pid)["window_source"], "model")  # before the hook ran
        self.assertIn("Context 31 %", run_budget())
        os.environ.pop(LEGACY)  # the daemon's own environment has nothing
        u = idle.usage(self.cfg, SID, pid)
        self.assertEqual((u["window"], u["window_source"]), (400000, "legacy"))
        out = io.StringIO()
        with redirect_stdout(out):
            stats.main(["--since", "2026-11-27", "--json"])
        row = json.loads(out.getvalue())[0]
        self.assertEqual((row["window"], row["window_source"]), (400000, "legacy"))

    def test_the_cache_is_per_session_and_below_config_and_slot(self):
        os.environ[LEGACY] = "400000"
        self.sw(None, own_env=True)
        os.environ.pop(LEGACY)
        self.assertEqual(self.sw(None, sid="22222222-2222-3333-4444-555555555555"), (200000, "model"))
        self.table([["claude-sonnet-5*", 300000]])
        self.assertEqual(self.sw(None), (300000, "config"))
        pid = self.claude_proc(env={SLOT: "172000"})
        self.assertEqual(self.sw(pid), (172000, "process"))

    def test_argv_model_beats_anthropic_model(self):
        pid = self.claude_proc(["claude", "--model", "sonnet"], {"ANTHROPIC_MODEL": "x[1m]"})
        self.assertEqual(self.sw(pid), (200000, "model"))
        pid = self.claude_proc(["claude", "--model", "sonnet[1m]"], {"ANTHROPIC_MODEL": "x"}, pid=701)
        self.assertEqual(self.sw(pid), (1_000_000, "model-1m"))

    def test_a_cached_1m_does_not_override_a_model_the_process_names(self):
        os.environ["ANTHROPIC_MODEL"] = "x[1m]"
        self.sw(None, own_env=True)
        os.environ.pop("ANTHROPIC_MODEL")
        pid = self.claude_proc(["claude", "--model", "sonnet"])
        self.assertEqual(self.sw(pid), (200000, "model"))


class KeptValues(Base):
    """The cache of an in-session hook: whose it is, when it is written, what a background pid says."""

    def cache_file(self):
        return os.path.join(self.tmp, "state", "window", SID + ".env.json")

    def hook_saw(self, pid, **env):
        """A hook of the session whose claude process is `pid` runs with `env` in its own environment."""
        os.environ.update(env)
        try:
            return self.sw(pid, own_env=True)
        finally:
            for k in env:
                os.environ.pop(k)

    def test_a_restart_into_the_cloud_drops_the_slot_of_the_old_process(self):
        pid = self.claude_proc(env={}, pid=700)
        self.hook_saw(pid, **{SLOT: "253952"})
        self.assertEqual(self.sw(pid), (253952, "process"))
        self.proc(700, 1, ["claude", "-n", "probe"], {}, start="2222")  # the same pid, another start time
        self.assertEqual(self.sw(pid), (200000, "model"))
        self.proc(701, 1, ["claude", "-n", "probe"], {})  # another pid
        self.assertEqual(self.sw(701), (200000, "model"))

    def test_the_cache_answers_while_the_instance_is_the_same(self):
        pid = self.claude_proc(pid=700)
        self.hook_saw(pid, **{LEGACY: "400000"})
        self.assertEqual(self.sw(pid), (400000, "legacy"))

    def test_a_bg_spare_pid_has_the_daemons_environment_not_the_sessions(self):
        spare = self.claude_proc(["claude", "bg-spare"], {SLOT: "99000", LEGACY: "99000"}, pid=800)
        self.assertEqual(self.sw(spare), (200000, "model"))  # nothing kept yet: the daemon's slot is not the session's
        pid = self.claude_proc(pid=700)
        self.hook_saw(pid, **{SLOT: "253952"})
        self.assertEqual(self.sw(spare), (253952, "process"))  # the cache, whatever the spare's environ says
        daemon = self.claude_proc(["claude", "daemon", "run"], {SLOT: "99000"}, pid=801)
        self.assertEqual(self.sw(daemon), (253952, "process"))

    def test_a_bg_spare_model_argument_is_not_the_sessions(self):
        spare = self.claude_proc(["claude", "bg-spare", "--model", "x[1m]"], pid=800)
        self.assertEqual(self.sw(spare), (200000, "model"))

    def test_written_only_when_changed_and_atomically(self):
        from unittest import mock
        pid = self.claude_proc(pid=700)
        with mock.patch("aia.claude.os.replace", wraps=os.replace) as rep:
            self.hook_saw(pid, **{SLOT: "253952"})
            self.assertEqual(rep.call_count, 1)
            self.hook_saw(pid, **{SLOT: "253952"})
            self.assertEqual(rep.call_count, 1)  # the same values: no write
            self.hook_saw(pid, **{SLOT: "172000"})
            self.assertEqual(rep.call_count, 2)
        self.assertEqual([f for f in os.listdir(os.path.dirname(self.cache_file())) if f.endswith(".tmp")], [])

    def test_a_write_failure_does_not_skip_the_budget_check(self):
        os.environ["AIA_CONTEXT_TIERS"] = "20 35 50"
        self.transcript(SID, [answer(380000, "claude-opus-5")])
        self.write(os.path.join(self.tmp, "state", "window"), "a file where the folder should be")
        self.assertIn("run /self-compact now", run_budget())  # 38 % of 1M, though nothing could be kept

    def test_the_cache_is_written_without_thresholds(self):
        self.transcript(SID, [answer(1000)])
        os.environ[LEGACY] = "400000"
        self.assertEqual(run_budget(), "")
        self.assertEqual(json.loads(self.read(self.cache_file()))["legacy"], 400000)


class Safety(Base):
    def test_a_sid_that_escapes_the_folder_is_refused(self):
        claude.set_session_setting("../escaped", 500000)
        claude.set_session_setting("a/b", 500000)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "escaped")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "window", "a")))
        os.makedirs(os.path.join(self.tmp, "state", "window"), exist_ok=True)
        self.write(os.path.join(self.tmp, "state", "escaped"), "500000")
        self.assertEqual(claude.session_setting("../escaped"), 0)
        os.environ[LEGACY] = "400000"
        self.sw(None, sid="../x", own_env=True)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "x.env.json")))

    def test_a_hand_written_out_of_range_value_is_ignored(self):
        for bad in ("5", "99999999999", "0", "-1", "abc"):
            self.write(os.path.join(self.tmp, "state", "window", SID), bad)
            self.assertEqual(self.sw(), (200000, "model"), bad)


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
        self.recipe_for("probe")

    def say(self, prompt):
        return session_config.handle({"session_id": SID, "prompt": prompt, "cwd": self.project})

    def test_set_show_default(self):
        from aia import session_settings
        self.assertIn("context window: 200000 (from model) (no answer yet)", self.say("/session-config"))
        self.assertIn("context window: 1000000 (from session)", self.say("/session-config window 1000000"))
        self.assertIn("context window: 1000000 (from session)", self.say("/session-config"))
        self.assertEqual(session_settings.of("probe").get("window"), 1000000)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "window", SID)))
        self.assertIn("context window: 200000 (from model) (no answer yet)", self.say("/session-config window default"))
        self.assertNotIn("window", session_settings.of("probe"))
        self.assertEqual(claude.session_setting(SID), 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "window", SID)))

    def test_default_also_removes_the_legacy_state_file(self):
        from aia import session_settings
        claude.set_session_setting(SID, 400000)
        self.assertIn("context window: 400000 (from session)", self.say("/session-config"))
        self.say("/session-config window default")
        self.assertEqual(session_settings.of("probe"), {})
        self.assertEqual(claude.session_setting(SID), 0)
        self.assertIn("context window: 200000 (from model)", self.say("/session-config"))

    def test_default_falls_to_the_next_source(self):
        self.table([["claude-sonnet-5*", 400000]])
        self.transcript(SID, [answer(1000)])
        self.say("/session-config window 900000")
        self.assertIn("context window: 400000 (from config)", self.say("/session-config window default"))

    def test_out_of_range_refused_with_the_range(self):
        from aia import session_settings
        for bad in ("999", "10000001", "0", "-5", "abc", "1e6", ""):
            out = self.say("/session-config window " + bad)
            self.assertIn("from 1000 to 10000000", out, bad)
            self.assertNotIn("window", session_settings.of("probe"), bad)
        self.assertIn("(from session)", self.say("/session-config window 1000"))
        self.assertIn("(from session)", self.say("/session-config window 10000000"))
        self.assertEqual(session_settings.of("probe")["window"], 10000000)

    def test_a_refused_value_keeps_the_old_one(self):
        from aia import session_settings
        self.say("/session-config window 500000")
        self.say("/session-config window 5")
        self.assertEqual(session_settings.of("probe")["window"], 500000)

    def test_setting_is_per_session(self):
        from aia import session_settings
        self.say("/session-config window 500000")
        self.assertEqual(session_settings.by_sid("other-sid"), {})
        self.assertEqual(self.sw(sid="other-sid"), (200000, "model"))

    def test_the_handler_counts_as_inside_the_session(self):
        os.environ[SLOT] = "253952"
        self.assertIn("context window: 253952 (from process)", self.say("/session-config"))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "state", "window", SID + ".env.json")))

    def test_no_note_once_there_is_an_answer(self):
        self.transcript(SID, [answer(1000)])
        self.assertNotIn("no answer yet", self.say("/session-config"))

    def test_show_uses_the_transcript_model_and_process(self):
        pid = self.claude_proc(env={SLOT: "253952"})
        self.world["agents"] = [{"kind": "interactive", "name": "probe", "status": "idle", "sessionId": SID, "pid": pid}]
        self.save_world()
        self.assertIn("context window: 253952 (from process)", self.say("/session-config"))


if __name__ == "__main__":
    unittest.main()
