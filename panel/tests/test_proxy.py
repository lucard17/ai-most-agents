"""The /api/proxy route and its collector: the panel serves what `aia proxy status --json` sees (the proxy's
GET /__status). Not running — running: false with enabled and listen; an unexpected failure is a field, never an
exception and never a key."""
import json, os, sys, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import proxy as P

T = 1_797_700_000.0
CFG = {"proxy_failover": {"enabled": True, "providers": ["go-a", "go-b"], "listen": "127.0.0.1:8788", "fallback": "deepseek",
                          "daily_usd": 5}}
STATUS = {"listen": "127.0.0.1:8788", "enabled": True,
          "providers": {"go-a": {"state": "closed", "fails_in_window": 0, "open_for": 0},
                        "go-b": {"state": "open", "fails_in_window": 3, "open_for": 42}},
          "fallback": "deepseek", "key": "found", "today_usd": 0.0123, "daily_usd": 5.0, "paused": False}


class Collector(unittest.TestCase):
    def test_a_running_proxy_status_passes_through_with_running_true(self):
        got = P.data(cfg=CFG, fetch=lambda listen: STATUS if listen == "127.0.0.1:8788" else None, now=T)
        self.assertTrue(got["running"])
        self.assertEqual(got["providers"]["go-b"]["state"], "open")
        self.assertEqual((got["key"], got["today_usd"], got["daily_usd"], got["paused"]), ("found", 0.0123, 5.0, False))
        self.assertEqual(got["at"], int(T))
        json.dumps(got)

    def test_not_running_keeps_enabled_and_listen_of_the_config(self):
        got = P.data(cfg=CFG, fetch=lambda listen: None, now=T)
        self.assertEqual(got, {"at": int(T), "running": False, "enabled": True, "listen": "127.0.0.1:8788"})

    def test_a_disabled_config_is_not_running_and_disabled(self):
        got = P.data(cfg={"proxy_failover": {"enabled": False}}, fetch=lambda listen: None, now=T)
        self.assertEqual((got["running"], got["enabled"], got["listen"]), (False, False, "127.0.0.1:8788"))

    def test_a_failing_fetch_is_not_running(self):
        def boom(listen):
            raise OSError("connection refused")
        self.assertFalse(P.data(cfg=CFG, fetch=boom, now=T)["running"])

    def test_a_broken_config_is_an_error_name(self):
        got = P.data(cfg=["not-a-dict"], fetch=lambda listen: STATUS, now=T)
        self.assertEqual(got["running"], False)
        self.assertIn("error", got)


class Route(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, server.cproxy.data)
        server.cached = lambda key, ttl, fn: fn()
        server.cproxy.data = lambda: {"at": int(T), "running": True, "enabled": True, "listen": "127.0.0.1:8788",
                                      "providers": STATUS["providers"], "fallback": "deepseek", "key": "found",
                                      "today_usd": 0.0123, "daily_usd": 5.0, "paused": False}
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, self.server.cproxy.data = self.saved

    def test_proxy_route_answers_the_status(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/proxy" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as r:
            got = json.loads(r.read())
        self.assertTrue(got["running"])
        self.assertEqual(got["providers"]["go-b"]["state"], "open")
        self.assertEqual(got["today_usd"], 0.0123)

    def test_a_failing_collector_is_still_a_json_answer(self):
        self.server.cproxy.data = lambda: {"at": int(T), "running": False, "error": "RuntimeError"}
        req = urllib.request.Request("http://127.0.0.1:%d/api/proxy" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as r:
            self.assertEqual(json.loads(r.read()), {"at": int(T), "running": False, "error": "RuntimeError"})

    def test_a_foreign_host_is_refused(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/proxy" % self.port, headers={"Host": "evil.example"})
        try:
            urllib.request.urlopen(req)
            self.fail("must refuse")
        except urllib.error.HTTPError as e:
            with e:
                self.assertEqual(e.code, 403)


if __name__ == "__main__":
    unittest.main()
