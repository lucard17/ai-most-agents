"""context spec — tiers and the budget hook; home spec — the session-start hook. Oracle: context-tiers.test.sh (1, 2, 4)."""

from __future__ import annotations

import io
import json
import os
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import cli_tiers, hooks


def run(fn, *a):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = fn(*a)
    return rc, out.getvalue(), err.getvalue()


class TierWindow(Isolated):
    """A fifth value of a tiers row is the session's context window: it goes into the launch settings as the model's limit."""

    def test_the_fifth_value_is_the_window(self):
        from aia import tiers
        cfg = {"context": {"tiers": [["big", 15, 25, 35, 1000000], ["plain", 20, 35, 50]]}}
        self.assertEqual(tiers.get(cfg, "big"), (15, 25, 35))
        env = json.loads(tiers.settings(cfg, "big"))["env"]
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "15 25 35")
        self.assertNotIn("CLAUDE_CODE_MAX_CONTEXT_TOKENS", json.loads(tiers.settings(cfg, "plain"))["env"])

    def test_a_provider_launcher_keeps_its_own_settings(self):
        """A second --settings replaces the first: the tiers for claude-go must carry go.json (address, key helper, model)."""
        import tempfile
        from aia import tiers
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "go.json"), "w") as f:
            json.dump({"apiKeyHelper": "h go", "model": "m1", "env": {"ANTHROPIC_BASE_URL": "https://p.example/x", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"}}, f)
        old = os.environ.get("AI_DELEGATE_PROVIDERS_DIR")
        os.environ["AI_DELEGATE_PROVIDERS_DIR"] = d
        self.addCleanup(lambda: os.environ.__setitem__("AI_DELEGATE_PROVIDERS_DIR", old) if old is not None else os.environ.pop("AI_DELEGATE_PROVIDERS_DIR", None))
        cfg = {"context": {"tiers": [["big", 15, 25, 35, 1000000]]}}
        got = json.loads(tiers.settings(cfg, "big", "claude-go"))
        self.assertEqual((got["apiKeyHelper"], got["model"]), ("h go", "m1"))
        self.assertEqual(got["env"]["ANTHROPIC_BASE_URL"], "https://p.example/x")
        self.assertEqual(got["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")     # the tiers' window wins over the provider's
        self.assertEqual(got["env"]["AIA_CONTEXT_TIERS"], "15 25 35")
        plain = json.loads(tiers.settings(cfg, "big", "claude"))
        self.assertNotIn("apiKeyHelper", plain)
        self.assertNotIn("apiKeyHelper", json.loads(tiers.settings(cfg, "big", "claude-nosuch")))

    def test_a_bad_window_is_ignored(self):
        from aia import tiers
        cfg = {"context": {"tiers": [["x", 15, 25, 35, "lots"]]}}
        self.assertNotIn("CLAUDE_CODE_MAX_CONTEXT_TOKENS", json.loads(tiers.settings(cfg, "x"))["env"])

    def test_recipe_settings_go_into_the_settings(self):
        from aia import recipe, tiers
        recipe._write({"name": "big", "session_id": "sid-1", "cwd": ".", "agent": None, "kind": "interactive",
                       "args": [], "user_set": [], "settings": {"tiers": [5, 6, 7], "window": 700000}})
        cfg = {"context": {"tiers": [["big", 15, 25, 35, 1000000]]}}
        env = json.loads(tiers.settings(cfg, "big"))["env"]
        self.assertEqual(env["AIA_CONTEXT_TIERS"], "5 6 7")
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "700000")
        self.assertEqual(json.loads(tiers.settings(cfg, "big"))["env"]["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"], "7")

    def test_session_window_recipe_window_is_the_session_source(self):
        from aia import claude, recipe
        recipe._write({"name": "probe", "session_id": SID, "cwd": ".", "agent": None, "kind": "interactive",
                       "args": [], "user_set": [], "settings": {"window": 900000}})
        cfg = {"context": {"tiers": []}, "idle": {"window": 0}}
        self.assertEqual(claude.session_window(cfg, SID, None, 100000, "claude-sonnet-5-5"), (900000, "session"))


def hook(name, stdin):
    old = sys.stdin
    sys.stdin = io.StringIO(stdin if isinstance(stdin, str) else json.dumps(stdin))
    try:
        return run(hooks.main, [name])
    finally:
        sys.stdin = old


def context_of(out: str) -> str:
    if not out.strip():
        return ""
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


class Tiers(Isolated):
    def setUp(self):
        super().setUp()
        self.config({"context": {"tiers": [["review-*", 20, 35, 50], ["review-desk", 10, 15, 30], ["exact", 5, 6, 7]]}})

    def test_settings_listed(self):  # oracle 1
        rc, out, _ = run(cli_tiers.main, ["settings", "review-42"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50",
                                                   "AIA_CONTEXT_TIERS": "20 35 50"}})

    def test_settings_not_listed_is_empty(self):  # oracle 1
        self.assertEqual(run(cli_tiers.main, ["settings", "scout"]), (0, "", ""))
        self.assertEqual(run(cli_tiers.main, ["get", "scout"]), (0, "", ""))
        self.assertEqual(run(cli_tiers.main, ["settings", ""]), (0, "", ""))

    def test_first_match_wins(self):
        self.assertEqual(run(cli_tiers.main, ["get", "review-desk"])[1], "20 35 50\n")

    def test_glob_and_exact(self):
        self.assertEqual(run(cli_tiers.main, ["get", "exact"])[1], "5 6 7\n")
        self.assertEqual(run(cli_tiers.main, ["get", "exactly"])[1], "")
        self.assertEqual(run(cli_tiers.main, ["get", "my-review-1"])[1], "")

    def test_ls(self):
        self.assertEqual(run(cli_tiers.main, ["ls"])[1],
                         "review-*\t20\t35\t50\nreview-desk\t10\t15\t30\nexact\t5\t6\t7\n")

    def test_usage(self):
        self.assertEqual(run(cli_tiers.main, ["bogus"])[0], 2)


class Budget(Isolated):
    def setUp(self):
        super().setUp()
        os.environ["AIA_CONTEXT_TIERS"] = "20 35 50"

    def answer(self, tokens, model="claude-opus-5"):
        self.transcript(SID, [{"type": "assistant", "timestamp": "2026-11-27T10:00:00.000Z", "message": {
            "model": model, "usage": {"input_tokens": 1, "cache_read_input_tokens": tokens - 1,
                                      "cache_creation_input_tokens": 0}}}])

    def fire(self, data=None):
        rc, out, err = hook("budget", data or {"session_id": SID, "hook_event_name": "PostToolUse"})
        self.assertEqual(rc, 0)
        return context_of(out)

    def test_require_crossing_once(self):  # spec scenario: 380k of 1M -> 38 %
        self.answer(380000)
        msg = self.fire()
        self.assertIn("38 %", msg)
        self.assertIn("run /self-compact now", msg)
        self.answer(390000)
        self.assertEqual(self.fire(), "")

    def test_advice_once_then_require(self):
        self.answer(250000)
        msg = self.fire()
        self.assertIn("25 %", msg)
        self.assertIn("plan a /self-compact at the next step boundary", msg)
        self.answer(260000)
        self.assertEqual(self.fire(), "")
        self.answer(360000)
        self.assertIn("run /self-compact now", self.fire())
        self.assertEqual(self.fire(), "")

    def test_below_advice_is_silent_and_resets(self):
        self.answer(100000)
        self.assertEqual(self.fire(), "")
        self.answer(250000)
        self.assertIn("plan a /self-compact", self.fire())
        self.answer(30000)  # after a compaction
        self.assertEqual(self.fire(), "")
        self.answer(250000)
        self.assertIn("plan a /self-compact", self.fire())

    def test_falling_from_require_to_advice_does_not_advise(self):
        self.answer(380000)
        self.fire()
        self.answer(250000)
        self.assertEqual(self.fire(), "")

    def test_silent_without_thresholds(self):
        os.environ.pop("AIA_CONTEXT_TIERS")
        self.answer(900000)
        self.assertEqual(self.fire(), "")

    def test_default_tiers_from_config(self):
        os.environ.pop("AIA_CONTEXT_TIERS")
        self.config({"context": {"default_tiers": [10, 30]}})
        self.answer(150000)
        self.assertIn("plan a /self-compact", self.fire())

    def test_window_1m_for_opus_200k_otherwise(self):
        self.answer(60000, model="claude-opus-5")  # 6 % of 1M
        self.assertEqual(self.fire(), "")
        self.answer(60000, model="claude-sonnet-5")  # 30 % of 200k
        self.assertIn("30 %", self.fire())

    def test_window_of_a_wrapper_model(self):
        # a wrapper that runs claude against another model sets the window; 60k of 172k is 34 %, not 30 % of 200k
        self.proc(os.getpid(), 500, ["python3"])  # the hook runs inside the session: its claude process
        self.proc(500, 1, ["claude"], {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "172000"})
        self.answer(60000, model="local-model")
        self.assertIn("34 %", self.fire())

    def test_recipe_tiers_override_env(self):
        from aia import recipe
        recipe._write({"name": "probe", "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
                       "args": [], "user_set": [], "settings": {"tiers": [40, 60, 80]}})
        self.answer(500000)  # 50 % of opus 1M: env 20/35/50 would require, session 40/60/80 advises
        msg = self.fire()
        self.assertIn("50 %", msg)
        self.assertIn("plan a /self-compact", msg)
        self.assertNotIn("run /self-compact now", msg)

    def test_transcript_path_from_hook_data(self):
        path = os.path.join(self.tmp, "elsewhere.jsonl")
        self.write(path, json.dumps({"type": "assistant", "timestamp": "2026-11-27T10:00:00.000Z", "message": {
            "model": "claude-opus-5", "usage": {"input_tokens": 400000}}}) + "\n")
        self.assertIn("40 %", self.fire({"session_id": SID, "transcript_path": path}))

    def test_never_fails(self):
        for stdin in ("", "not json", "[1, 2]", json.dumps({"session_id": SID, "transcript_path": "/nonexistent"}),
                      json.dumps({"session_id": 5, "transcript_path": 7})):
            rc, out, err = hook("budget", stdin)
            self.assertEqual((rc, out, err), (0, "", ""), stdin)
        os.environ["AIA_CONTEXT_TIERS"] = "garbage"
        self.config({"context": {"default_tiers": ["x", "y"]}})
        self.answer(900000)
        self.assertEqual(hook("budget", {"session_id": SID}), (0, "", ""))
        self.transcript(SID, ["garbage line"])
        self.write(os.path.join(self.tmp, "projects", "p", SID + ".jsonl"), "{{{\n")
        self.assertEqual(hook("budget", {"session_id": SID}), (0, "", ""))


class SessionStart(Isolated):
    def test_pinned_home(self):
        home = os.path.join(self.project, "work", "billing")
        os.makedirs(home)
        self.write(os.path.join(home, "context.md"), "x")
        old = time.time() - 600
        os.utime(os.path.join(home, "context.md"), (old, old))
        self.write(self.pins(SID), "work/billing\n")
        rc, out, _ = hook("session-start", {"session_id": SID, "hook_event_name": "SessionStart"})
        self.assertEqual(rc, 0)
        msg = context_of(out)
        self.assertIn("Work home: " + home, msg)
        self.assertIn("updated 10 min ago", msg)

    def test_pinned_home_without_context(self):
        self.write(self.pins(SID), "work/x\n")
        self.assertIn("context.md: missing", context_of(hook("session-start", {"session_id": SID})[1]))

    def test_no_pin_hint(self):
        msg = context_of(hook("session-start", {"session_id": SID})[1])
        self.assertIn("No work home pinned", msg)
        self.assertIn("aia home set", msg)

    def launcher_hook(self, target):
        os.environ["AIA_HOME_PIN"] = target
        try:
            return hook("session-start", {"session_id": SID})
        finally:
            del os.environ["AIA_HOME_PIN"]

    def test_launcher_home_is_pinned_when_none_exists(self):
        d = os.path.join(self.tmp, "launcher-home")
        rc, out, err = self.launcher_hook(d)
        self.assertEqual(rc, 0, err)
        msg = context_of(out)
        self.assertIn("Work home: " + d, msg)
        self.assertIn("pinned by the launcher's --home", msg)
        self.assertTrue(os.path.isdir(d))
        self.assertEqual(self.read(self.pins(SID)).strip(), d)

    def test_launcher_home_never_overwrites_a_pin(self):
        self.write(self.pins(SID), "work/billing\n")
        other = os.path.join(self.tmp, "other")
        rc, out, _ = self.launcher_hook(other)
        self.assertEqual(rc, 0)
        self.assertIn("work/billing", context_of(out))
        self.assertNotIn("launcher", context_of(out))
        self.assertEqual(self.read(self.pins(SID)).strip(), "work/billing")
        self.assertFalse(os.path.exists(other))

    def test_launcher_home_uncreatable_leaves_the_no_pin_hint(self):
        blocker = os.path.join(self.tmp, "file")
        self.write(blocker, "x")
        rc, out, _ = self.launcher_hook(os.path.join(blocker, "sub"))
        self.assertEqual(rc, 0)
        self.assertIn("No work home pinned", context_of(out))
        self.assertFalse(os.path.exists(self.pins(SID)))

    def test_no_session_id_silent(self):
        self.assertEqual(hook("session-start", "garbage"), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
