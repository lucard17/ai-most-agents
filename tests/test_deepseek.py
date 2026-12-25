"""aia.deepseek — the key source (the same order as bin/claude-deepseek) and the balance call, against a fake HTTP server.
The key in these tests is a made-up marker; it must appear in no output, log or error."""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from helpers import Isolated

from aia import deepseek

KEY = "sk-test-MARKER-1234"


class Fake(BaseHTTPRequestHandler):
    seen: list = []
    body = {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "99.00"},
                                                    {"currency": "USD", "total_balance": "12.34"}]}
    code = 200

    def do_GET(self):
        Fake.seen.append((self.path, self.headers.get("Authorization")))
        b = json.dumps(Fake.body).encode()
        self.send_response(Fake.code)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


class Case(Isolated):
    def setUp(self):
        super().setUp()
        os.environ.pop("DEEPSEEK_API_KEY", None)
        self.addCleanup(os.environ.pop, "DEEPSEEK_API_KEY", None)
        saved = {k: os.environ.pop(k) for k in list(os.environ) if k.lower().endswith("_proxy")}   # the fake server is local
        self.addCleanup(os.environ.update, saved)
        self.addCleanup(os.environ.pop, "MY_DS_KEY", None)
        Fake.seen, Fake.code = [], 200
        Fake.body = {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "99.00"},
                                                             {"currency": "USD", "total_balance": "12.34"}]}
        self.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=lambda: self.srv.serve_forever(poll_interval=0.01), daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = "http://127.0.0.1:%d/user/balance" % self.srv.server_address[1]

    def keyfile(self, text):
        p = os.path.join(self.tmp, "keys.env")
        with open(p, "w") as f:
            f.write(text)
        return p


class Balance(Case):
    def test_the_usd_balance_is_read_with_a_bearer_key(self):
        self.assertEqual(deepseek.balance_usd(KEY, self.url), 12.34)
        self.assertEqual(Fake.seen, [("/user/balance", "Bearer " + KEY)])

    def test_failures_give_none_and_say_nothing_of_the_key(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), self.assertNoLogs(level=logging.DEBUG):
            Fake.code = 401
            self.assertIsNone(deepseek.balance_usd(KEY, self.url))
            Fake.code, Fake.body = 200, {"balance_infos": [{"currency": "CNY", "total_balance": "1"}]}
            self.assertIsNone(deepseek.balance_usd(KEY, self.url))        # no USD account
            Fake.body = {"balance_infos": [{"currency": "USD", "total_balance": "nan-ish"}]}
            self.assertIsNone(deepseek.balance_usd(KEY, self.url))
            self.assertIsNone(deepseek.balance_usd(KEY, "http://127.0.0.1:9/none", timeout=1))   # nothing listens
            self.assertIsNone(deepseek.balance_usd("", self.url))
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        self.assertEqual(len(Fake.seen), 3)                               # an empty key never goes out


class Keys(Case):
    def test_nothing_configured_means_no_key(self):
        self.assertEqual(deepseek.find_key(), "")
        self.assertFalse(deepseek.configured())

    def test_the_environment_wins(self):
        self.config({"deepseek": {"key_env": "MY_DS_KEY", "key_file": self.keyfile("K=from-file\n"), "key_var": "K"}}, user=True)
        os.environ["MY_DS_KEY"] = "from-key-env"
        os.environ["DEEPSEEK_API_KEY"] = "from-env"
        self.assertEqual(deepseek.find_key(), "from-env")

    def test_key_env_then_key_file(self):
        self.config({"deepseek": {"key_env": "MY_DS_KEY", "key_file": self.keyfile("K=from-file\n"), "key_var": "K"}}, user=True)
        os.environ["MY_DS_KEY"] = "from-key-env"
        self.assertEqual(deepseek.find_key(), "from-key-env")
        del os.environ["MY_DS_KEY"]
        self.assertEqual(deepseek.find_key(), "from-file")

    def test_the_file_is_read_not_sourced(self):
        p = self.keyfile("# K=comment\nOTHER=x\n$(touch %s/pwned)\nexport K=\"quoted-key\" # note\nK=second\n" % self.tmp)
        self.config({"deepseek": {"key_file": p, "key_var": "K"}}, user=True)
        self.assertEqual(deepseek.find_key(), "quoted-key")               # the first match, quotes dropped
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "pwned")))
        self.config({"deepseek": {"key_file": p, "key_var": "NONE"}}, user=True)
        self.assertEqual(deepseek.find_key(), "")
        self.config({"deepseek": {"key_file": os.path.join(self.tmp, "absent"), "key_var": "K"}}, user=True)
        self.assertEqual(deepseek.find_key(), "")

    def test_a_per_agent_setting_overrides_the_default(self):
        self.config({"deepseek": {"key_file": self.keyfile("K=default-key\nA=agent-key\n"), "key_var": "K"},
                     "agents": {"worker": {"deepseek": {"key_var": "A"}}}}, user=True)
        self.assertEqual(deepseek.find_key(), "default-key")
        self.assertEqual(deepseek.find_key(agent="worker"), "agent-key")
        self.assertEqual(deepseek.find_key(agent="other"), "default-key")
        os.environ["DEEPSEEK_API_KEY"] = "from-env"
        self.assertEqual(deepseek.find_key(agent="worker"), "from-env")   # the environment still wins

    def test_the_key_is_in_no_repr_or_settings_output(self):
        self.config({"deepseek": {"key_file": self.keyfile("K=%s\n" % KEY), "key_var": "K"}}, user=True)
        self.assertEqual(deepseek.find_key(), KEY)
        self.assertNotIn(KEY, json.dumps(deepseek.settings()))
        self.assertTrue(deepseek.configured())


if __name__ == "__main__":
    unittest.main()


class AnyKey(unittest.TestCase):
    """The balance belongs to the account: any configured key reads it, but a session never gets a key it was not given."""

    def test_the_balance_takes_the_first_agent_key_when_there_is_no_default(self):
        cfg = {"agents": {"b": {"deepseek": {"key_env": "KB"}}, "a": {"deepseek": {"key_env": "KA"}}}}
        env = {"KA": "ka", "KB": "kb"}
        self.assertEqual(deepseek.any_key(cfg, env), "ka")
        self.assertEqual(deepseek.find_key(cfg, None, env), "")     # no default: a session without its own gets none
        self.assertEqual(deepseek.find_key(cfg, "zzz", env), "")

    def test_a_default_key_wins_for_the_balance(self):
        cfg = {"deepseek": {"key_env": "KD"}, "agents": {"a": {"deepseek": {"key_env": "KA"}}}}
        self.assertEqual(deepseek.any_key(cfg, {"KA": "ka", "KD": "kd"}), "kd")


class PerAgentTemplate(unittest.TestCase):
    def test_the_key_var_follows_the_agent_name(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("DEEPSEEK_KEY_CHAT_STEWARD=aaa\nDEEPSEEK_KEY_OTHER=bbb\n")
        self.addCleanup(lambda: __import__("os").unlink(f.name))
        cfg = {"deepseek": {"key_file": f.name, "key_var_template": "DEEPSEEK_KEY_{AGENT}"}}
        self.assertEqual(deepseek.find_key(cfg, "chat-steward", {}), "aaa")
        self.assertEqual(deepseek.find_key(cfg, "nobody", {}), "")
        self.assertEqual(deepseek.find_key(cfg, None, {}), "")
