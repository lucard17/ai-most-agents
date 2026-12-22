"""The /api/usage-roles route and its collector: role spend for the «Расходы» tab — the same numbers as
`aia usage report` (per provider $ where a priced model took part and the role's percent of its subscription's
limit windows); read-only over the usage database, empty when it is missing or old, bad days is a 400."""
import json, os, shutil, sqlite3, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import usage_roles as R
from aia import usage

T = 1_800_000_000
HOUR, DAY = 3600, 86400
CFG = {"providers": {"minimax": "claude-minimax", "deepseek": "claude-deepseek"},
       "usage": {"prices": {"deepseek-flash": {"hit": 0.006, "miss": 0.30, "out": 1.20}},
                 "peak_utc": {"hours": [], "weekdays": []}}}


def make_db(path):
    c = sqlite3.connect(path)
    c.executescript(usage.SCHEMA)
    c.execute("PRAGMA user_version = %d" % usage.SCHEMA_VERSION)
    c.executemany("INSERT INTO files(path,sid,side,title) VALUES(?,?,?,?)",
                  [("fa", "a", 0, "alpha"), ("fb", "b", 0, "beta"), ("fc", "c", 0, "gamma")])
    rows = [
        ("m1", "fa", "a", 0, T - 1800, None, "user", 1000, 0, 0, 0, 0, "claude-x", "minimax", "minimax"),
        ("m2", "fa", "a", 0, T - 600, 1200.0, "user", 3000, 0, 0, 0, 0, "claude-x", "minimax", "minimax"),
        ("m3", "fb", "b", 0, T - 500, None, "user", 1000, 0, 0, 0, 0, "claude-x", "minimax", "minimax"),
        ("g1", "fc", "c", 0, T - 400, None, "user", 20000, 1000, 0, 0, 0, "deepseek-flash", "deepseek", "deepseek"),
    ]
    c.executemany("INSERT INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()


class Collector(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "u.db")
        self.hist = os.path.join(self.d, "limits-history.jsonl")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def snapshot(self):
        with open(self.hist, "w") as f:
            f.write(json.dumps({"at": T - 60, "alias": "minimax", "family": "minimax", "status": "ok",
                                "w": {"5h": 10.0, "week": 20.0},
                                "wr": {"5h": T + HOUR, "week": T + 3 * DAY}}) + "\n")

    def test_no_database_is_an_empty_list(self):
        v = R.data(3, os.path.join(self.d, "none.db"), now=T, cfg=CFG, history=self.hist)
        self.assertEqual((v["days"], v["roles"]), (3, []))
        json.dumps(v)

    def test_days_are_clamped(self):
        self.assertEqual(R.data(0, self.p, cfg=CFG)["days"], 1)
        self.assertEqual(R.data(99, self.p, cfg=CFG)["days"], 30)

    def test_roles_carry_money_and_the_percent_of_their_subscriptions_limit(self):
        make_db(self.p)
        self.snapshot()
        v = R.data(14, self.p, now=T, cfg=CFG, history=self.hist)
        by = {r["role"]: r for r in v["roles"]}
        self.assertEqual(set(by), {"alpha", "beta", "gamma"})
        a = by["alpha"]
        self.assertEqual([(p["provider"], p["requests"]) for p in a["providers"]], [("minimax", 2)])
        self.assertNotIn("cost_usd", a)
        self.assertEqual(a["providers"][0]["limit_pct"], {"5h": 8.0, "week": 16.0})
        self.assertEqual(by["beta"]["providers"][0]["limit_pct"], {"5h": 2.0, "week": 4.0})
        # gamma: priced model (deepseek-flash), no limits history for its alias -> $ but no limit_pct
        g = by["gamma"]
        self.assertEqual([p["provider"] for p in g["providers"]], ["deepseek"])
        self.assertAlmostEqual(g["providers"][0]["cost_usd"], 0.0036)
        self.assertAlmostEqual(g["cost_usd"], 0.0036)
        self.assertNotIn("limit_pct", g["providers"][0])
        json.dumps(v)

    def test_without_history_there_is_no_limit_pct_but_the_spend_stays(self):
        make_db(self.p)
        v = R.data(14, self.p, now=T, cfg=CFG, history=os.path.join(self.d, "none.jsonl"))
        self.assertTrue(all("limit_pct" not in p for r in v["roles"] for p in r["providers"]))
        self.assertTrue(any("cost_usd" in r for r in v["roles"]))

    def test_an_old_schema_is_an_empty_list_not_an_error(self):
        c = sqlite3.connect(self.p)
        c.executescript("CREATE TABLE events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL,"
                        " waker TEXT, inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER, model TEXT);")
        c.execute("PRAGMA user_version = 2")
        c.commit(); c.close()
        self.assertEqual(R.data(3, self.p, now=T, cfg=CFG)["roles"], [])


class Route(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, server.cusageroles.data)
        server.cached = lambda key, ttl, fn: fn()
        self.seen = []
        server.cusageroles.data = lambda days: self.seen.append(days) or {
            "days": days, "generated": T, "roles": [{"role": "alpha", "providers": [{"provider": "minimax", "limit_pct": {"5h": 8.0}}]}],
            "total": {"requests": 2}}
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, self.server.cusageroles.data = self.saved

    def get(self, qs=""):
        req = urllib.request.Request("http://127.0.0.1:%d/api/usage-roles%s" % (self.port, qs), headers={"Host": "localhost"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def test_route_answers_roles_and_clamps_days(self):
        st, body = self.get("?days=7")
        self.assertEqual(st, 200)
        self.assertEqual((body["days"], body["roles"][0]["role"]), (7, "alpha"))
        self.assertEqual(self.seen, [7])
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


if __name__ == "__main__":
    unittest.main()
