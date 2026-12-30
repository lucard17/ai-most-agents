"""Codex roles (wake-list entries with adapter = "codex"): args, launch line, session map, rollout status, home."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

from helpers import Isolated

from aia import codex, config, harness, sessions

SID = "01a25545-3a54-7c41-b84b-7a2782274390"


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self._saved = {k: os.environ.get(k) for k in ("AIA_CODEX_WAKE_LIST", "AIA_CODEX_SESSIONS", "AIA_CODEX_ROOT", "AIMOST_ROLE")}
        os.environ["AIA_CODEX_WAKE_LIST"] = os.path.join(self.tmp, "wake.list")
        os.environ["AIA_CODEX_SESSIONS"] = os.path.join(self.tmp, "codex-sessions.json")
        os.environ["AIA_CODEX_ROOT"] = os.path.join(self.tmp, "codex-root")
        os.environ.pop("AIMOST_ROLE", None)
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "mc-role"\nadapter = "mcode"\nrelaunch = "on"\nargs = ["--cwd", "%s"]\n\n'
                   '[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s", "-m", "gpt-6", "-s", "workspace-write"]\n'
                   % (self.project, self.project))
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"cx-role": SID}))
        self.cfg = config.load()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def rollout(self, name="rollout-2026-12-19T23-00-00-" + SID + ".jsonl", events=()):
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "12", "19")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w") as f:
            for e in events:
                f.write(json.dumps(e) + "\n")
        return p


class Roles(Base):
    def test_roles_read_only_the_codex_entries(self):
        r = codex.roles(self.cfg)
        self.assertEqual(sorted(r), ["cx-role"])
        e = r["cx-role"]
        self.assertEqual((e["cwd"], e["model"]), (self.project, "gpt-6"))
        self.assertEqual(e["tui"], ["-s", "workspace-write"])

    def test_missing_or_broken_list_is_no_roles(self):
        os.unlink(os.environ["AIA_CODEX_WAKE_LIST"])
        self.assertEqual(codex.roles(self.cfg), {})
        self.write(os.environ["AIA_CODEX_WAKE_LIST"], "[[entry]\nname = ")
        self.assertEqual(codex.roles(self.cfg), {})

    def test_launch_line_new_and_resume(self):
        e = codex.role(self.cfg, "cx-role")
        self.assertEqual(codex.launch_argv(self.cfg, "cx-role", e),
                         ["codex", "resume", "-C", self.project, "-m", "gpt-6", "--no-daemon", "-s", "workspace-write", SID])
        os.unlink(os.environ["AIA_CODEX_SESSIONS"])
        self.assertEqual(codex.launch_argv(self.cfg, "cx-role", e),
                         ["codex", "-C", self.project, "-m", "gpt-6", "--no-daemon", "-s", "workspace-write"])
        self.assertEqual(codex.launch_argv(self.cfg, "cx-role", e, model="gpt-7")[:8],
                         ["codex", "-C", self.project, "-m", "gpt-7", "--no-daemon", "-s", "workspace-write"])

    def test_no_daemon_is_added_once(self):
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx2"\nadapter = "codex"\nargs = ["-C", "%s", "--no-daemon"]\n'
                   % self.project)
        e = codex.role(self.cfg, "cx2")
        self.assertEqual(codex.launch_argv(self.cfg, "cx2", e).count("--no-daemon"), 1)
        self.assertIn("--no-daemon", codex.launch_argv(self.cfg, "cx2", {"cwd": self.project, "tui": []}))

    def test_up_dry_shows_the_codex_tab_and_session(self):
        with mock.patch.object(codex, "windows", return_value=[]):
            rc = sessions.open_role(self.cfg, harness.get("codex"), "cx-role", codex.role(self.cfg, "cx-role"), dry=True)
        self.assertEqual(rc, 0)


class Status(Base):
    def test_busy_while_a_turn_runs_and_idle_after_it_completes(self):
        self.rollout(events=[
            {"type": "turn_context", "payload": {"model": "gpt-6"}},
            {"type": "event_msg", "payload": {"type": "token_count", "info": {
                "model_context_window": 258400, "last_token_usage": {
                    "input_tokens": 210710, "cached_input_tokens": 210132, "output_tokens": 129,
                    "total_tokens": 210839}}}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
        ])
        self.assertEqual(codex.status("cx-role")[0], "busy")
        info = codex.session_info("cx-role")
        self.assertEqual((info["model"], info["tokens"], info["window"]), ("gpt-6", 210839, 258400))
        self.rollout(name="rollout-2026-12-19T23-00-00-" + SID + ".jsonl", events=[
            {"type": "event_msg", "payload": {"type": "token_count", "info": {
                "model_context_window": 258400, "last_token_usage": {
                    "input_tokens": 210710, "cached_input_tokens": 210132, "output_tokens": 129,
                    "total_tokens": 210839}}}},
            {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "ok"}},
        ])
        self.assertEqual(codex.status("cx-role")[0], "idle")

    def test_cached_input_is_not_counted_twice_without_total_tokens(self):
        self.rollout(events=[
            {"type": "event_msg", "payload": {"type": "token_count", "info": {
                "model_context_window": 258400, "last_token_usage": {
                    "input_tokens": 100, "cached_input_tokens": 50, "output_tokens": 7}}}},
        ])
        self.assertEqual(codex.session_info("cx-role")["tokens"], 107)

    def test_the_nearest_turn_event_is_found_far_behind_a_long_turn(self):
        filler = {"type": "response_item", "payload": {"type": "message", "text": "x" * 2000}}
        self.rollout(events=[{"type": "event_msg", "payload": {"type": "task_started"}}]
                     + [filler] * 50
                     + [{"type": "event_msg", "payload": {"type": "token_count", "info": {
                         "model_context_window": 258400, "last_token_usage": {"total_tokens": 100}}}}])
        self.assertEqual(codex.status("cx-role")[0], "busy")

    def test_no_map_or_rollout_is_unknown(self):
        self.assertEqual(codex.status("nobody")[0], "unknown")
        os.unlink(os.environ["AIA_CODEX_SESSIONS"])
        self.assertEqual(codex.status("cx-role")[0], "unknown")

    def test_a_stale_task_started_is_not_busy(self):
        p = self.rollout(events=[{"type": "event_msg", "payload": {"type": "task_started"}}])
        old = time.time() - codex.STALE - 5
        os.utime(p, (old, old))
        self.assertEqual(codex.status("cx-role")[0], "unknown")


class Calling(Base):
    def test_a_codex_shell_resolves_its_role_session(self):
        self.assertEqual(codex.calling_session_id(self.cfg), "")
        os.environ["AIMOST_ROLE"] = "cx-role"
        self.assertEqual(codex.calling_session_id(self.cfg), SID)
        os.environ["AIMOST_ROLE"] = "unknown-role"
        self.assertEqual(codex.calling_session_id(self.cfg), "")

    def test_compact_request_from_codex_outside_tmux_is_manual(self):
        from aia import compact
        os.environ["AIMOST_ROLE"] = "cx-role"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = compact.request(["follow", "the", "plan"])
        self.assertEqual(rc, 3)
        text = out.getvalue()
        self.assertIn("the session is not in tmux", text)
        self.assertIn("/compact\n", text)  # bare /compact: a trailing focus would be an ordinary message in Codex TUI
        self.assertNotIn("/compact follow", text)
        self.assertIn("$ai-most-agents:wake-up follow the plan", text)

    def test_codex_open_tab_sets_the_role_in_the_environment(self):
        fake = mock.Mock()
        fake.open_tab = mock.Mock(return_value=None)
        with mock.patch.object(codex.terminal, "get", return_value=fake), \
                mock.patch("aia.tab.pick_adapter", return_value=fake), \
                mock.patch("aia.tab.mux_session", return_value="agents"):
            err, target = codex.open_tab(self.cfg, "cx-role", ["codex", "-C", self.project], self.project)
        self.assertIsNone(err)
        cmd = fake.open_tab.call_args[0][3]
        self.assertIn("AIMOST_ROLE=cx-role", cmd)
        self.assertIn("codex -C", cmd)


if __name__ == "__main__":
    unittest.main()


class Budget(Base):
    """The Codex PostToolUse budget hook: the share of its rollout window against the role's tiers."""

    def fire(self, path):
        from aia import hooks
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            hooks.budget({"session_id": SID, "turn_id": "t1", "hook_event_name": "PostToolUse",
                          "transcript_path": path})
        raw = out.getvalue().strip()
        return json.loads(raw).get("hookSpecificOutput", {}).get("additionalContext", "") if raw else ""

    def test_codex_budget_advice_then_require_crossings(self):
        self.config({"context": {"default_tiers": [20, 35]}}, user=True)
        p = self.rollout(events=[{"type": "event_msg", "payload": {"type": "token_count", "info": {
            "model_context_window": 100000, "last_token_usage": {"total_tokens": 25000}}}}])
        msg = self.fire(p)
        self.assertIn("25 %", msg)
        self.assertIn("plan a $ai-most-agents:self-compact", msg)
        self.assertEqual(self.fire(p), "")  # same level is not repeated
        self.rollout(events=[{"type": "event_msg", "payload": {"type": "token_count", "info": {
            "model_context_window": 100000, "last_token_usage": {"total_tokens": 40000}}}}])
        msg = self.fire(p)
        self.assertIn("40 %", msg)
        self.assertIn("run $ai-most-agents:self-compact now", msg)

    def test_session_tiers_from_codex_settings_beat_the_role_tiers(self):
        from aia import session_settings
        self.config({"context": {"tiers": [["cx-*", 50, 60, 70]]}}, user=True)
        session_settings.codex_set_value("cx-role", "tiers", [10, 20, 30])
        p = self.rollout(events=[{"type": "event_msg", "payload": {"type": "token_count", "info": {
            "model_context_window": 100000, "last_token_usage": {"total_tokens": 25000}}}}])
        msg = self.fire(p)
        self.assertIn("25 %", msg)
        self.assertIn("threshold 20 %", msg)
        self.assertIn("run $ai-most-agents:self-compact now", msg)


class SelfRestart(Base):
    """`aia restart self` from a Codex role: the Stop hook restarts the same mapped session and types the wake-up
    skill mention; without trusted engine hooks it refuses and names `aia restart run <role>`."""

    def setUp(self):
        super().setUp()
        self._saved2 = {k: os.environ.get(k) for k in
                        ("AIA_CODEX_HOOKS", "AIA_CODEX_HOOK_BIN", "AIA_CODEX_CONFIG", "AIA_SYNC")}
        os.environ["AIA_CODEX_HOOKS"] = os.path.join(self.tmp, "hooks.json")
        os.environ["AIA_CODEX_HOOK_BIN"] = "/opt/aia/bin/aia"
        os.environ["AIA_CODEX_CONFIG"] = os.path.join(self.tmp, "config.toml")
        os.environ["AIMOST_ROLE"] = "cx-role"
        os.environ["AIA_SYNC"] = "1"

    def tearDown(self):
        for k, v in self._saved2.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def trust_hooks(self, trusted=True):
        from aia import codex_hooks
        self.write(os.environ["AIA_CODEX_HOOKS"], json.dumps({"hooks": codex_hooks.block()}))
        if trusted:
            p = os.environ["AIA_CODEX_HOOKS"]
            self.write(os.environ["AIA_CODEX_CONFIG"],
                       '[hooks.state."%s:stop:0:0"]\ntrusted_hash = "h1"\n'
                       '[hooks.state."%s:post_tool_use:0:0"]\ntrusted_hash = "h2"\n'
                       '[hooks.state."%s:pre_tool_use:0:0"]\ntrusted_hash = "h3"\n'
                       '[hooks.state."%s:user_prompt_submit:0:0"]\ntrusted_hash = "h4"\n'
                       '[hooks.state."%s:session_start:0:0"]\ntrusted_hash = "h5"\n' % (p, p, p, p, p))

    def run_self(self, *args):
        from aia import restart
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = restart.main(["self"] + list(args))
        return rc, out.getvalue(), err.getvalue()

    def stop(self):
        from aia import hooks
        with contextlib.redirect_stdout(io.StringIO()):
            hooks.stop({"session_id": SID, "turn_id": "t1"})

    def test_self_request_and_the_stop_hook_restart_with_the_wake_skill(self):
        from aia import deliver, restart, sessions
        self.trust_hooks()
        wins = [{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}]
        typed = []
        with mock.patch.object(codex, "windows", return_value=wins), \
                mock.patch.object(harness.get("codex"), "close", return_value=0) as close, \
                mock.patch.object(harness.get("codex"), "up", return_value=0) as open_, \
                mock.patch.object(deliver, "type_into", side_effect=lambda cfg, row, lines, log: typed.append(
                    (row, lines)) or True):
            rc, out, err = self.run_self()
            self.assertEqual(rc, 0, out + err)
            self.assertIn("request accepted", out)
            self.assertIn("End the turn", out)
            self.assertEqual(close.call_count, 0)  # nothing during the turn
            self.stop()
        self.assertEqual(close.call_args[0][:2], (mock.ANY, "cx-role"))
        self.assertEqual(open_.call_args[0][1], "cx-role")
        self.assertEqual(typed, [({"name": "cx-role", "harness": "codex"}, ["$ai-most-agents:wake-up"])])

    def test_no_wake_restarts_without_typing(self):
        from aia import deliver, sessions
        self.trust_hooks()
        wins = [{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}]
        with mock.patch.object(codex, "windows", return_value=wins), \
                mock.patch.object(harness.get("codex"), "close", return_value=0), \
                mock.patch.object(harness.get("codex"), "up", return_value=0), \
                mock.patch.object(deliver, "type_into", return_value=True) as typed:
            self.assertEqual(self.run_self("--no-wake")[0], 0)
            self.stop()
        self.assertEqual(typed.call_count, 0)

    def test_untrusted_hooks_refuse_and_name_the_outside_command(self):
        self.trust_hooks(trusted=False)
        wins = [{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}]
        with mock.patch.object(codex, "windows", return_value=wins):
            rc, out, err = self.run_self()
        self.assertEqual(rc, 1)
        self.assertIn("not trusted", err)
        self.assertIn("aia restart run cx-role", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "restart", "self-%s.json" % SID)))

    def test_no_live_window_refuses(self):
        self.trust_hooks()
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, err = self.run_self()
        self.assertEqual(rc, 1)
        self.assertIn("no live tmux window", err)

    def test_outside_a_codex_role_there_is_no_self(self):
        os.environ.pop("AIMOST_ROLE", None)
        rc, out, err = self.run_self()
        self.assertEqual(rc, 2)
        self.assertIn("no CLAUDE_CODE_SESSION_ID", err)

    def test_detached_restart_unit_doubles_the_dollar_and_uses_a_dashdash(self):
        """systemd-run parses --then itself without `--` and expands `$ai-most-agents…` in the unit's ExecStart."""
        self.trust_hooks()
        wins = [{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}]
        log = os.path.join(self.tmp, "systemd-run.log")
        fake = os.path.join(self.tmp, "systemd-run")
        # write then rename: the poll below must never read a half-written argument list
        self.write(fake, '#!/bin/sh\nfor a in "$@"; do echo "$a"; done > "%s.tmp" && mv "%s.tmp" "%s"\n' % (log, log, log))
        os.chmod(fake, 0o755)
        os.environ["AIA_SYSTEMD_RUN"] = fake
        os.environ.pop("AIA_SYNC", None)
        try:
            with mock.patch.object(codex, "windows", return_value=wins):
                self.assertEqual(self.run_self()[0], 0)
                self.stop()
            end = time.time() + 2
            args = []
            while time.time() < end:
                if os.path.exists(log):
                    with open(log, encoding="utf-8") as f:
                        args = f.read().splitlines()
                    if args:
                        break
                time.sleep(0.02)
        finally:
            os.environ.pop("AIA_SYSTEMD_RUN", None)
        i = args.index("--")
        self.assertEqual(args[i + 1:i + 4], [sys.executable, "-m", "aia"])
        self.assertIn("--then", args)
        self.assertIn("$$ai-most-agents:wake-up", args)
