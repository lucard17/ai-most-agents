"""The /api/agent/new and /api/roles handlers of server.py, on a private HTTP server with the data sources stubbed."""
import json, os, shutil, sqlite3, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server
from collectors import actions, registry

_CFG = tempfile.mkdtemp()
_ROLES = tempfile.mkdtemp()
with open(os.path.join(_ROLES, "builder.md"), "w") as f:
    f.write("---\ndescription: Builds\n---\n")
with open(os.path.join(_CFG, "config.json"), "w") as f:
    json.dump({"tab": {"agent_dirs": [_ROLES]}}, f)
_OLD = None


def setUpModule():
    global _OLD
    _OLD = os.environ.get("AIA_CONFIG_HOME")
    os.environ["AIA_CONFIG_HOME"] = _CFG


def tearDownModule():
    if _OLD is None:
        os.environ.pop("AIA_CONFIG_HOME", None)
    else:
        os.environ["AIA_CONFIG_HOME"] = _OLD


class Api(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.calls = []
        self.saved = (server.DB, server.cached, server.sess_index, server.tmux_items, actions._run)
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.cached = lambda key, ttl, fn: {"groups": [{"items": [{"name": "intree"}]}]} if key == "tree" else fn()
        server.sess_index = lambda: {"insess": {}}
        server.tmux_items = lambda idx: [{"name": "inwindow"}]
        actions._run = lambda argv, t: self.calls.append(argv) or (0, "ok")
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.DB, server.cached, server.sess_index, server.tmux_items, actions._run = self.saved
        shutil.rmtree(self.d)

    def post(self, body):
        req = urllib.request.Request("http://127.0.0.1:%d/api/agent/new" % self.port, json.dumps(body).encode(), {"Content-Type": "application/json", "Host": "localhost"})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_roles(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/roles" % self.port, headers={"Host": "localhost"})
        self.assertEqual(json.loads(urllib.request.urlopen(req).read()), [{"name": "builder", "description": "Builds"}])

    def test_dry_is_the_default_when_absent(self):
        st, r = self.post({"kind": "dir", "name": "fresh", "dir": self.d})
        self.assertEqual(st, 200)
        self.assertEqual(self.calls, [])
        self.assertIn("aia tab open fresh", r["cmd"])

    def test_confirm_runs(self):
        st, r = self.post({"kind": "dir", "name": "fresh", "dir": self.d, "dry": False})
        self.assertEqual((st, r["rc"], len(self.calls)), (200, 0, 1))

    def test_taken_is_tree_sessions_and_windows(self):
        for n in ("intree", "insess", "inwindow"):
            st, r = self.post({"kind": "dir", "name": n, "dir": self.d})
            self.assertEqual(st, 400, n)
            self.assertIn("занято", r["error"])

    def test_bad_input_is_400(self):
        for b in [{"kind": "dir", "name": "x;ls", "dir": self.d}, {"kind": "dir", "name": "fresh", "dir": "/nonexistent-dir-for-test"},
                  {"kind": "role", "name": "fresh", "role": "nope"}, {"kind": "other", "name": "fresh"}, {"kind": "dir", "name": "fresh", "dir": self.d, "provider": "evil"}]:
            st, r = self.post(b)
            self.assertEqual(st, 400, b)
            self.assertIn("error", r)
        self.assertEqual(self.calls, [])

    def test_new_with_model_shows_it_in_the_dry_command(self):
        st, r = self.post({"kind": "dir", "name": "fresh", "dir": self.d, "model": "m-x"})
        self.assertEqual(st, 200, r)
        self.assertIn("-- --model m-x", r["cmd"])
        self.assertIn("-- --model m-x", r["out"])
        self.assertEqual(self.calls, [])

    def test_provider_models_endpoint_answers_json(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/provider-models" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            d = json.loads(resp.read())
        self.assertIsInstance(d, dict)


if __name__ == "__main__":
    unittest.main()
