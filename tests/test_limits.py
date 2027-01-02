"""aia.limits — subscription limits against fake HTTP servers, a fake tesla-slot, snapshots and a journal.
Keys in these tests are made-up markers; none may appear in a row, an error text or the CLI output."""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import logging
import os
import sqlite3
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from helpers import Isolated

from aia import limits

KEY = "sk-test-LIMITS-MARKER-1"
KEY_B = "sk-test-LIMITS-MARKER-2"
NOW = 1797700000.0


class Fake(BaseHTTPRequestHandler):
    routes: dict = {}
    seen: list = []

    def do_GET(self):
        auth = self.headers.get("Authorization")
        Fake.seen.append((self.path, auth))
        route = Fake.routes.get(self.path)
        if callable(route):
            route = route(auth)
        code, body = route if route else (404, {"error": "not found"})
        b = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


class Case(Isolated):
    def setUp(self):
        super().setUp()
        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.lower().endswith("_proxy")}   # the fakes are local
        self.addCleanup(os.environ.update, saved)
        for k in ("MINIMAX_API_KEY", "MINIMAX_B_API_KEY", "DEEPSEEK_API_KEY"):
            os.environ.pop(k, None)
            self.addCleanup(os.environ.pop, k, None)
        Fake.routes, Fake.seen = {}, []
        self.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=lambda: self.srv.serve_forever(poll_interval=0.01), daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.key_path = self.write("key.txt", KEY)
        self.helper = self.write("helper.sh", '#!/bin/sh\ncat "%s"\n' % self.key_path, mode=0o755)

    def write(self, rel: str, text: str, mode: int = 0o644) -> str:
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def helper_profile(self, name: str, helper: str = None):
        """A provider profile whose apiKeyHelper prints the test key (or another helper script)."""
        self.provider(name, apiKeyHelper=helper or (self.helper + " " + name))

    def row(self, rows, alias):
        return next(r for r in rows if r["alias"] == alias)


class Subscriptions(unittest.TestCase):
    def test_families_come_from_launchers_preset_and_family(self):
        cfg = {"providers": {"claude": "claude", "go": "claude-go", "minimax": "claude-minimax",
                             "minimax-b": "claude-minimax-b", "work": "claude-work"},
               "minimax": {"key_var": "MINIMAX_SUB_KEY"},
               "minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"},
               "work": {"family": "claude"},
               "limits": {"jev": {"journal": "/tmp/nowhere"}}}
        subs = {s["alias"]: s for s in limits.subscriptions(cfg)}
        self.assertEqual(subs["claude"]["family"], "claude")
        self.assertEqual(subs["go"]["family"], "go")
        self.assertEqual(subs["minimax"]["family"], "minimax")
        self.assertEqual(subs["minimax-b"]["family"], "minimax")
        self.assertEqual(subs["work"]["family"], "claude")
        self.assertEqual(subs["jev"]["family"], "jev")

    def test_jev_is_a_row_only_when_its_journal_is_configured(self):
        self.assertEqual([s["alias"] for s in limits.subscriptions({"providers": {"claude": "claude"}})], ["claude"])
        rows = limits.subscriptions({"providers": {"claude": "claude"}, "limits": {"jev": {"journal": "/tmp/x"}}})
        self.assertEqual([s["alias"] for s in rows], ["claude", "jev"])

    def test_explicit_providers_configure_the_list_and_the_sources(self):
        cfg = {"providers": {"claude": "claude", "go": "claude-go", "tesla": "claude-tesla"},
               "limits": {"providers": {
                   "go": {"source": "go"},
                   "tesla": "tesla",
                   "local": {"source": "local", "url": "http://127.0.0.1:8091/health"},
                   "jev": {"source": "jev", "journal": "/tmp/x", "price_usd_per_1m": 0.5}}}}
        subs = {s["alias"]: s for s in limits.subscriptions(cfg)}
        self.assertEqual(sorted(subs), ["go", "jev", "local", "tesla"])
        self.assertNotIn("claude", subs)                      # not listed — not polled and not shown
        self.assertEqual((subs["go"]["family"], subs["go"]["launcher"]), ("go", "claude-go"))
        self.assertEqual(subs["local"]["options"]["url"], "http://127.0.0.1:8091/health")
        self.assertEqual(subs["tesla"]["options"], {})

    def test_two_subscriptions_of_one_source_keep_their_own_provider_objects(self):
        cfg = {"providers": {"minimax": "claude-minimax", "minimax-b": "claude-minimax-b"},
               "minimax": {"key_var": "MINIMAX_SUB_KEY"},
               "minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"},
               "limits": {"providers": {"minimax": {"source": "minimax"},
                                        "minimax-b": {"source": "minimax"}}}}
        subs = {s["alias"]: s for s in limits.subscriptions(cfg)}
        self.assertEqual((subs["minimax"]["provider"], subs["minimax"]["launcher"]), ("minimax", "claude-minimax"))
        self.assertEqual((subs["minimax-b"]["family"], subs["minimax-b"]["provider"], subs["minimax-b"]["launcher"]),
                         ("minimax", "minimax-b", "claude-minimax-b"))

    def test_entry_options_beat_the_family_options(self):
        cfg = {"limits": {"local": {"url": "http://legacy/health"}, "jev": {"journal": "/legacy"},
                          "providers": {"local": {"source": "local", "url": "http://entry/health"},
                                        "jev": {"source": "jev", "journal": "/tmp/entry", "price_usd_per_1m": 0.1}}}}
        subs = {s["alias"]: s for s in limits.subscriptions(cfg)}
        self.assertEqual(limits._so(cfg, subs["local"], "local")["url"], "http://entry/health")
        self.assertEqual(limits._so(cfg, subs["jev"], "jev")["journal"], "/tmp/entry")
        self.assertEqual(limits._so(cfg, subs["jev"], "jev")["price_usd_per_1m"], 0.1)


class Minimax(Case):
    def test_windows_are_used_percent_and_resets_from_ms(self):
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=%s\n" % KEY)
        Fake.routes["/v1/token_plan/remains"] = (200, {"model_remains": [
            {"model_name": "general", "current_interval_remaining_percent": 97,
             "current_weekly_remaining_percent": 87, "remains_time": 11018396, "weekly_remains_time": 593841026}]})
        cfg = {"providers": {"minimax": "claude-minimax"},
               "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
               "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}
        rows = limits.collect(cfg, refresh=True, now=NOW)
        r = self.row(rows, "minimax")
        self.assertEqual((r["family"], r["source"], r["status"]), ("minimax", "quota", "ok"))
        self.assertEqual(r["windows"], [
            {"key": "5h", "used_percent": 3.0, "resets_at": int(NOW + 11018396 / 1000)},
            {"key": "week", "used_percent": 13.0, "resets_at": int(NOW + 593841026 / 1000)}])
        self.assertIn(("/v1/token_plan/remains", "Bearer " + KEY), Fake.seen)
        self.assertNotIn(KEY, json.dumps(rows))

    def test_a_providers_own_proxy_goes_with_the_request(self):
        from unittest import mock
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=%s\n" % KEY)
        folder = os.path.join(self.tmp, "providers")
        os.environ["AIA_PROVIDERS_DIR"] = folder
        self.write("providers/minimax/proxy", "http://127.0.0.1:1108\n")
        Fake.routes["/v1/token_plan/remains"] = (200, {"model_remains": [
            {"model_name": "general", "current_interval_remaining_percent": 97}]})
        cfg = {"providers": {"minimax": "claude-minimax"},
               "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
               "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}
        seen = []
        orig = limits.http._get_json

        def fake(url, key="", timeout=limits.TIMEOUT, direct=False, proxy=""):
            seen.append(proxy)
            return orig(url, key, timeout=timeout, direct=True)

        with mock.patch.object(limits.http, "_get_json", side_effect=fake):
            rows = limits.collect(cfg, refresh=True, now=NOW)
        self.assertEqual(self.row(rows, "minimax")["status"], "ok")
        self.assertEqual(seen, ["http://127.0.0.1:1108"])

    def test_a_second_subscription_uses_its_own_key_and_preset(self):
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=%s\nMINIMAX_SUB_KEY_B=%s\n" % (KEY, KEY_B))
        Fake.routes["/v1/token_plan/remains"] = lambda auth: (200, {"model_remains": [
            {"model_name": "general",
             "current_interval_remaining_percent": 97 if auth == "Bearer " + KEY else 60,
             "current_weekly_remaining_percent": 87 if auth == "Bearer " + KEY else 50}]})
        cfg = {"providers": {"minimax": "claude-minimax", "minimax-b": "claude-minimax-b"},
               "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
               "minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"},
               "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}
        rows = limits.collect(cfg, refresh=True, now=NOW)
        a, b = self.row(rows, "minimax"), self.row(rows, "minimax-b")
        self.assertEqual((a["family"], b["family"]), ("minimax", "minimax"))
        self.assertEqual([w["used_percent"] for w in a["windows"]], [3.0, 13.0])
        self.assertEqual([w["used_percent"] for w in b["windows"]], [40.0, 50.0])
        self.assertIn(("Bearer " + KEY_B), [auth for _, auth in Fake.seen])

    def test_the_provider_environment_variable_wins(self):
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=file-key\n")
        Fake.routes["/v1/token_plan/remains"] = (200, {"model_remains": [
            {"model_name": "general", "current_interval_remaining_percent": 90}]})
        os.environ["MINIMAX_B_API_KEY"] = KEY_B
        cfg = {"providers": {"minimax-b": "claude-minimax-b"},
               "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
               "minimax-b": {"preset": "minimax"},
               "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}
        limits.collect(cfg, refresh=True, now=NOW)
        self.assertEqual(Fake.seen[-1][1], "Bearer " + KEY_B)

    def test_the_provider_folder_key_is_read_first_and_an_empty_one_is_no_key(self):
        folder = os.path.join(self.tmp, "providers")
        os.environ["AIA_PROVIDERS_DIR"] = folder
        self.write("providers/minimax-b/key", KEY_B + "\n", 0o600)
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=file-key\n")
        Fake.routes["/v1/token_plan/remains"] = (200, {"model_remains": [
            {"model_name": "general", "current_interval_remaining_percent": 90}]})
        os.environ["MINIMAX_B_API_KEY"] = "env-key"
        cfg = {"providers": {"minimax-b": "claude-minimax-b"},
               "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
               "minimax-b": {"preset": "minimax"},
               "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "minimax-b")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(Fake.seen[-1][1], "Bearer " + KEY_B)      # the folder wins over the environment
        self.assertNotIn(KEY_B, json.dumps(r))
        self.write("providers/minimax-b/key", " \n", 0o600)          # empty file: back to the old order
        limits.collect(cfg, refresh=True, now=NOW)
        self.assertEqual(Fake.seen[-1][1], "Bearer env-key")

    def test_http_error_and_missing_key_are_rows_not_raises(self):
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=%s\n" % KEY)
        Fake.routes["/v1/token_plan/remains"] = (401, {"error": "unauthorized"})
        cfg = {"providers": {"minimax": "claude-minimax"},
               "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
               "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "minimax")
        self.assertEqual((r["status"], r["error"]), ("error", "HTTP 401"))
        self.assertNotIn(KEY, json.dumps(r))
        cfg["minimax"]["key_var"] = "MISSING_VAR"
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "minimax")
        self.assertEqual(r["status"], "error")
        self.assertIn("MISSING_VAR", r["error"])


class DeepSeek(Case):
    def test_the_balance_uses_the_per_agent_key(self):
        keys = self.write("keys.env", "DEEPSEEK_KEY_MP_DEPLOYER=%s\n" % KEY)
        Fake.routes["/user/balance"] = (200, {"is_available": True, "balance_infos": [
            {"currency": "CNY", "total_balance": "99.00"}, {"currency": "USD", "total_balance": "4.70"}]})
        cfg = {"providers": {"deepseek": "claude-deepseek"},
               "deepseek": {"key_file": keys, "key_var_template": "DEEPSEEK_KEY_{AGENT}"},
               "agents": {"deployer": {"deepseek": {"key_var": "DEEPSEEK_KEY_MP_DEPLOYER"}}},
               "limits": {"deepseek": {"url": self.base + "/user/balance"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "deepseek")
        self.assertEqual((r["status"], r["source"]), ("ok", "balance"))
        self.assertEqual(r["balances"], [{"currency": "USD", "amount": 4.7}])
        self.assertIn(("/user/balance", "Bearer " + KEY), Fake.seen)

    def test_no_usd_account_is_an_error(self):
        keys = self.write("keys.env", "DEEPSEEK_KEY_X=%s\n" % KEY)
        Fake.routes["/user/balance"] = (200, {"balance_infos": [{"currency": "CNY", "total_balance": "1"}]})
        cfg = {"providers": {"deepseek": "claude-deepseek"},
               "deepseek": {"key_file": keys, "key_var_template": "DEEPSEEK_KEY_{AGENT}"},
               "agents": {"x": {"deepseek": {"key_var": "DEEPSEEK_KEY_X"}}},
               "limits": {"deepseek": {"url": self.base + "/user/balance"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "deepseek")
        self.assertEqual(r["status"], "error")
        self.assertIn("USD", r["error"])


class Go(Case):
    def test_windows_come_from_the_profile_key(self):
        self.helper_profile("go")
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "ok", "percent": 1, "resetsAt": "2026-12-19T14:56:46.000Z"},
            "weekly": {"status": "ok", "percent": 38, "resetsAt": "2026-12-21T00:00:00.000Z"},
            "monthly": {"status": "ok", "percent": 19, "resetsAt": "2027-01-16T04:44:19.000Z"}}})
        cfg = {"providers": {"go": "claude-go"}, "limits": {"go": {"url": self.base + "/inference/go/v1/usage"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "go")
        self.assertEqual((r["status"], r["source"]), ("ok", "usage"))
        self.assertEqual([(w["key"], w["used_percent"]) for w in r["windows"]],
                         [("5h", 1.0), ("week", 38.0), ("month", 19.0)])
        self.assertEqual(r["windows"][0]["resets_at"], 1797692206)   # 2026-12-19T14:56:46Z
        self.assertIn(("/inference/go/v1/usage", "Bearer " + KEY), Fake.seen)

    def test_a_status_other_than_ok_is_a_note(self):
        self.helper_profile("go")
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "limited", "percent": 100, "resetsAt": "2026-12-19T14:56:46Z"}}})
        cfg = {"providers": {"go": "claude-go"}, "limits": {"go": {"url": self.base + "/inference/go/v1/usage"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "go")
        self.assertEqual(r["status"], "ok")
        self.assertIn("5h: status limited", r["notes"])

    def test_a_failing_helper_never_shows_its_key(self):
        bad = self.write("bad.sh", '#!/bin/sh\ncat "%s"\necho "boom" >&2\nexit 1\n' % self.key_path, mode=0o755)
        self.helper_profile("go", helper=bad)
        cfg = {"providers": {"go": "claude-go"}, "limits": {"go": {"url": self.base + "/inference/go/v1/usage"}}}
        with self.assertNoLogs(level=logging.DEBUG):
            r = self.row(limits.collect(cfg, refresh=True, now=NOW), "go")
        self.assertEqual(r["status"], "error")
        self.assertIn("boom", r["error"])
        self.assertNotIn(KEY, r["error"] + json.dumps(r))

    def test_no_profile_is_an_error(self):
        cfg = {"providers": {"go": "claude-go"}, "limits": {"go": {"url": self.base + "/inference/go/v1/usage"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "go")
        self.assertEqual((r["status"], r["error"]), ("error", "no provider profile"))

    def test_a_providers_own_proxy_goes_with_its_own_key(self):
        from unittest import mock
        self.helper_profile("go")
        self.helper_profile("go-b")
        pdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "go-b")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "proxy"), "w") as f:
            f.write("http://127.0.0.1:1108\n")
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "ok", "percent": 1, "resetsAt": "2026-12-19T14:56:46.000Z"}}})
        cfg = {"providers": {"go": "claude-go", "go-b": "claude-go-b"},
               "go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "m"},
               "go-b": {"preset": "go"},
               "limits": {"providers": {"go": {"source": "go", "url": self.base + "/inference/go/v1/usage"},
                                        "go-b": {"source": "go", "url": self.base + "/inference/go/v1/usage"}}}}
        seen = []
        orig = limits.http._get_json

        def fake(url, key="", timeout=limits.TIMEOUT, direct=False, proxy=""):
            seen.append(proxy)
            return orig(url, key, timeout=timeout, direct=True)

        with mock.patch.object(limits.http, "_get_json", side_effect=fake):
            rows = limits.collect(cfg, refresh=True, now=NOW)
        self.assertEqual([self.row(rows, a)["status"] for a in ("go", "go-b")], ["ok", "ok"])
        self.assertEqual(seen, ["", "http://127.0.0.1:1108"])

    def test_get_json_builds_an_opener_with_the_given_proxy(self):
        from unittest import mock
        with mock.patch.object(limits.urllib.request, "build_opener") as bo:
            opener = mock.Mock()
            opener.open.side_effect = OSError("boom")
            bo.return_value = opener
            data, err = limits.http._get_json("http://example.invalid/u", "k", proxy="http://127.0.0.1:1108", attempts=1)
        self.assertEqual((data, err), (None, "OSError"))
        handler = bo.call_args[0][0]
        self.assertEqual((handler.proxies["http"], handler.proxies["https"]),
                         ("http://127.0.0.1:1108", "http://127.0.0.1:1108"))


class Kodik(Case):
    def test_balance_is_rubles_from_v1_me(self):
        self.helper_profile("kodik")
        Fake.routes["/v1/me"] = (200, {"org": {"credit_balance": 123.45}})
        cfg = {"providers": {"kodik": "claude-kodik"}, "limits": {"kodik": {"url": self.base + "/v1/me"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "kodik")
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["balances"], [{"currency": "RUB", "amount": 123.45}])

    def test_unauthorized_is_reported(self):
        self.helper_profile("kodik")
        Fake.routes["/v1/me"] = (401, {"error": "unauthorized"})
        cfg = {"providers": {"kodik": "claude-kodik"}, "limits": {"kodik": {"url": self.base + "/v1/me"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "kodik")
        self.assertEqual((r["status"], r["error"]), ("error", "HTTP 401"))
        self.assertNotIn(KEY, json.dumps(r))


class ClaudeSnapshot(Case):
    def snap(self, name: str, data: dict) -> str:
        d = os.path.join(self.tmp, "run")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "w") as f:
            json.dump(data, f)
        return d

    def test_plain_claude_reads_the_statusline_snapshot(self):
        d = self.snap("claude-usage.json", {"at": int(NOW - 600), "session_id": "s", "model": "m",
                                             "seven_day": {"used_percentage": 9, "resets_at": int(NOW + 3600)}})
        cfg = {"providers": {"claude": "claude"}, "limits": {"claude": {"dir": d}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "claude")
        self.assertEqual((r["status"], r["source"], r["at"]), ("ok", "statusline", int(NOW - 600)))
        self.assertEqual(r["windows"], [{"key": "week", "used_percent": 9.0, "resets_at": int(NOW + 3600)}])
        self.assertNotIn("stale", r)

    def test_another_subscription_reads_its_own_snapshot(self):
        d = self.snap("claude-usage-claude-work.json", {"at": int(NOW), "launcher": "claude-work",
                                                         "five_hour": {"used_percentage": 42, "resets_at": int(NOW + 60)}})
        self.snap("claude-usage.json", {"at": int(NOW), "five_hour": {"used_percentage": 1}})
        cfg = {"providers": {"work": "claude-work"}, "work": {"family": "claude"}, "limits": {"claude": {"dir": d}}}
        rows = limits.collect(cfg, refresh=True, now=NOW)
        r = self.row(rows, "work")
        self.assertEqual((r["family"], r["status"]), ("claude", "ok"))
        self.assertEqual([(w["key"], w["used_percent"]) for w in r["windows"]], [("5h", 42.0)])

    def test_an_old_snapshot_is_stale(self):
        d = self.snap("claude-usage.json", {"at": int(NOW - 3 * 3600), "seven_day": {"used_percentage": 9}})
        cfg = {"providers": {"claude": "claude"}, "limits": {"claude": {"dir": d}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "claude")
        self.assertTrue(r.get("stale"))
        self.assertIn("180 min old", " ".join(r["notes"]))

    def test_a_snapshot_of_another_launcher_and_a_missing_one_are_errors(self):
        d = self.snap("claude-usage.json", {"at": int(NOW), "launcher": "claude-other",
                                             "seven_day": {"used_percentage": 9}})
        cfg = {"providers": {"claude": "claude"}, "limits": {"claude": {"dir": d}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "claude")
        self.assertEqual(r["status"], "error")
        self.assertIn("claude-other", r["error"])
        os.remove(os.path.join(d, "claude-usage.json"))
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "claude")
        self.assertEqual(r["status"], "error")
        self.assertIn("claude-usage.json", r["error"])


class Codex(Case):
    SID = "11111111-2222-3333-4444-555555555555"

    def iso(self, ts: float) -> str:
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def setup_codex(self, roles=("cx-role",), mapped=None):
        wl = "version = 1\n"
        for r in roles:
            wl += '\n[[entry]]\nname = "%s"\nadapter = "codex"\nargs = ["-C", "%s"]\n' % (r, self.tmp)
        os.environ["AIA_CODEX_WAKE_LIST"] = self.write("wake.list", wl)
        os.environ["AIA_CODEX_SESSIONS"] = self.write("codex-sessions.json", json.dumps(mapped or {"cx-role": self.SID}))
        self.root = os.environ["AIA_CODEX_ROOT"] = os.path.join(self.tmp, "codex-root")
        os.makedirs(os.path.join(self.root, "2026", "12", "19"), exist_ok=True)
        return {}

    def rollout(self, name, events):
        p = os.path.join(self.root, "2026", "12", "19", "rollout-2026-12-19T23-00-00-%s.jsonl" % name)
        with open(p, "w") as f:
            for e in events:
                f.write(json.dumps(e) + "\n")
        return p

    def token_count(self, at, primary=None, secondary=None, plan="prolite"):
        rl = {"limit_id": "codex", "limit_name": None, "primary": primary, "secondary": secondary,
              "credits": {"has_credits": False, "unlimited": False, "balance": "0"}, "plan_type": plan}
        return {"timestamp": self.iso(at), "type": "event_msg", "payload": {"type": "token_count", "info": {}, "rate_limits": rl}}

    def cfg(self, cx, extra=None):
        c = {"limits": {"providers": {"codex": dict({"source": "codex"}, **(extra or {}))}}, "codex": cx}
        return c

    def test_windows_come_from_the_newest_rollout_token_count(self):
        cx = self.setup_codex()
        self.rollout(self.SID, [
            {"timestamp": self.iso(NOW - 1200), "type": "event_msg", "payload": {"type": "task_started"}},
            self.token_count(NOW - 900, primary={"used_percent": 1.0, "window_minutes": 10080, "resets_at": int(NOW + 100000)}),
            self.token_count(NOW - 300, primary={"used_percent": 12.5, "window_minutes": 10080, "resets_at": int(NOW + 100000)},
                              secondary={"used_percent": 3.0, "window_minutes": 300, "resets_at": int(NOW + 7200)}),
        ])
        r = self.row(limits.collect(self.cfg(cx), refresh=True, now=NOW), "codex")
        self.assertEqual((r["status"], r["source"], r["at"]), ("ok", "codex", int(NOW - 300)))
        self.assertEqual(r["windows"], [
            {"key": "week", "used_percent": 12.5, "resets_at": int(NOW + 100000)},
            {"key": "5h", "used_percent": 3.0, "resets_at": int(NOW + 7200)}])
        self.assertIn("plan prolite", " ".join(r["notes"]))
        self.assertNotIn("stale", r)

    def test_the_newest_snapshot_across_roles_wins_and_an_old_one_is_stale(self):
        cx = self.setup_codex(roles=("cx-role", "cx-two"),
                              mapped={"cx-role": self.SID, "cx-two": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"})
        self.rollout(self.SID, [self.token_count(NOW - 500, primary={"used_percent": 40.0, "window_minutes": 10080})])
        self.rollout("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                     [self.token_count(NOW - 3 * 3600, primary={"used_percent": 9.0, "window_minutes": 10080})])
        r = self.row(limits.collect(self.cfg(cx), refresh=True, now=NOW), "codex")
        self.assertEqual(r["windows"][0]["used_percent"], 40.0)
        self.assertNotIn("stale", r)
        os.unlink(os.path.join(self.root, "2026", "12", "19",
                               "rollout-2026-12-19T23-00-00-%s.jsonl" % self.SID))
        r = self.row(limits.collect(self.cfg(cx), refresh=True, now=NOW), "codex")
        self.assertEqual(r["windows"][0]["used_percent"], 9.0)
        self.assertTrue(r.get("stale"))
        self.assertIn("180 min old", " ".join(r["notes"]))

    def test_an_unknown_window_is_named_after_its_minutes(self):
        cx = self.setup_codex()
        self.rollout(self.SID, [self.token_count(NOW - 60, primary={"used_percent": 5.0, "window_minutes": 90})])
        r = self.row(limits.collect(self.cfg(cx), refresh=True, now=NOW), "codex")
        self.assertEqual([(w["key"], w["used_percent"], w["resets_at"]) for w in r["windows"]], [("90m", 5.0, None)])

    def test_a_named_role_option_and_missing_sources_are_errors(self):
        cx = self.setup_codex(mapped={"cx-role": self.SID})
        cfg = self.cfg(cx, extra={"role": "cx-role"})
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "codex")
        self.assertEqual(r["status"], "error")
        self.assertIn("no Codex rollout", r["error"])
        self.rollout(self.SID, [{"timestamp": self.iso(NOW - 60), "type": "event_msg", "payload": {"type": "token_count"}}])
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "codex")
        self.assertEqual(r["status"], "error")
        self.assertIn("no Codex rollout", r["error"])
        cfg2 = self.cfg(cx, extra={"role": "nobody"})
        r = self.row(limits.collect(cfg2, refresh=True, now=NOW), "codex")
        self.assertEqual(r["status"], "error")
        self.assertIn("nobody", r["error"])
        bad = self.setup_codex(roles=())
        r = self.row(limits.collect(self.cfg(bad), refresh=True, now=NOW), "codex")
        self.assertEqual(r["status"], "error")
        self.assertIn("no Codex roles", r["error"])


class Tesla(Case):
    STATUS = ("slot 1 any 253952: 2026-12-18 16:07:06 pid=1 claude-tesla\n"
              "slot 2 any 253952: 2026-12-18 15:30:13 pid=2 claude-tesla\n"
              "slot 3 any 253952: free\n"
              "slot windows: any any any (sum 761856, usable pool 1413896)\n"
              "server: running 0, waiting 0, KV 0%\n")

    def test_slots_are_capacity(self):
        cmd = self.write("tesla-slot", "#!/bin/sh\ncat <<'EOF'\n%sEOF\n" % self.STATUS, mode=0o755)
        cfg = {"providers": {"tesla": "claude-tesla"}, "limits": {"tesla": {"cmd": [cmd]}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "tesla")
        self.assertEqual((r["status"], r["source"]), ("ok", "slots"))
        self.assertEqual(r["capacity"], {"total": 3, "used": 2, "free": 1})
        self.assertIn("server: running 0, waiting 0, KV 0%", r["notes"])

    def test_no_tesla_slot_is_an_error(self):
        cfg = {"providers": {"tesla": "claude-tesla"}, "limits": {"tesla": {"cmd": ["/nonexistent/tesla-slot"]}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "tesla")
        self.assertEqual(r["status"], "error")
        self.assertIn("tesla-slot", r["error"])


class LocalAndFlash(Case):
    def test_local_health(self):
        Fake.routes["/health"] = (200, {"ok": True})
        cfg = {"providers": {"local": "claude-local"}, "limits": {"local": {"url": self.base + "/health"}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "local")
        self.assertEqual((r["status"], r["notes"]), ("ok", ["running"]))
        cfg["limits"]["local"] = {}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "local")
        self.assertEqual(r["status"], "unknown")
        self.assertIn("limits.local.url", " ".join(r["notes"]))

    def test_an_unknown_family_is_an_error(self):
        cfg = {"providers": {"weird": "claude-weird"}}
        rows = limits.collect(cfg, refresh=True, now=NOW)
        w = self.row(rows, "weird")
        self.assertEqual(w["status"], "error")
        self.assertIn("unknown family", w["error"])


class Jev(Case):
    def journal(self, month: str, task: str, events: list) -> str:
        root = os.path.join(self.tmp, "journal")
        p = os.path.join(root, month, task, "events.jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            for ev in events:
                f.write(json.dumps(ev) + "\n")
        return root

    def test_spend_comes_from_the_journal(self):
        local = datetime.datetime.fromtimestamp(NOW)
        day = local.replace(hour=0, minute=0, second=0, microsecond=0)
        today_ts = (day + datetime.timedelta(hours=12)).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        month = local.strftime("%Y-%m")
        earlier = day - datetime.timedelta(days=1) if local.day > 1 else day
        early_ts = (earlier + datetime.timedelta(hours=1)).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        root = self.journal(month, "t1", [
            {"ts": today_ts, "ev": "jev", "usage": {"input_tokens": 1000}},
            {"ts": early_ts, "ev": "jev", "usage": {"input_tokens": 2000}},
            {"ts": today_ts, "ev": "jev_error"},
            {"ts": "2026-11-15T10:00:00Z", "ev": "jev", "usage": {"input_tokens": 999999}}])
        cfg = {"providers": {}, "limits": {"jev": {"journal": root, "price_usd_per_1m": 0.042}}}
        rows = limits.collect(cfg, refresh=True, now=NOW)
        r = self.row(rows, "jev")
        self.assertEqual((r["status"], r["source"]), ("ok", "journal"))
        s = r["spend"]
        self.assertEqual((s["today"]["requests"], s["today"]["input_tokens"]), (1, 1000))
        self.assertEqual((s["month"]["requests"], s["month"]["input_tokens"]), (2, 3000))
        self.assertAlmostEqual(s["today"]["amount"], 1000 / 1e6 * 0.042, places=9)
        self.assertAlmostEqual(s["month"]["amount"], 3000 / 1e6 * 0.042, places=9)
        self.assertEqual(s["month_errors"], 1)

    def test_a_missing_journal_is_an_error(self):
        cfg = {"providers": {}, "limits": {"jev": {"journal": os.path.join(self.tmp, "nope")}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "jev")
        self.assertEqual(r["status"], "error")
        self.assertIn("journal", r["error"])


class CacheAndHistory(Case):
    def cfg(self):
        keys = self.write("keys.env", "DEEPSEEK_KEY_X=%s\n" % KEY)
        Fake.routes["/user/balance"] = (200, {"balance_infos": [{"currency": "USD", "total_balance": "1.50"}]})
        return {"providers": {"deepseek": "claude-deepseek"},
                "deepseek": {"key_file": keys, "key_var_template": "DEEPSEEK_KEY_{AGENT}"},
                "agents": {"x": {"deepseek": {"key_var": "DEEPSEEK_KEY_X"}}},
                "limits": {"max_age": 120, "deepseek": {"url": self.base + "/user/balance"}}}

    def test_a_fresh_cache_is_served_and_refresh_polls_again(self):
        cfg = self.cfg()
        limits.collect(cfg, refresh=True, now=NOW)
        self.assertEqual(len(Fake.seen), 1)
        rows = limits.collect(cfg, now=NOW + 30)
        self.assertEqual(len(Fake.seen), 1)
        self.assertEqual(rows[0]["balances"][0]["amount"], 1.5)
        limits.collect(cfg, now=NOW + 121)
        self.assertEqual(len(Fake.seen), 2)
        limits.collect(cfg, refresh=True, now=NOW + 122)
        self.assertEqual(len(Fake.seen), 3)

    def test_a_changed_subscription_list_bypasses_the_cache(self):
        cfg = self.cfg()
        limits.collect(cfg, refresh=True, now=NOW)
        cfg["providers"]["weird"] = "claude-weird"
        rows = limits.collect(cfg, now=NOW + 5)
        self.assertEqual(len(Fake.seen), 2)
        self.assertEqual([r["alias"] for r in rows], ["deepseek", "weird"])

    def test_every_poll_appends_history_and_old_lines_are_trimmed(self):
        cfg = self.cfg()
        old = int(NOW - 2 * 86400)
        with open(limits.history_path(), "a") as f:
            f.write(json.dumps({"at": old, "alias": "deepseek", "family": "deepseek", "status": "ok"}) + "\n")
        limits.collect(cfg, refresh=True, now=NOW)
        with open(limits.history_path()) as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[-1]["b"], {"USD": 1.5})
        saved = limits.store.HISTORY_MAX_BYTES
        limits.store.HISTORY_MAX_BYTES = 1
        try:
            limits._append_history([{"alias": "x", "family": "x", "status": "ok", "windows": [], "balances": []}],
                                   NOW + 10, 1)
        finally:
            limits.store.HISTORY_MAX_BYTES = saved
        with open(limits.history_path()) as f:
            kept = [json.loads(x) for x in f if x.strip()]
        self.assertTrue(all(r["at"] >= NOW - 86400 for r in kept))
        self.assertNotIn(old, [r["at"] for r in kept])


class RetryAndErrors(Case):
    def cfg(self):
        keys = self.write("keys.env", "DEEPSEEK_KEY_X=%s\n" % KEY)
        return {"providers": {"deepseek": "claude-deepseek"},
                "deepseek": {"key_file": keys, "key_var_template": "DEEPSEEK_KEY_{AGENT}"},
                "agents": {"x": {"deepseek": {"key_var": "DEEPSEEK_KEY_X"}}},
                "limits": {"max_age": 120, "deepseek": {"url": self.base + "/user/balance"}}}

    def test_a_transient_network_error_is_retried_with_a_doubling_pause(self):
        from unittest import mock

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return b'{"ok": 1}'

        sleeps = []
        opener = mock.Mock()
        opener.open.side_effect = [ConnectionResetError("reset"), OSError("blip"), Resp()]
        with mock.patch.object(limits.urllib.request, "build_opener", return_value=opener), \
             mock.patch.object(limits.time, "sleep", side_effect=sleeps.append):
            data, err = limits.http._get_json("http://example.invalid/u", "k", pause=0.1)
        self.assertEqual((data, err), ({"ok": 1}, ""))
        self.assertEqual(sleeps, [0.1, 0.2])
        self.assertEqual(opener.open.call_count, 3)

    def test_a_client_error_and_a_bad_answer_are_not_retried(self):
        from unittest import mock

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                return b"not json"

        opener = mock.Mock()
        opener.open.return_value = Resp()
        with mock.patch.object(limits.urllib.request, "build_opener", return_value=opener), \
             mock.patch.object(limits.time, "sleep") as sl:
            self.assertEqual(limits.http._get_json("http://example.invalid/u", attempts=3), (None, "JSONDecodeError"))
        self.assertEqual(opener.open.call_count, 1)
        sl.assert_not_called()
        opener2 = mock.Mock()
        opener2.open.side_effect = limits.urllib.error.HTTPError("http://example.invalid/u", 404, "no", {}, None)
        with mock.patch.object(limits.urllib.request, "build_opener", return_value=opener2), \
             mock.patch.object(limits.time, "sleep") as sl:
            self.assertEqual(limits.http._get_json("http://example.invalid/u", attempts=3), (None, "HTTP 404"))
        self.assertEqual(opener2.open.call_count, 1)
        sl.assert_not_called()

    def test_persistent_failure_gives_the_last_error_name_once_after_all_attempts(self):
        from unittest import mock
        opener = mock.Mock()
        opener.open.side_effect = ConnectionResetError("reset")
        with mock.patch.object(limits.urllib.request, "build_opener", return_value=opener), \
             mock.patch.object(limits.time, "sleep"):
            self.assertEqual(limits.http._get_json("http://example.invalid/u", attempts=3, pause=0), (None, "ConnectionResetError"))
        self.assertEqual(opener.open.call_count, 3)

    def test_failed_polls_keep_last_ok_count_the_streak_and_are_logged(self):
        from unittest import mock
        cfg = self.cfg()
        ok_body = {"balance_infos": [{"currency": "USD", "total_balance": "1.50"}]}
        Fake.routes["/user/balance"] = (200, ok_body)
        with mock.patch.object(limits.http, "RETRY_PAUSE", 0):
            ok = limits.collect(cfg, refresh=True, now=NOW)[0]
            self.assertEqual((ok["status"], ok["last_ok"]), ("ok", int(NOW)))
            self.assertNotIn("error_count", ok)
            Fake.routes["/user/balance"] = (503, {})
            r1 = limits.collect(cfg, refresh=True, now=NOW + 60)[0]
            self.assertEqual((r1["status"], r1["error"], r1["error_count"], r1["error_since"], r1["last_ok"]),
                             ("error", "HTTP 503", 1, int(NOW + 60), int(NOW)))
            r2 = limits.collect(cfg, refresh=True, now=NOW + 120)[0]
            self.assertEqual((r2["error_count"], r2["error_since"], r2["last_ok"]), (2, int(NOW + 60), int(NOW)))
            r3 = limits.collect(cfg, refresh=True, now=NOW + 180)[0]
            self.assertEqual(r3["error_count"], 3)
            with open(limits.history_path()) as f:
                h = [json.loads(x) for x in f if x.strip()][-1]
            self.assertEqual((h["status"], h["e"], h["ec"], h["lo"]), ("error", "HTTP 503", 3, int(NOW)))
            lg = self.log("limits")
            self.assertIn("deepseek: balance error HTTP 503 x1", lg)
            self.assertIn("x3", lg)
            self.assertNotIn("x2", lg)                              # only the first failure and the alert threshold
            txt = limits.text([r3], NOW + 180)
            self.assertIn("error: HTTP 503 x3", txt)
            self.assertIn("last ok", txt)
            Fake.routes["/user/balance"] = (200, ok_body)
            r4 = limits.collect(cfg, refresh=True, now=NOW + 240)[0]
            self.assertEqual((r4["status"], r4["last_ok"]), ("ok", int(NOW + 240)))
            self.assertNotIn("error_count", r4)
            self.assertIn("ok after 3 failed poll(s)", self.log("limits"))
            self.assertNotIn(KEY, self.log("limits"))

    def test_the_history_recovers_the_streak_when_the_cache_is_gone(self):
        from unittest import mock
        cfg = self.cfg()
        ok_body = {"balance_infos": [{"currency": "USD", "total_balance": "1.50"}]}
        Fake.routes["/user/balance"] = (200, ok_body)
        with mock.patch.object(limits.http, "RETRY_PAUSE", 0):
            limits.collect(cfg, refresh=True, now=NOW)
            Fake.routes["/user/balance"] = (503, {})
            limits.collect(cfg, refresh=True, now=NOW + 60)
            limits.collect(cfg, refresh=True, now=NOW + 120)
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(limits.cache_path() + suffix)
                except OSError:
                    pass
            r = limits.collect(cfg, refresh=True, now=NOW + 180)[0]
        self.assertEqual((r["error_count"], r["error_since"], r["last_ok"]), (3, int(NOW + 60), int(NOW)))

    def go_cfg(self):
        self.helper_profile("go")
        return {"providers": {"go": "claude-go"},
                "limits": {"max_age": 120, "go": {"url": self.base + "/inference/go/v1/usage"}}}

    def test_a_failed_poll_keeps_the_last_known_windows_from_the_cache(self):
        from unittest import mock
        cfg = self.go_cfg()
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "ok", "percent": 7, "resetsAt": "2026-12-19T14:56:46Z"},
            "weekly": {"status": "ok", "percent": 30, "resetsAt": "2026-12-21T00:00:00Z"}}})
        ok = self.row(limits.collect(cfg, refresh=True, now=NOW), "go")
        self.assertEqual([(w["key"], w["used_percent"]) for w in ok["windows"]], [("5h", 7.0), ("week", 30.0)])
        self.assertNotIn("stale", ok)
        Fake.routes["/inference/go/v1/usage"] = (503, {})
        with mock.patch.object(limits.http, "RETRY_PAUSE", 0):
            r = self.row(limits.collect(cfg, refresh=True, now=NOW + 60), "go")
            r2 = self.row(limits.collect(cfg, refresh=True, now=NOW + 120), "go")
        self.assertEqual((r["status"], r["error"]), ("error", "HTTP 503"))
        self.assertEqual([(w["key"], w["used_percent"], w.get("resets_at")) for w in r["windows"]],
                         [(w["key"], w["used_percent"], w.get("resets_at")) for w in ok["windows"]])
        self.assertTrue(r["stale"])
        self.assertEqual([w["key"] for w in r2["windows"]], ["5h", "week"])     # carried over a second failure too
        with open(limits.history_path()) as f:
            h = [json.loads(x) for x in f if x.strip()][-1]
        self.assertEqual((h["status"], "w" in h), ("error", False))             # the history line stays bare
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "ok", "percent": 9, "resetsAt": "2026-12-19T15:56:46Z"}}})
        r3 = self.row(limits.collect(cfg, refresh=True, now=NOW + 180), "go")
        self.assertEqual((r3["status"], "stale" in r3, r3["windows"][0]["used_percent"]), ("ok", False, 9.0))

    def test_without_the_cache_a_failed_poll_restores_the_last_known_windows_from_the_history(self):
        from unittest import mock
        cfg = self.go_cfg()
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "ok", "percent": 7, "resetsAt": "2026-12-19T14:56:46Z"}}})
        limits.collect(cfg, refresh=True, now=NOW)
        try:
            os.remove(limits.cache_path())
        except OSError:
            pass
        Fake.routes["/inference/go/v1/usage"] = (503, {})
        with mock.patch.object(limits.http, "RETRY_PAUSE", 0):
            r = self.row(limits.collect(cfg, refresh=True, now=NOW + 60), "go")
        self.assertEqual(r["status"], "error")
        self.assertEqual([(w["key"], w["used_percent"], w.get("resets_at")) for w in r["windows"]],
                         [("5h", 7.0, 1797692206)])
        self.assertTrue(r["stale"])

    def test_a_failed_balance_poll_keeps_the_last_balance(self):
        from unittest import mock
        cfg = self.cfg()
        Fake.routes["/user/balance"] = (200, {"balance_infos": [{"currency": "USD", "total_balance": "1.50"}]})
        limits.collect(cfg, refresh=True, now=NOW)
        Fake.routes["/user/balance"] = (503, {})
        with mock.patch.object(limits.http, "RETRY_PAUSE", 0):
            r = limits.collect(cfg, refresh=True, now=NOW + 60)[0]
        self.assertEqual((r["status"], r["balances"], r["stale"]), ("error", [{"currency": "USD", "amount": 1.5}], True))

    def test_the_alert_threshold_is_configurable(self):
        self.assertEqual(limits.alert_after({"limits": {}}), 3)
        self.assertEqual(limits.alert_after({"limits": {"alert_after": 5}}), 5)
        self.assertEqual(limits.alert_after({"limits": {"alert_after": 0}}), 3)


class Cli(Case):
    def setUp(self):
        super().setUp()
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=%s\n" % KEY)
        Fake.routes["/v1/token_plan/remains"] = (200, {"model_remains": [
            {"model_name": "general", "current_interval_remaining_percent": 97, "current_weekly_remaining_percent": 87}]})
        snap = os.path.join(self.tmp, "run")
        os.makedirs(snap, exist_ok=True)
        with open(os.path.join(snap, "claude-usage.json"), "w") as f:
            json.dump({"at": int(NOW), "seven_day": {"used_percentage": 9, "resets_at": int(NOW + 3600)}}, f)
        self.config({"providers": {"claude": "claude", "minimax": "claude-minimax"},
                     "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
                     "limits": {"claude": {"dir": snap},
                                "minimax": {"url": self.base + "/v1/token_plan/remains"}}}, user=True)
        os.environ["AIA_NOW"] = str(NOW)

    def run_cli(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = limits.main(args)
        return rc, out.getvalue(), err.getvalue()

    def test_json_holds_the_rows_and_no_key(self):
        rc, out, err = self.run_cli(["--json", "--refresh"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["at"], int(NOW))
        rows = {r["alias"]: r for r in data["subscriptions"]}
        self.assertEqual(rows["claude"]["windows"][0]["key"], "week")
        self.assertEqual([(w["key"], w["used_percent"]) for w in rows["minimax"]["windows"]],
                         [("5h", 3.0), ("week", 13.0)])
        self.assertNotIn(KEY, out + err)

    def test_text_names_the_subscription_and_window(self):
        rc, out, err = self.run_cli(["--refresh"])
        self.assertEqual(rc, 0)
        self.assertIn("claude", out)
        self.assertIn("week 9%", out)
        self.assertIn("5h 3%", out)
        self.assertNotIn(KEY, out + err)

    def test_a_bad_argument_exits_2(self):
        rc, out, err = self.run_cli(["--bogus"])
        self.assertEqual(rc, 2)
        self.assertIn("--bogus", err)


class Correlate(Case):
    """limit percent against the subscription's tokens / money: synthetic history lines and a usage database."""

    def cfg(self):
        return {"usage": {"prices": {"deepseek-flash": {"hit": 0.006, "miss": 0.30, "out": 1.20}},
                          "price_aliases": {"deepseek-v4.1-flash": "deepseek-flash"},
                          "off_peak_factor": 0.5, "peak_utc": {"hours": [], "weekdays": []}}}

    def make_db(self, events):
        from aia import usage
        os.makedirs(os.path.dirname(usage.db_path()), exist_ok=True)
        con = sqlite3.connect(usage.db_path())
        con.executescript(usage.SCHEMA)
        con.execute("PRAGMA user_version = %d" % usage.SCHEMA_VERSION)
        for mid, ts, model, inp, out in events:
            con.execute("INSERT INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
                        "VALUES(?,?,?,0,?,NULL,'user',?,?,0,0,0,?,?,?)", (mid, "f", "s", ts, inp, out, model, "go", "go"))
        con.commit()
        con.close()

    def write_hist(self, rows, path=None):
        path = path or limits.history_path()
        with open(path, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        return path

    def run_cli(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = limits.main(args)
        return rc, out.getvalue(), err.getvalue()

    def snapshots(self):
        return [
            {"at": NOW - 3600, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 10, "week": 40},
             "wr": {"5h": 2000, "week": 5000}},
            {"at": NOW - 3500, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 11, "week": 41},
             "wr": {"5h": 2000, "week": 5000}},
            {"at": NOW - 3400, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 0, "week": 43},
             "wr": {"5h": 3000, "week": 5000}},
            {"at": NOW - 3300, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 3, "week": 46},
             "wr": {"5h": 3000, "week": 5000}},
            {"at": NOW - 3200, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 4, "week": 46},
             "wr": {"5h": 3000, "week": 5000}},
        ]

    def events(self):
        # deepseek-flash off-peak (peak hours empty): miss 0.30 / out 1.20 per 1M, x0.5
        return [("e0", NOW - 20000, "deepseek-v4.1-flash", 9_000_000, 9_000_000),
                ("e1", NOW - 3550, "deepseek-v4.1-flash", 1_000_000, 100_000),   # 1.1M tokens, $0.21
                ("e2", NOW - 3450, "deepseek-v4.1-flash", 2_200_000, 0),         # 2.2M, $0.33
                ("e3", NOW - 3350, "deepseek-v4.1-flash", 3_300_000, 0),         # 3.3M, $0.495
                ("e4", NOW - 3250, "deepseek-v4.1-flash", 1_100_000, 0)]         # 1.1M, $0.165

    def test_tokens_and_money_per_percent_of_each_window(self):
        self.write_hist(self.snapshots())
        self.make_db(self.events())
        rep = limits.correlate(self.cfg(), days=14, now=NOW)
        a = rep["aliases"][0]
        self.assertEqual((a["alias"], a["family"], a["snapshots"]), ("go", "go", 5))
        self.assertEqual((a["from"], a["to"]), (NOW - 3600, NOW - 3200))
        w = {x["key"]: x for x in a["windows"]}
        # the fall 11 -> 0 of 5h is a reset: skipped; the 0 -> 3 after it (wr same) counts
        self.assertEqual((w["5h"]["pairs"], w["5h"]["delta_pct"]), (3, 5.0))
        self.assertEqual(w["5h"]["tokens"], 5_500_000)
        self.assertAlmostEqual(w["5h"]["cost_usd"], 0.87, places=9)
        self.assertAlmostEqual(w["5h"]["tokens_per_pct"], 1_100_000.0)
        self.assertAlmostEqual(w["5h"]["usd_per_pct"], 0.174, places=9)
        self.assertAlmostEqual(w["5h"]["r"], 1.0, places=6)
        self.assertTrue(0.99 < w["5h"]["r_usd"] <= 1.0)
        self.assertAlmostEqual(w["5h"]["estimated_window_tokens"], 110_000_000.0)
        self.assertEqual((w["week"]["pairs"], w["week"]["delta_pct"]), (3, 6.0))
        self.assertEqual(w["week"]["tokens"], 6_600_000)
        self.assertAlmostEqual(w["week"]["cost_usd"], 1.035, places=9)
        self.assertAlmostEqual(w["week"]["tokens_per_pct"], 1_100_000.0)
        self.assertAlmostEqual(w["week"]["r"], 1.0, places=6)
        all_tok = 1.1e6 + 2.2e6 +3.3e6 + 1.1e6 + 18e6
        self.assertAlmostEqual(w["week"]["share_of_alias_tokens"], 6.6e6 / all_tok, places=9)
        self.assertEqual(a["latest"], [{"key": "5h", "used_percent": 4.0, "resets_at": 3000},
                                       {"key": "week", "used_percent": 46.0, "resets_at": 5000}])

    def test_a_changed_reset_time_breaks_the_pair_and_a_long_5h_gap_is_skipped(self):
        path = self.write_hist([
            {"at": NOW - 30_000, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 1},
             "wr": {"5h": 100}},
            {"at": NOW - 20_000, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 2},
             "wr": {"5h": 200}},                                       # reset time moved: not a pair
            {"at": NOW - 19_000, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 3},
             "wr": {"5h": 200}},                                       # gap 1000 s: a pair
            {"at": NOW - 500, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 4},
             "wr": {"5h": 200}}])                                      # gap 18500 s: over 5 h, skipped
        self.make_db([("e1", NOW - 19_500, "deepseek-v4.1-flash", 1_000_000, 0),
                      ("e2", NOW - 24_000, "deepseek-v4.1-flash", 1_000_000, 0),
                      ("e3", NOW - 9_000, "deepseek-v4.1-flash", 1_000_000, 0)])
        rep = limits.correlate(self.cfg(), days=14, now=NOW, history=path)
        # only b -> c counts: a -> b has the reset time moved, c -> d is a gap over 5 h
        w = {x["key"]: x for x in rep["aliases"][0]["windows"]}["5h"]
        self.assertEqual(w["pairs"], 1)
        self.assertEqual(w["tokens_per_pct"], 1_000_000.0)
        # without a recorded reset time only a fall skips a pair
        path2 = self.write_hist([
            {"at": NOW - 25_000, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 1}},
            {"at": NOW - 23_000, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 2}},
            {"at": NOW - 1_000, "alias": "go", "family": "go", "status": "ok", "w": {"5h": 3}}], path + ".2")
        rep = limits.correlate(self.cfg(), days=14, now=NOW, history=path2)
        w = {x["key"]: x for x in rep["aliases"][0]["windows"]}["5h"]
        self.assertEqual(w["pairs"], 1)                # the 2000 s gap counts, the 22000 s gap is over 5 h
        self.assertEqual(w["tokens_per_pct"], 1_000_000.0)

    def test_anchor_cuts_the_period_before_it(self):
        self.write_hist(self.snapshots())
        self.make_db(self.events())
        cfg = self.cfg()
        cfg["limits"] = {"providers": {"go": {"source": "go", "anchor": NOW - 3400}}}
        rep = limits.correlate(cfg, days=14, now=NOW)
        a = rep["aliases"][0]
        self.assertEqual((a["anchor"], a["snapshots"], a["from"]), (NOW - 3400, 3, NOW - 3400))
        w = {x["key"]: x for x in a["windows"]}
        self.assertEqual((w["5h"]["pairs"], w["5h"]["tokens"]), (2, 4_400_000))
        self.assertEqual((w["week"]["pairs"], w["week"]["tokens"]), (1, 3_300_000))

    def test_anchors_helper_reads_the_provider_map(self):
        cfg = {"limits": {"providers": {"go": {"source": "go", "anchor": "2026-12-16T04:44:19Z"},
                                        "minimax": {"source": "minimax", "anchor": "bad"},
                                        "jev": "jev"}}}
        self.assertEqual(limits.anchors(cfg), {"go": 1797396259})

    def test_old_repeats_are_compacted_and_change_points_survive(self):
        old = int(NOW - 3 * 86400)
        path = limits.history_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rows = [{"at": old, "alias": "go", "w": {"week": 1}}, {"at": old + 120, "alias": "go", "w": {"week": 1}},
                {"at": old + 240, "alias": "go", "w": {"week": 1}},
                {"at": old + 360, "alias": "go", "w": {"week": 2}},
                {"at": old + 480, "alias": "go", "w": {"week": 2}},
                {"at": int(NOW - 60), "alias": "go", "w": {"week": 2}},
                {"at": int(NOW - 30), "alias": "go", "w": {"week": 2}}]
        with open(path, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        limits._compact_history(path, NOW, full_hours=48)
        with open(path) as f:
            kept = [json.loads(x) for x in f if x.strip()]
        self.assertEqual([r["at"] for r in kept], [old, old + 360, int(NOW - 60), int(NOW - 30)])

    def test_cost_usd_month_gives_the_value_multiple(self):
        self.write_hist([dict(r, w={"5h": r["w"]["5h"], "week": r["w"]["week"], "month": r["w"]["week"]})
                         for r in self.snapshots()])
        self.make_db(self.events())
        cfg = self.cfg()
        cfg["limits"] = {"providers": {"go": {"source": "go", "cost_usd_month": 10}}}
        rep = limits.correlate(cfg, days=14, now=NOW)
        a = rep["aliases"][0]
        self.assertEqual(a["cost_usd_month"], 10.0)
        w = {x["key"]: x for x in a["windows"]}
        self.assertIsNone(w["5h"]["value_multiple"])
        self.assertIsNone(w["week"]["value_multiple"])        # the month window bounds the subscription
        self.assertAlmostEqual(w["month"]["monthly_value_usd"], 17.25, places=6)
        self.assertAlmostEqual(w["month"]["value_multiple"], 1.725, places=6)
        self.assertEqual(limits.costs(cfg), {"go": 10.0})

    def test_a_week_only_subscription_is_extrapolated_to_a_month(self):
        self.write_hist([{"at": NOW - 3600, "alias": "go", "family": "go", "status": "ok", "w": {"week": 10}},
                         {"at": NOW - 3500, "alias": "go", "family": "go", "status": "ok", "w": {"week": 12}}])
        self.make_db([("e1", NOW - 3550, "deepseek-v4.1-flash", 1_000_000, 0)])   # $0.15 off-peak
        cfg = self.cfg()
        cfg["limits"] = {"providers": {"go": {"source": "go", "cost_usd_month": 55}}}
        w = {x["key"]: x for x in limits.correlate(cfg, days=14, now=NOW)["aliases"][0]["windows"]}["week"]
        per_month = 365.25 / 7 / 12
        self.assertAlmostEqual(w["estimated_window_usd"], 7.5, places=9)
        self.assertAlmostEqual(w["monthly_value_usd"], 7.5 * per_month, places=6)
        self.assertAlmostEqual(w["value_multiple"], 7.5 * per_month / 55, places=6)

    def test_no_history_is_an_empty_answer(self):
        rep = limits.correlate(self.cfg(), days=14, now=NOW)
        self.assertEqual(rep["aliases"], [])

    def test_history_line_carries_reset_times_only_when_known(self):
        row = {"alias": "go", "family": "go", "status": "ok",
               "windows": [{"key": "5h", "used_percent": 4.0, "resets_at": 1797728258},
                           {"key": "week", "used_percent": 45.0, "resets_at": None}]}
        h = json.loads(limits._hist_line(row, NOW))
        self.assertEqual(h["w"], {"5h": 4.0, "week": 45.0})
        self.assertEqual(h["wr"], {"5h": 1797728258})
        h2 = json.loads(limits._hist_line(dict(row, windows=[{"key": "5h", "used_percent": 1.0}]), NOW))
        self.assertNotIn("wr", h2)

    def test_cli_json_text_and_bad_argument(self):
        self.write_hist(self.snapshots())
        self.make_db(self.events())
        self.config(self.cfg(), user=True)
        os.environ["AIA_NOW"] = str(NOW)
        rc, out, err = self.run_cli(["correlate", "--json"])
        self.assertEqual(rc, 0)
        rep = json.loads(out)
        self.assertEqual(rep["aliases"][0]["alias"], "go")
        rc, out, err = self.run_cli(["correlate"])
        self.assertEqual(rc, 0)
        self.assertIn("tokens/1%", out)
        self.assertIn("go", out)
        rc, out, err = self.run_cli(["correlate", "--days", "x"])
        self.assertEqual(rc, 2)
        rc, out, err = self.run_cli(["correlate", "--nope"])
        self.assertEqual(rc, 2)


class Anchor(Case):
    """The one anchor date of a subscription (`limits.providers.<alias>.anchor`): parsed into the row and the history."""

    def test_anchor_is_parsed_into_the_row_and_the_history_line(self):
        self.helper_profile("go")
        Fake.routes["/inference/go/v1/usage"] = (200, {"usage": {
            "rolling": {"status": "ok", "percent": 1, "resetsAt": "2026-12-19T14:56:46.000Z"}}})
        cfg = {"providers": {"go": "claude-go"}, "limits": {"providers": {
            "go": {"source": "go", "url": self.base + "/inference/go/v1/usage", "anchor": "2026-12-16T04:44:19Z"}}}}
        r = self.row(limits.collect(cfg, refresh=True, now=NOW), "go")
        self.assertEqual(r["anchor"], 1797396259)
        with open(limits.history_path()) as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertEqual(lines[-1]["an"], 1797396259)

    def test_no_or_bad_anchor_leaves_the_row_without_one(self):
        self.assertEqual(limits._anchor_ts(1700000000), 1700000000)
        self.assertIsNone(limits._anchor_ts("not a date"))
        self.assertIsNone(limits._anchor_ts(None))
        self.assertIsNone(limits._anchor_ts(""))
        row = limits._finish({"alias": "go", "family": "go", "launcher": "claude-go", "options": {"anchor": "nope"}},
                             {"status": "ok"}, NOW)
        self.assertNotIn("anchor", row)
        self.assertNotIn("an", json.loads(limits._hist_line(row, NOW)))
        date_only = limits._anchor_ts("2026-12-16")
        self.assertEqual(datetime.datetime.fromtimestamp(date_only).strftime("%Y-%m-%d %H:%M"), "2026-12-16 00:00")

    def test_plain_subscriptions_without_an_anchor_keep_their_row(self):
        row = limits._finish({"alias": "go", "family": "go", "launcher": "claude-go"},
                             {"status": "ok", "windows": [{"key": "5h", "used_percent": 1, "resets_at": 1797692206}]}, NOW)
        self.assertNotIn("anchor", row)
        self.assertEqual(json.loads(limits._hist_line(row, NOW))["w"], {"5h": 1})


class NotifyAcrossFailedPoll(Case):
    """A failed poll row has no windows: the notify state of its alias must survive it."""

    def poll(self, cfg, used, resets, ok=True):
        win = [{"key": "week", "used_percent": used, "resets_at": resets}] if ok else []
        row = {"alias": "mm", "windows": win} if ok else {"alias": "mm", "status": "error"}
        limits._notify_alerts(cfg, [row], NOW)

    def test_a_failed_poll_neither_repeats_an_alert_nor_hides_a_reset(self):
        sent = []
        orig = limits.deliver.inbox_put
        limits.deliver.inbox_put = lambda role, text, sender="": sent.append(text) or True
        self.addCleanup(setattr, limits.deliver, "inbox_put", orig)
        cfg = {"limits": {"notify_role": "watcher", "notify_pct": [90], "notify_reset": True}}
        self.poll(cfg, 92.0, 1797700000)
        self.assertEqual(len(sent), 1)
        self.poll(cfg, 0, 0, ok=False)                      # failed poll
        self.poll(cfg, 92.0, 1797700000)                    # same usage, same window: nothing new
        self.assertEqual(len(sent), 1)
        self.poll(cfg, 0, 0, ok=False)                      # failed again, the window resets meanwhile
        self.poll(cfg, 1.0, 1798300000)
        self.assertEqual(len(sent), 2)
        self.assertIn("сброшено", sent[1])


class Locking(Case):
    """B2c: one poll at a time (lock `limits`), atomic writes without fixed-pattern temp files."""

    def cfg(self):
        keys = self.write("keys.env", "MINIMAX_SUB_KEY=%s\n" % KEY)
        return {"providers": {"minimax": "claude-minimax"},
                "minimax": {"key_file": keys, "key_var": "MINIMAX_SUB_KEY"},
                "limits": {"minimax": {"url": self.base + "/v1/token_plan/remains"}}}

    def route(self, delay=0.0):
        import time

        def slow(auth):
            time.sleep(delay)
            return (200, {"model_remains": [{"model_name": "g", "current_interval_remaining_percent": 90,
                                              "current_weekly_remaining_percent": 80, "remains_time": 1000,
                                              "weekly_remains_time": 2000}]})
        Fake.routes["/v1/token_plan/remains"] = slow

    def test_two_concurrent_collects_poll_once(self):
        import subprocess
        import sys
        cfg_path = self.write("cfg.json", json.dumps(self.cfg()))
        self.route(delay=1.0)
        code = ("import json,sys; from aia import limits; "
                "limits.collect(json.load(open(sys.argv[1])), refresh=True)")
        env = dict(os.environ, PYTHONPATH=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
        procs = [subprocess.Popen([sys.executable, "-c", code, cfg_path], env=env, stderr=subprocess.PIPE) for _ in range(2)]
        for p in procs:
            p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0)
        hits = [s for s in Fake.seen if s[0] == "/v1/token_plan/remains"]
        self.assertEqual(len(hits), 1, "the second collect waits, sees the fresh cache and does not poll")

    def test_a_busy_lock_returns_the_cache_and_does_not_poll(self):
        import subprocess
        import sys
        cfg = self.cfg()
        self.route()
        first = limits.collect(cfg, refresh=True, now=NOW)
        n = len(Fake.seen)
        src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import sys,time; from aia import locks; l=locks.held('limits',0); l.__enter__(); "
                                   "print('ok',flush=True); time.sleep(30)"],
                                  env=dict(os.environ, PYTHONPATH=src), stdout=subprocess.PIPE)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), b"ok")
        orig = limits.poll.COLLECT_WAIT
        limits.poll.COLLECT_WAIT = 0.2
        self.addCleanup(setattr, limits.poll, "COLLECT_WAIT", orig)
        rows = limits.collect(cfg, refresh=True, now=NOW + 5000)
        self.assertEqual(len(Fake.seen), n, "no second poll while another process polls")
        self.assertEqual(rows, first)

    def test_writes_are_atomic_with_the_same_content_and_leave_no_pid_temp(self):
        cfg = self.cfg()
        self.route()
        rows = limits.collect(cfg, refresh=True, now=NOW)
        with open(limits.cache_path(), encoding="utf-8") as f:
            raw = f.read()
        self.assertEqual(raw, json.dumps({"at": int(NOW), "subscriptions": rows}, ensure_ascii=False))
        with open(limits.history_path(), encoding="utf-8") as f:
            self.assertTrue(f.read().endswith("\n"))
        d = os.path.dirname(limits.cache_path())
        self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp") and "." + str(os.getpid()) + "." in n], [])
        import inspect
        src = inspect.getsource(limits)
        self.assertNotIn('"%s.%d.tmp"', src, "no fixed-pattern temp file in limits")
        limits._write_notify({"a": "ы"})
        with open(limits.notify_path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), json.dumps({"a": "ы"}, ensure_ascii=False))
