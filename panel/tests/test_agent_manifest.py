"""The agent card's manifest routes: GET /api/agent/view (the core's `agent.view`) and POST /api/agent/set (the core's
`agent_write.apply_set`, via=panel), on a private HTTP server; the agent folder is a throwaway git repo, never the real one."""
import json, os, shutil, subprocess, sys, tempfile, threading, unittest, unittest.mock as mock, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server
from collectors import actions, manifest

SRC = os.path.join(os.path.dirname(__file__), "..", "..", "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)
from aia import agent_write, locks


def git(*a, cwd):
    subprocess.run(["git"] + list(a), cwd=cwd, check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


class Api(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.cfg = os.path.join(self.root, "cfg")
        self.agents = os.path.join(self.root, "agents")
        os.makedirs(self.cfg)
        os.makedirs(os.path.join(self.agents, "devx"))
        with open(os.path.join(self.cfg, "config.json"), "w") as f:
            json.dump({"agent": {"dirs": [self.agents]}, "tab": {"agent_dirs": []}}, f)
        with open(os.path.join(self.agents, "devx", "agent.json"), "w") as f:
            json.dump({"version": 1, "name": "devx", "description": "d"}, f)
        git("init", "-q", cwd=self.agents)
        git("add", "-A", cwd=self.agents)
        git("commit", "-q", "-m", "init", cwd=self.agents)
        self.env = mock.patch.dict(os.environ, {"AIA_CONFIG_HOME": self.cfg, "AIA_STATE_DIR": os.path.join(self.root, "state"),
                                                "XDG_STATE_HOME": os.path.join(self.root, "state"), "AIA_LOCK_DIR": os.path.join(self.root, "locks")})
        self.env.start()
        server._cache.clear()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.env.stop()
        server._cache.clear()
        shutil.rmtree(self.root)

    def manifest(self):
        with open(os.path.join(self.agents, "devx", "agent.json")) as f:
            return f.read()

    def call(self, path, body=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Host": "localhost"})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_view_is_the_cores_view_passed_through(self):
        sentinel = {"name": "devx", "known": True, "manifest": {"present": True}, "marker": "core"}
        with mock.patch("aia.agent.view", return_value=sentinel) as v:
            st, r = self.call("/api/agent/view?name=devx")
        self.assertEqual((st, r), (200, sentinel))
        self.assertEqual(v.call_args[0][1], "devx")

    def test_view_reads_the_real_manifest_folder(self):
        st, r = self.call("/api/agent/view?name=devx")
        self.assertEqual(st, 200, r)
        self.assertTrue(r["known"])
        self.assertTrue(r["manifest"]["present"])
        for k in ("desired", "plugins", "reconcile", "problems"):
            self.assertIn(k, r)

    def test_view_bad_name_is_400(self):
        for n in ("..%2Fx", "archive", "", "a%20b"):
            st, r = self.call("/api/agent/view?name=" + n)
            self.assertEqual(st, 400, n)
            self.assertIn("error", r)

    def test_set_calls_apply_set_via_panel_and_answers_with_the_new_view(self):
        sentinel = {"name": "devx", "marker": "after"}
        with mock.patch.object(agent_write, "apply_set", return_value=0) as ap, mock.patch("aia.agent.view", return_value=sentinel):
            st, r = self.call("/api/agent/set", {"name": "devx", "items": {"plugins.sp@m": False, "session.window": 200000, "state": None}})
        self.assertEqual(st, 200, r)
        args, kw = ap.call_args
        self.assertEqual(args[1], "devx")
        self.assertEqual(args[2], ["plugins.sp@m=off", "session.window=200000", "state=-"])
        self.assertEqual(kw, {"via": "panel"})
        self.assertEqual(r["view"], sentinel)

    def test_set_really_writes_and_commits_only_the_agent_with_the_sha(self):
        with open(os.path.join(self.root, "agents", "stray.txt"), "w") as f:
            f.write("not committed")
        st, r = self.call("/api/agent/set", {"name": "devx", "items": {"state": "running", "plugins.sp@m": False}})
        self.assertEqual(st, 200, r)
        self.assertRegex(r["commit"], r"^[0-9a-f]{4,}$")
        self.assertTrue(r["view"]["manifest"]["present"])
        self.assertEqual(r["view"]["desired"]["state"]["value"], "running")
        log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=self.agents, capture_output=True, text=True).stdout
        self.assertIn("(panel)", log)
        self.assertIn("chore(agent): devx", log)
        self.assertIn("stray.txt", subprocess.run(["git", "status", "--porcelain"], cwd=self.agents, capture_output=True, text=True).stdout)

    def test_set_no_change_has_no_commit_and_a_note(self):
        st, r = self.call("/api/agent/set", {"name": "devx", "items": {"description": "d"}})
        self.assertEqual(st, 200, r)
        self.assertIsNone(r["commit"])
        self.assertIn("no change", r["note"])

    def test_set_core_refusal_is_400_with_its_message_and_writes_nothing(self):
        before = self.manifest()
        st, r = self.call("/api/agent/set", {"name": "devx", "items": {"state": "bogus"}})
        self.assertEqual(st, 400)
        self.assertIn("state is one of", r["error"])
        self.assertEqual(self.manifest(), before)

    def test_set_bad_input_is_400_and_calls_nothing(self):
        with mock.patch.object(agent_write, "apply_set") as ap:
            for b in ({"name": "devx"}, {"name": "devx", "items": {}}, {"name": "devx", "items": "state=off"},
                      {"name": "devx", "items": {"state": ["x"]}}, {"name": "devx", "items": {"state": "a\nb"}},
                      {"name": "devx", "items": {"a=b": "x"}}, {"name": "../x", "items": {"state": "off"}},
                      {"name": "archive", "items": {"state": "off"}}, {"items": {"state": "off"}}):
                st, r = self.call("/api/agent/set", b)
                self.assertEqual(st, 400, b)
                self.assertIn("error", r)
        ap.assert_not_called()

    def test_set_without_a_manifest_is_400_with_the_cores_words(self):
        st, r = self.call("/api/agent/set", {"name": "nomanifest", "items": {"state": "off"}})
        self.assertEqual(st, 400)
        self.assertIn("has no manifest", r["error"])

    def test_set_busy_lock_is_409(self):
        with mock.patch.object(agent_write, "apply_set", side_effect=locks.Busy("agent-devx", {"what": "x", "pid": 1, "since": 0})):
            st, r = self.call("/api/agent/set", {"name": "devx", "items": {"state": "off"}})
        self.assertEqual(st, 409)
        self.assertIn("already running", r["error"])

    def test_routes_are_in_the_tables(self):
        self.assertIn("/api/agent/view", server.GET_ROUTES)
        self.assertIn("/api/agent/set", server.POST_ROUTES)
        self.assertIn("/api/agent", server.GET_ROUTES)              # the session card keeps its own route

    def test_the_session_plugin_switch_uses_the_existing_config_action(self):
        self.assertEqual(actions._config_args({"plugins.sp@m": "on", "plugins.x-y@a.b": None}), ["plugins.sp@m=on", "plugins.x-y@a.b=default"])
        for k in ("plugins.sp", "plugins.@m", "plugins.a b@m", "plugins.a@m;x", "plugin.a@m", "recipe"):
            with self.assertRaises(ValueError, msg=k):
                actions._config_args({k: "on"})


if __name__ == "__main__":
    unittest.main()
