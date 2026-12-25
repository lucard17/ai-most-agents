"""The /api/agent/new and /api/roles handlers of server.py, on a private HTTP server with the data sources stubbed."""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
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

    # session configuration: GET /api/session-config and POST /api/action {action: config|restart ...}
    def cfg_tree(self):
        server.cached = lambda key, ttl, fn: {"groups": [{"items": [{"name": "intree"}, {"name": "far@node", "remote": True, "node": "node"},
                                                                    {"name": "mc", "launcher": "mcode"}]}]} if key == "tree" else fn()

    def get(self, path):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), headers={"Host": "localhost"})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def act(self, body, headers=None):
        req = urllib.request.Request("http://127.0.0.1:%d/api/action" % self.port, json.dumps(body).encode(),
                                     dict({"Content-Type": "application/json", "Host": "localhost"}, **(headers or {})))
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                raw = e.read()
                return e.code, (json.loads(raw) if raw[:1] == b"{" else raw.decode())

    def test_a_second_identical_action_in_flight_is_a_409(self):
        self.cfg_tree()
        gate, started = threading.Event(), threading.Event()

        def slow(argv, t):
            started.set()
            gate.wait(10)
            return 0, "ok"
        actions._run = slow
        self.addCleanup(gate.set)
        body = {"action": "close", "name": "intree", "dry": False}
        st, r = self.act(body)
        self.assertEqual(st, 200)
        self.assertTrue(started.wait(5))
        st2, r2 = self.act(body)
        self.assertEqual(st2, 409)
        self.assertIn("already running", r2["error"])
        gate.set()
        for _ in range(100):                                  # the job ends and releases (name, action)
            st3, _ = self.act({"action": "close", "name": "intree", "dry": False})
            if st3 == 200:
                break
            time.sleep(0.05)
        self.assertEqual(st3, 200)

    def test_session_config_answers_the_engines_show(self):
        self.cfg_tree()
        seen = []
        old = actions.session_show
        actions.session_show = lambda n: seen.append(n) or {"name": n, "keys": {}}
        try:
            st, r = self.get("/api/session-config?name=intree")
        finally:
            actions.session_show = old
        self.assertEqual((st, r, seen), (200, {"name": "intree", "keys": {}}, ["intree"]))

    def test_session_config_refusals(self):
        self.cfg_tree()
        self.assertEqual(self.get("/api/session-config?name=nobody")[0], 404)
        self.assertEqual(self.get("/api/session-config?name=a%20b")[0], 400)
        self.assertEqual(self.get("/api/session-config")[0], 400)
        for n in ("far@node", "mc"):
            st, r = self.get("/api/session-config?name=" + urllib.request.quote(n))
            self.assertEqual(st, 400, n)
            self.assertIn("error", r)

    def test_session_config_without_recipe_is_404(self):
        self.cfg_tree()
        old = actions.session_show
        def boom(n):
            raise LookupError("no recipe")
        actions.session_show = boom
        try:
            st, r = self.get("/api/session-config?name=intree")
        finally:
            actions.session_show = old
        self.assertEqual(st, 404)
        self.assertIn("рецепт", r["error"])

    def test_action_config_runs_session_set_and_dry_writes_nothing(self):
        self.cfg_tree()
        st, r = self.act({"action": "config", "name": "intree", "changes": {"ping.pct": "60", "model": None}, "dry": True})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.calls[-1][1:], ["session", "set", "intree", "ping.pct=60", "model=default", "--json", "--dry"])
        self.assertEqual(registry.recent(server.DB, 5), [])
        st, r = self.act({"action": "config", "name": "intree", "changes": {"ping.pct": "60"}, "dry": False})
        self.assertEqual(st, 200, r)
        self.assertNotIn("--dry", self.calls[-1])
        self.assertEqual(registry.recent(server.DB, 1)[0]["detail"], "keys=ping.pct")

    def test_action_config_bad_input_is_400_and_runs_nothing(self):
        self.cfg_tree()
        for b in [{"action": "config", "name": "intree"}, {"action": "config", "name": "intree", "changes": {"role": "x"}},
                  {"action": "config", "name": "intree", "changes": "model=x"}, {"action": "config", "name": "nobody", "changes": {"model": "x"}},
                  {"action": "config", "name": "mc", "changes": {"model": "x"}}, {"action": "up", "name": "intree", "changes": {"model": "x"}},
                  {"action": "up", "name": "intree", "force": True}, {"action": "restart", "name": "intree", "force": "yes"}]:
            st, r = self.act(b)
            self.assertEqual(st, 400, b)
            self.assertIn("error", r)
        self.assertEqual(self.calls, [])

    def test_action_config_and_force_are_refused_for_remote(self):
        self.cfg_tree()
        for b in [{"action": "config", "name": "far@node", "changes": {"model": "x"}}, {"action": "restart", "name": "far@node", "force": True}]:
            st, r = self.act(b)
            self.assertEqual(st, 400, b)
        self.assertEqual(self.calls, [])

    def test_action_restart_with_force(self):
        self.cfg_tree()
        st, r = self.act({"action": "restart", "name": "intree", "force": True, "dry": False})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.job(r)["rc"], 0)
        self.assertEqual(self.calls[-1][1:], ["restart", "run", "intree", "--force"])

    def test_action_close_with_force_runs_close_force(self):
        self.cfg_tree()
        st, r = self.act({"action": "close", "name": "intree", "force": True, "dry": False})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.job(r)["rc"], 0)
        self.assertEqual(self.calls[-1][1:], ["close", "intree", "--yes", "--force"])

    def job(self, r, wait=10):
        """A long action answers {job}; the result is read from /api/job."""
        self.assertIn("job", r)
        end = time.time() + wait
        while time.time() < end:
            st, j = self.get("/api/job?id=" + r["job"])
            self.assertEqual(st, 200)
            if j["done"]:
                return j
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_long_action_answers_at_once_with_a_job_and_the_result_comes_later(self):
        self.cfg_tree()
        gate = threading.Event()
        actions._run = lambda argv, t: gate.wait(5) and self.calls.append(argv) or (0, "done")
        st, r = self.act({"action": "restart", "name": "intree", "dry": False})
        self.assertEqual(st, 200)
        self.assertEqual(self.get("/api/job?id=" + r["job"])[1], {"done": False})
        gate.set()
        j = self.job(r)
        self.assertEqual((j["rc"], j["out"]), (0, "done"))
        self.assertEqual(self.get("/api/job?id=nope")[0], 404)

    def test_a_bad_long_action_is_a_400_not_a_job(self):
        self.cfg_tree()
        st, r = self.act({"action": "restart", "name": "nobody", "dry": False})
        self.assertEqual(st, 400, r)
        self.assertNotIn("job", r)

    def test_a_crashing_long_action_ends_as_a_failed_job(self):
        self.cfg_tree()
        def boom(argv, t):
            raise subprocess.TimeoutExpired(argv, t)
        actions._run = boom
        st, r = self.act({"action": "restart", "name": "intree", "dry": False})
        self.assertEqual(self.job(r)["rc"], 124)

    def test_mcode_refuses_config_copy_model_changes_and_provider_on_every_path(self):
        self.cfg_tree()
        for extra in ({"action": "config", "changes": {"model": "x"}}, {"action": "copy", "to": "x"}, {"action": "compact"}, {"action": "forget"},
                      {"action": "up", "force": True}, {"action": "restart", "model": "m-x"},
                      {"action": "up", "model": "m-x"}, {"action": "up", "changes": {"model": "x"}}, {"action": "restart", "provider": "claude"}):
            st, r = self.act(dict({"name": "mc"}, **extra))
            self.assertEqual(st, 400, extra)
            self.assertIn("mcode", r["error"])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.get("/api/session-config?name=mc")[0], 400)

    def test_mcode_up_restart_and_close_are_allowed(self):
        self.cfg_tree()
        for body in ({"action": "up", "name": "mc", "dry": False}, {"action": "restart", "name": "mc", "force": True, "dry": False},
                     {"action": "close", "name": "mc", "force": True, "dry": False}):
            st, r = self.act(body)
            self.assertEqual(st, 200, (body, r))
            self.assertEqual(self.job(r)["rc"], 0)
        self.assertEqual(self.calls, [[actions.AIA, "up", "mc"],
                                      [actions.AIA, "restart", "run", "mc", "--force"],
                                      [actions.AIA, "close", "mc", "--yes", "--force"]])

    def test_config_answer_carries_written_keys_through(self):
        self.cfg_tree()
        answer = {"applied": {}, "restart": [], "now": [], "written": ["ping.pct"], "errors": {"cwd": "no directory"}}
        actions._run = lambda argv, t: self.calls.append(argv) or (1, json.dumps(answer))
        st, r = self.act({"action": "config", "name": "intree", "changes": {"ping.pct": "60", "cwd": "/nope"}, "dry": False})
        self.assertEqual(st, 200, r)
        self.assertEqual(r["result"]["written"], ["ping.pct"])
        self.assertEqual(r["result"]["errors"], {"cwd": "no directory"})

    def test_action_foreign_origin_is_refused(self):
        self.cfg_tree()
        st, r = self.act({"action": "config", "name": "intree", "changes": {"model": "x"}}, {"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(self.calls, [])

    def test_provider_models_endpoint_answers_json(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/provider-models" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            d = json.loads(resp.read())
        self.assertIsInstance(d, dict)
        req = urllib.request.Request("http://127.0.0.1:%d/api/provider-defaults" % self.port, headers={"Host": "localhost"})
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIsInstance(json.loads(resp.read()), dict)


if __name__ == "__main__":
    unittest.main()
