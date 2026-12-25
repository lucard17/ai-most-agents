"""The /api/limits route and its collector: the panel serves the rows of aia limits (its cache), an error is a field,
never an exception; the block itself is checked by the static rules of the page."""
import json, os, shutil, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import limits as L

T = 1_797_700_000.0
ROW = {"alias": "minimax", "family": "minimax", "launcher": "claude-minimax", "source": "api", "status": "ok", "error": "",
       "at": T, "fetched_at": T, "windows": [{"key": "5h", "used_percent": 38, "resets_at": T + 3600},
                                             {"key": "week", "used_percent": 9, "resets_at": T + 86400}],
       "balances": [], "notes": []}


class Collector(unittest.TestCase):
    def test_rows_pass_through_with_the_time(self):
        got = L.data(collect=lambda cfg: [ROW], cfg={"providers": {}}, now=T)
        self.assertEqual(got, {"at": int(T), "subscriptions": [ROW]})
        json.dumps(got)

    def test_the_configured_cfg_is_handed_to_the_layer(self):
        seen = []
        L.data(collect=lambda cfg: seen.append(cfg) or [], cfg={"providers": {"claude": "claude"}}, now=T)
        self.assertEqual(seen, [{"providers": {"claude": "claude"}}])

    def test_a_failing_layer_is_an_error_name_and_an_empty_list(self):
        def boom(cfg):
            raise RuntimeError("secret sk-should-not-leak")
        got = L.data(collect=boom, cfg={}, now=T)
        self.assertEqual(got, {"at": int(T), "error": "RuntimeError", "subscriptions": []})
        self.assertNotIn("sk-", json.dumps(got))

    def test_a_non_list_answer_is_an_empty_list(self):
        self.assertEqual(L.data(collect=lambda cfg: {"x": 1}, now=T), {"at": int(T), "subscriptions": []})


class Route(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, server.climits.data)
        server.cached = lambda key, ttl, fn: fn()
        server.climits.data = lambda: {"at": int(T), "subscriptions": [ROW]}
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, self.server.climits.data = self.saved

    def test_limits_route_answers_the_layer_rows(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/limits" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as r:
            got = json.loads(r.read())
        self.assertEqual(got["subscriptions"][0]["alias"], "minimax")
        self.assertEqual(got["subscriptions"][0]["windows"][0]["used_percent"], 38)

    def test_a_failing_collector_is_still_a_json_answer(self):
        self.server.climits.data = lambda: {"at": int(T), "error": "OSError", "subscriptions": []}
        req = urllib.request.Request("http://127.0.0.1:%d/api/limits" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as r:
            self.assertEqual(json.loads(r.read()), {"at": int(T), "error": "OSError", "subscriptions": []})

    def test_a_foreign_host_is_refused(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/limits" % self.port, headers={"Host": "evil.example"})
        try:
            urllib.request.urlopen(req)
            self.fail("must refuse")
        except urllib.error.HTTPError as e:
            with e:
                self.assertEqual(e.code, 403)


class SharedCache(unittest.TestCase):
    """Attention and /api/limits share the cache entry "limits": whichever is asked first, the other still works."""

    def test_limits_route_after_attention_filled_the_cache(self):
        import server
        from collectors import cache
        cache._cache.clear() if hasattr(cache, "_cache") else None
        sent = []

        class H:
            def _send(self, code, body, *a):
                sent.append((code, body))

        orig = L.data
        L.data = lambda *a, **k: {"at": int(T), "subscriptions": [ROW]}
        try:
            server.cached("limits", 30, L.data)            # what the Attention route stores: the dict
            server.get_limits(H(), {})
        finally:
            L.data = orig
        self.assertEqual(sent[0][0], 200)
        self.assertEqual(json.loads(sent[0][1])["subscriptions"], [ROW])


if __name__ == "__main__":
    unittest.main()
