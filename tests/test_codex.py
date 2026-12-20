"""Codex roles (wake-list entries with adapter = "codex"): args, launch line, session map, rollout status, home."""

from __future__ import annotations

import contextlib
import io
import json
import os
import time
import unittest
from unittest import mock

from helpers import Isolated

from aia import codex, config, sessions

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
            rc = sessions.codex_open(self.cfg, "cx-role", codex.role(self.cfg, "cx-role"), dry=True)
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
        self.assertIn("/compact follow the plan", text)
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
