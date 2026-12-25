"""Limit watch — `aia limits` threshold / reset events and the StopFailure hook report to the notify role's inbox."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import ROOT, Isolated

from aia import hooks, limits, recipe

NOW = 1797700000.0


class FakeAimost(Isolated):
    def setUp(self):
        super().setUp()
        self.script = os.path.join(self.tmp, "fake-aimost")
        with open(self.script, "w") as f:
            f.write("#!/usr/bin/env python3\n"
                    "import json, os, sys\n"
                    "p = os.path.join(os.environ['AIA_TEST_DIR'], 'aimost-calls')\n"
                    "open(p, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                    "if os.path.exists(os.path.join(os.environ['AIA_TEST_DIR'], 'aimost-fail')):\n"
                    "    sys.exit(1)\n")
        os.chmod(self.script, 0o755)
        os.environ["AIA_AIMOST"] = self.script

    def calls(self):
        p = os.path.join(self.tmp, "aimost-calls")
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [json.loads(x) for x in f if x.strip()]


class Alerts(FakeAimost):
    """`aia limits` notifies on an upward threshold crossing, on exhaustion and on reset (once per window/reset)."""

    def setUp(self):
        super().setUp()
        self.rem = {"current_interval_remaining_percent": 15, "current_weekly_remaining_percent": 15,
                    "remains_time": 11018396, "weekly_remains_time": 593841026}
        self.key = os.path.join(self.tmp, "keys.env")
        os.makedirs(os.path.dirname(self.key), exist_ok=True)
        with open(self.key, "w") as f:
            f.write("MINIMAX_SUB_KEY=sk-test-limit-watch\n")

    def get_json(self, url, key, **kw):
        elapsed = max(0, self.now - NOW)
        rem = dict(self.rem)
        rem["remains_time"] = self.rem["remains_time"] - elapsed * 1000
        rem["weekly_remains_time"] = self.rem["weekly_remains_time"] - elapsed * 1000
        return {"model_remains": [dict({"model_name": "general"}, **rem)]}, None

    def cfg(self, **lim):
        c = {"providers": {"minimax": "claude-minimax"},
             "minimax": {"key_file": self.key, "key_var": "MINIMAX_SUB_KEY"},
             "limits": {"minimax": {"url": "http://127.0.0.1:1/v1/token_plan/remains"},
                        "notify_role": "watcher-role", "notify_pct": [90, 95, 100], "notify_reset": True}}
        c["limits"].update(lim)
        return c

    def collect(self, cfg, now):
        self.now = now
        old = limits.http._get_json
        limits.http._get_json = self.get_json
        try:
            return limits.collect(cfg, refresh=True, now=now)
        finally:
            limits.http._get_json = old

    def local(self, t):
        return time.strftime("%d.%m %H:%M %Z", time.localtime(t))

    def test_a_threshold_is_reported_once_and_reset_is_reported(self):
        cfg = self.cfg()
        self.collect(cfg, NOW)                                   # 85% both windows — under all thresholds
        self.assertEqual(self.calls(), [])
        self.rem.update(current_interval_remaining_percent=10, current_weekly_remaining_percent=3)  # 90 and 97
        self.collect(cfg, NOW + 300)
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:4], ["inbox", "put", "watcher-role",
                                        "minimax: окно 5h 90.0% (порог 90%), сброс " + self.local(NOW + 11018.396)])
        self.assertEqual(calls[1][3], "minimax: окно week 97.0% (порог 95%), сброс " + self.local(NOW + 593841.026))
        self.assertEqual(calls[0][4:], ["--from", "aia-limits", "--kind", "message"])
        self.collect(cfg, NOW + 600)                             # same percents — nothing repeat
        self.assertEqual(len(self.calls()), 2)
        self.rem.update(current_weekly_remaining_percent=0)      # 100%
        self.collect(cfg, NOW + 900)
        calls = self.calls()
        self.assertEqual(len(calls), 3)
        self.assertIn("100.0% (порог 100%) — подписка исчерпана", calls[2][3])
        # the week window resets to a new resets_at with 0% used
        self.rem.update(current_weekly_remaining_percent=100, weekly_remains_time=600000000)
        self.collect(cfg, NOW + 1200)
        calls = self.calls()
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[3][3], "minimax: окно week сброшено (было 100.0%, стало 0.0%)")

    def test_a_failed_send_is_retried_on_the_next_poll(self):
        cfg = self.cfg(notify_pct=[90])
        self.rem.update(current_weekly_remaining_percent=5)      # 95% >= 90
        open(os.path.join(self.tmp, "aimost-fail"), "w").close()
        self.collect(cfg, NOW)
        self.assertEqual(len(self.calls()), 1)                   # attempted, failed
        os.unlink(os.path.join(self.tmp, "aimost-fail"))
        self.collect(cfg, NOW + 300)
        calls = self.calls()
        self.assertEqual(len(calls), 2)                          # retried and delivered
        self.assertIn("week 95.0% (порог 90%)", calls[1][3])
        self.collect(cfg, NOW + 600)
        self.assertEqual(len(self.calls()), 2)                   # now marked fired

    def test_an_empty_notify_role_sends_nothing(self):
        cfg = self.cfg(notify_role="")
        self.rem.update(current_weekly_remaining_percent=0)      # 100%
        self.collect(cfg, NOW)
        self.assertEqual(self.calls(), [])

    def test_the_thresholds_are_configurable(self):
        cfg = self.cfg(notify_pct=[50])
        self.rem.update(current_interval_remaining_percent=40, current_weekly_remaining_percent=40)  # 60% each
        self.collect(cfg, NOW)
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertIn("60.0% (порог 50%)", calls[0][3])


class StopFailure(FakeAimost):
    def setUp(self):
        super().setUp()
        self.config({"limits": {"notify_role": "watcher-role", "notify_cooldown": 600}}, user=True)
        self.sid = "11111111-2222-3333-4444-555555555555"
        p = recipe.path("dev-1")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump({"version": 1, "name": "dev-1", "session_id": self.sid, "cwd": self.project,
                       "agent": "devops-1", "launcher": "claude-minimax", "kind": "interactive"}, f)

    def data(self, **kw):
        d = {"hook_event_name": "StopFailure", "session_id": self.sid, "cwd": self.project,
             "error": "rate_limit", "error_details": "quota exhausted", "last_assistant_message": ""}
        d.update(kw)
        return d

    def test_a_limit_stop_is_reported_once_and_a_cooldown_applies(self):
        hooks.stop_failure(self.data())
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:4], ["inbox", "put", "watcher-role",
                                        "dev-1 встала по лимиту: rate_limit (подписка minimax)"])
        self.assertEqual(calls[0][4:], ["--from", "dev-1", "--kind", "message"])
        hooks.stop_failure(self.data())                          # same role+error within the cooldown
        self.assertEqual(len(self.calls()), 1)
        # after the cooldown
        p = os.path.join(os.environ["AIA_DATA_DIR"], "limit-stops.json")
        with open(p) as f:
            d = json.load(f)
        for k in d:
            d[k] -= 1000
        with open(p, "w") as f:
            json.dump(d, f)
        hooks.stop_failure(self.data())
        self.assertEqual(len(self.calls()), 2)

    def test_non_limit_errors_are_silent_and_a_quota_text_counts(self):
        hooks.stop_failure(self.data(error="overloaded", error_details="server busy"))
        hooks.stop_failure(self.data(error="authentication_failed", error_details="key rejected"))
        self.assertEqual(self.calls(), [])
        hooks.stop_failure(self.data(error="unknown", error_details="usage limit reached for this week"))
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("dev-1 встала по лимиту: unknown (подписка minimax)", self.calls()[0][3])

    def test_empty_notify_role_and_missing_recipe_still_report_the_role_name(self):
        self.config({"limits": {"notify_role": ""}}, user=True)
        hooks.stop_failure(self.data())
        self.assertEqual(self.calls(), [])
        self.config({"limits": {"notify_role": "watcher-role", "notify_cooldown": 0}}, user=True)
        hooks.stop_failure(self.data(session_id="unknown-sid", cwd="/tmp/my-role"))
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(self.calls()[0][3].startswith("my-role встала по лимиту: rate_limit"))

    def test_the_hook_cli_dispatches_stop_failure_and_exits_zero(self):
        old_in = sys.stdin
        sys.stdin = io.StringIO(json.dumps(self.data()))
        out, err = io.StringIO(), io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(err):
                rc = hooks.main(["stop-failure"])
        finally:
            sys.stdin = old_in
        self.assertEqual((rc, out.getvalue()), (0, ""))
        self.assertEqual(len(self.calls()), 1)

    def test_the_plugin_declares_the_stop_failure_hook(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json")) as f:
            h = json.load(f)
        self.assertIn("StopFailure", h["hooks"])
        cmd = h["hooks"]["StopFailure"][0]["hooks"][0]
        self.assertEqual(cmd["command"], "${CLAUDE_PLUGIN_ROOT}/bin/aia-hook stop-failure")
        self.assertEqual(cmd["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
