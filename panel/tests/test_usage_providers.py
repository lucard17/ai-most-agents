"""The /api/usage-providers route and its collector: spend by provider/family from the usage database, read-only;
no database or an old schema is an empty breakdown; a bad days parameter is a 400."""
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
        ("d1", "fb", "b", 0, T - 10, None, "user", 100000, 1000, 0, 0, 20000, "deepseek-flash", "deepseek", "deepseek"),
        ("c1", "fc", "c", 0, T - 300, None, "user", 10, 5, 0, 0, 0, "claude-opus", "claude", "claude"),
    ]
    c.executemany("INSERT INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()


class Collector(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "u.db")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_no_database_is_an_empty_breakdown(self):
        v = U.data(3, os.path.join(self.d, "none.db"), now=T)
        self.assertEqual(v["days"], 3)
        self.assertEqual((v["providers"], v["families"], v["total"]["requests"]), ([], [], 0))
        json.dumps(v)

    def test_days_are_clamped(self):
        self.assertEqual(U.data(0, self.p)["days"], 1)
        self.assertEqual(U.data(99, self.p)["days"], 30)

    def test_reads_providers_and_families_read_only(self):
        make_db(self.p)
        v = U.data(3, self.p, now=T)
        by = {p["provider"]: p for p in v["providers"]}
        self.assertEqual(set(by), {"minimax", "deepseek", "claude"})
        self.assertEqual((by["minimax"]["requests"], by["minimax"]["subagent_requests"], by["minimax"]["sessions"]), (2, 1, 1))
        self.assertEqual(by["minimax"]["models"], [{"model": "claude-x", "requests": 2}])
        self.assertNotIn("cost_usd", by["minimax"])
        self.assertIn("cost_usd", by["deepseek"])
        self.assertIn("output_cost_usd", by["deepseek"])
        self.assertGreater(by["deepseek"]["output_cost_usd"], 0)
        self.assertLessEqual(by["deepseek"]["output_cost_usd"], by["deepseek"]["cost_usd"])
        self.assertNotIn("output_cost_usd", by["minimax"])               # claude-x is unpriced
        self.assertEqual([f["family"] for f in v["families"]], ["deepseek", "minimax", "claude"])   # by share: priced weights first
        self.assertEqual([p["provider"] for p in v["providers"]], ["deepseek", "minimax", "claude"])
        self.assertEqual(v["total"]["requests"], 4)
        self.assertEqual(v["total"]["subagent_requests"], 1)
        self.assertAlmostEqual(sum(p["share_pct"] for p in v["providers"]), 100.0)
        json.dumps(v)

    def test_an_old_schema_is_an_empty_breakdown_not_an_error(self):
        c = sqlite3.connect(self.p)
        c.executescript("CREATE TABLE events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL,"
                        " waker TEXT, inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER, model TEXT);")
        c.execute("PRAGMA user_version = 2")
        c.commit(); c.close()
        v = U.data(3, self.p, now=T)
        self.assertEqual((v["providers"], v["families"], v["total"]["requests"]), ([], [], 0))


class Route(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, server.cusageprov.data)
        server.cached = lambda key, ttl, fn: fn()
        self.seen = []
        server.cusageprov.data = lambda days: self.seen.append(days) or {"days": days, "generated": T, "providers": [{"provider": "minimax"}],
                                                                         "families": [], "total": {"requests": 1}}
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, self.server.cusageprov.data = self.saved

    def get(self, qs=""):
        req = urllib.request.Request("http://127.0.0.1:%d/api/usage-providers%s" % (self.port, qs), headers={"Host": "localhost"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_route_answers_the_providers_view(self):
        st, body = self.get("?days=7")
        self.assertEqual(st, 200)
        self.assertEqual(body["days"], 7)
        self.assertEqual(body["providers"][0]["provider"], "minimax")
        self.assertEqual(self.seen, [7])

    def test_default_and_clamped_days(self):
        self.get()
        self.assertEqual(self.seen[-1], 3)
        self.get("?days=99")
        self.assertEqual(self.seen[-1], 30)
        self.get("?days=0")
        self.assertEqual(self.seen[-1], 1)

    def test_bad_days_is_400(self):
        st, body = self.get("?days=x")
        self.assertEqual(st, 400)
        self.assertEqual(body, "bad days")
        self.assertEqual(self.seen, [])

    def test_provider_sessions_route_answers_the_live_sessions_by_provider(self):
        old_tree, old_fn = self.server.build_tree, self.server.actions.provider_sessions
        tree = {"groups": [{"name": "g", "items": [{"name": "alpha"}]}]}
        seen = []
        self.server.build_tree = lambda: tree
        self.server.actions.provider_sessions = lambda t: seen.append(t) or {"go": ["alpha"]}
        try:
            req = urllib.request.Request("http://127.0.0.1:%d/api/provider-sessions" % self.port,
                                         headers={"Host": "localhost"})
            with urllib.request.urlopen(req) as r:
                st, body = r.status, json.loads(r.read())
        finally:
            self.server.build_tree, self.server.actions.provider_sessions = old_tree, old_fn
        self.assertEqual((st, body, seen), (200, {"go": ["alpha"]}, [tree]))


if __name__ == "__main__":
    unittest.main()
