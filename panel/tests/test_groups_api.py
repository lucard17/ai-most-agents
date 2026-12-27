"""POST /api/groups with rev: a save made on categories someone else already changed is refused with 409 and the current
categories (so the page re-reads and applies its change again) instead of overwriting the other change."""
import json, os, sqlite3, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server
from collectors import registry


class Api(unittest.TestCase):
    def setUp(self):
        self.saved = (server.DB, server.cached)
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.cached = lambda key, ttl, fn: {"groups": [{"items": [{"name": "a"}, {"name": "b"}]}]} if key == "tree" else fn()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.DB, server.cached = self.saved

    def get(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/groups" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def post(self, body):
        req = urllib.request.Request("http://127.0.0.1:%d/api/groups" % self.port, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Host": "localhost"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_a_save_on_a_stale_rev_is_refused_with_the_current_categories(self):
        g0 = self.get()
        self.assertTrue(g0.get("rev"))
        st, _ = self.post({"order": ["g"], "assign": {"a": "g"}, "rank": ["a", "b"], "rev": g0["rev"]})
        self.assertEqual(st, 200)
        g1 = self.get()
        self.assertNotEqual(g1["rev"], g0["rev"])
        st, body = self.post({"order": ["g", "h"], "assign": {"a": "g", "b": "h"}, "rank": ["a", "b"], "rev": g0["rev"]})
        self.assertEqual(st, 409)
        self.assertIn("error", body)
        self.assertEqual(body["groups"]["assign"], {"a": "g"})            # актуальные категории — чтобы применить правку заново
        self.assertEqual(body["groups"]["rev"], g1["rev"])
        cur = self.get()
        self.assertEqual(cur["order"], ["g"])                            # отказ ничего не изменил
        st, _ = self.post({"order": ["g", "h"], "assign": {"a": "g", "b": "h"}, "rank": ["a", "b"], "rev": cur["rev"]})
        self.assertEqual(st, 200)
        self.assertEqual(self.get()["assign"], {"a": "g", "b": "h"})

    def test_a_save_without_a_rev_still_replaces_as_before(self):
        st, _ = self.post({"order": ["g"], "assign": {"a": "g"}})
        self.assertEqual(st, 200)
        self.assertEqual(self.get()["assign"], {"a": "g"})

    def test_an_invalid_save_is_still_400(self):
        st, body = self.post({"order": ["g"], "assign": {"a": "zzz"}})
        self.assertEqual(st, 400)
        self.assertIn("error", body)


if __name__ == "__main__":
    unittest.main()
