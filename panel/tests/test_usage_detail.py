"""The /api/usage-provider route and its collector: one subscription in detail (models, days, peak / off-peak
money). Read-only; no database is an empty view; bad arguments are 400."""
import json, os, shutil, sqlite3, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import usage_providers as U
from aia import usage

T = 1_800_000_000


def make_db(path):
    c = sqlite3.connect(path)
    c.executescript(usage.SCHEMA)
    c.execute("PRAGMA user_version = %d" % usage.SCHEMA_VERSION)
    rows = [
        ("m1", "fa", "a", 0, T - 100, None, "user", 100, 10, 0, 0, 0, "claude-x", "minimax", "minimax"),
        ("m2", "fa", "a", 0, T - 50, 50.0, "user", 100, 10, 0, 0, 0, "claude-x", "minimax", "minimax"),
        ("m3", "fa", "a", 1, T - 40, 10.0, "user", 50, 5, 0, 0, 0, "claude-x", "minimax", "minimax"),
        ("g1", "fb", "b", 0, T - 10, None, "user", 100000, 1000, 0, 0, 20000, "deepseek-v4.1-flash", "go", "go"),
        ("g2", "fb", "b", 0, T - 200, None, "user", 100000, 1000, 0, 0, 20000, "deepseek-v4.1-flash", "go", "go"),
    ]
    c.executemany("INSERT INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()


class Collectors(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "u.db")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_provider_detail_lists_models_and_days_with_the_peak_split(self):
        make_db(self.p)
        v = U.provider("go", 3, self.p, now=T, cfg={})
        self.assertEqual((v["provider"], v["requests"], v["sessions"]), ("go", 2, 1))
        self.assertEqual([m["model"] for m in v["models"]], ["deepseek-v4.1-flash"])
        self.assertIn("cost_usd", v)
        self.assertAlmostEqual(v["cost_usd"], v["peak_cost_usd"] + v["offpeak_cost_usd"], places=9)
        self.assertEqual(len(v["by_day"]), 1)
        self.assertEqual(v["by_day"][0]["requests"], 2)
        self.assertIn("output_cost_usd", v)
        self.assertAlmostEqual(v["output_cost_usd"], sum(m.get("output_cost_usd", 0.0) for m in v["models"]), places=9)
        json.dumps(v)
        # a provider with no events is an empty view, not an error
        empty = U.provider("nope", 3, self.p, now=T, cfg={})
        cut = U.provider("go", 3, self.p, now=T, cfg={"limits": {"providers": {"go": {"source": "go", "anchor": T - 100}}}})
        self.assertEqual((cut["requests"], cut["anchor"]), (1, T - 100))
        self.assertEqual((empty["requests"], empty["models"], empty["by_day"]), (0, [], []))
        self.assertNotIn("cost_usd", empty)

    def test_provider_without_database_is_empty_and_days_are_clamped(self):
        v = U.provider("go", 99, os.path.join(self.d, "none.db"), now=T, cfg={})
        self.assertEqual((v["days"], v["requests"]), (30, 0))
        self.assertEqual(U.provider("go", 0, self.p, cfg={})["days"], 1)


class Routes(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, server.cusageprov.provider)
        server.cached = lambda key, ttl, fn: fn()
        self.seen = []
        server.cusageprov.provider = lambda alias, days: self.seen.append((alias, days)) or {
            "provider": alias, "days": days, "models": [], "by_day": []}
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, self.server.cusageprov.provider = self.saved

    def get(self, path, qs=""):
        req = urllib.request.Request("http://127.0.0.1:%d%s%s" % (self.port, path, qs), headers={"Host": "localhost"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_provider_route_passes_alias_and_days(self):
        st, body = self.get("/api/usage-provider", "?alias=go&days=7")
        self.assertEqual(st, 200)
        self.assertEqual(body["provider"], "go")
        self.assertEqual(self.seen, [("go", 7)])
        self.get("/api/usage-provider", "?alias=go")
        self.assertEqual(self.seen[-1], ("go", 3))
        self.get("/api/usage-provider", "?alias=go&days=99")
        self.assertEqual(self.seen[-1], ("go", 30))

    def test_provider_route_bad_alias_or_days_is_400(self):
        for qs in ("?alias=", "?alias=a%2Fb", "?alias=go%3Cscript", "?alias=go&days=x"):
            st, _ = self.get("/api/usage-provider", qs)
            self.assertEqual(st, 400, qs)
        self.assertEqual(self.seen, [])

    def test_the_removed_compare_route_is_a_404(self):
        st, _ = self.get("/api/usage-compare", "?days=7")
        self.assertEqual(st, 404)
