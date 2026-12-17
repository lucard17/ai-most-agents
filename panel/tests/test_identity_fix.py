"""«Починить обёртку…» in the panel: the actions identity-fix / identity-undo (argv, refusals, journal with names only), the check
endpoint, one real round trip through the engine on a fake wrapper in a temp dir, and the page files."""
import json, os, shutil, sqlite3, stat, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server
from collectors import actions, registry

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
_CFG, _BIN, _DATA = tempfile.mkdtemp(), tempfile.mkdtemp(), tempfile.mkdtemp()
SECRET = "TOPSECRET-VALUE-42"
OLD = '#!/bin/bash\nexport GIT_TOKEN=%s\nexec claude-capped "$@"\n' % SECRET
GOOD = '#!/bin/sh\nexec "${AIA_INNER:-claude-capped}" "$@"\n'          # a hard-coded one is "fixable", this one is met
IDS = {"claude-bot-zzfix": OLD, "claude-bot-zzok": GOOD}              # names no real wrapper has
for n, body in IDS.items():
    with open(os.path.join(_BIN, n), "w") as f:
        f.write(body)
    os.chmod(os.path.join(_BIN, n), stat.S_IRWXU)
with open(os.path.join(_CFG, "config.json"), "w") as f:
    json.dump({"protected_launcher_prefixes": ["claude-bot-"]}, f)
_OLD = {}


def setUpModule():
    for k, v in (("AIA_CONFIG_HOME", _CFG), ("AIA_DATA_DIR", _DATA), ("PATH", _BIN + os.pathsep + os.environ.get("PATH", ""))):
        _OLD[k] = os.environ.get(k)
        os.environ[k] = v


def tearDownModule():
    for k, v in _OLD.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    for d in (_CFG, _BIN, _DATA):
        shutil.rmtree(d, ignore_errors=True)


N = {"a-b"}
A = actions.AIA


def read(rel):
    with open(os.path.join(WEB, rel), encoding="utf-8") as f:
        return f.read()


class Build(unittest.TestCase):
    def test_fix_argv_dry_and_real(self):
        self.assertEqual(actions.build("identity-fix", "claude-bot-zzfix", "", True, N), [A, "identity", "fix", "claude-bot-zzfix", "--dry"])
        self.assertEqual(actions.build("identity-fix", "claude-bot-zzfix", "", False, N), [A, "identity", "fix", "claude-bot-zzfix", "--yes"])

    def test_undo_argv_and_its_dry_step_is_a_message_not_a_command(self):
        self.assertEqual(actions.build("identity-undo", "claude-bot-zzfix", "", False, N), [A, "identity", "undo", "claude-bot-zzfix"])
        self.assertIsNone(actions.build("identity-undo", "claude-bot-zzfix", "", True, N))

    def test_only_a_discovered_identity_is_accepted(self):
        for bad in ("a-b", "nobody", "claude-bot-zzfix/../x", "../claude-bot-zzfix", "", "claude-go"):
            for act in ("identity-fix", "identity-undo"):
                with self.assertRaises(ValueError, msg=(act, bad)):
                    actions.build(act, bad, "", False, N)

    def test_no_other_parameter_rides_along(self):
        for kw in ({"provider": "claude"}, {"model": "m-x"}, {"changes": {"model": "x"}}, {"force": True}, {"to": "x-y"}):
            with self.assertRaises(ValueError, msg=kw):
                actions.build("identity-fix", "claude-bot-zzfix", kw.pop("provider", ""), True, N, **kw)

    def test_the_identity_name_does_not_open_the_session_actions(self):
        with self.assertRaises(ValueError):
            actions.build("up", "claude-bot-zzfix", "", True, N)


class Run(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(self.db, tempfile.mkdtemp())

    def test_a_real_fix_is_journalled_with_names_only_and_a_dry_one_is_not(self):
        old, calls = actions._run, []
        actions._run = lambda argv, t: calls.append(argv) or (0, "SOME OUTPUT " + SECRET)
        try:
            actions.run("identity-fix", "claude-bot-zzfix", "", True, N, db=self.db)
            self.assertEqual(registry.recent(self.db, 5), [])
            r = actions.run("identity-fix", "claude-bot-zzfix", "", False, N, db=self.db)
        finally:
            actions._run = old
        self.assertEqual(r["rc"], 0)
        rows = registry.recent(self.db, 5)
        self.assertEqual([(x["kind"], x["name"], x["detail"], x["rc"]) for x in rows], [("identity-fix", "claude-bot-zzfix", "identity=claude-bot-zzfix", 0)])
        self.assertNotIn(SECRET, json.dumps(rows))

    def test_the_dry_undo_says_what_it_would_do_and_changes_nothing(self):
        r = actions.run("identity-undo", "claude-bot-zzfix", "", True, N, db=self.db)
        self.assertEqual(r["rc"], 0)
        self.assertIn("claude-bot-zzfix", r["out"])
        self.assertEqual(registry.recent(self.db, 5), [])

    def test_check_asks_the_engine_and_answers_ok_and_missing(self):
        old = actions._run
        actions._run = lambda argv, t: (1, json.dumps({"name": "claude-bot-zzfix", "ok": False, "missing": "no exec line"}))
        try:
            self.assertEqual(actions.identity_check("claude-bot-zzfix"), {"ok": False, "missing": "no exec line"})
            actions._run = lambda argv, t: (0, json.dumps({"name": "claude-bot-zzfix", "ok": True, "missing": ""}))
            self.assertEqual(actions.identity_check("claude-bot-zzfix"), {"ok": True, "missing": ""})
            actions._run = lambda argv, t: (2, "usage")
            self.assertEqual(actions.identity_check("claude-bot-zzfix")["ok"], False)
        finally:
            actions._run = old
        with self.assertRaises(ValueError):
            actions.identity_check("a-b")

    def test_a_real_round_trip_through_the_engine_on_a_temp_wrapper(self):
        path = os.path.join(_BIN, "claude-bot-zzfix")
        self.assertEqual(actions.identity_check("claude-bot-zzfix")["ok"], False)
        d = actions.run("identity-fix", "claude-bot-zzfix", "", True, N, db=self.db)
        self.assertEqual(d["rc"], 0, d)
        self.assertIn("AIA_INNER", d["out"])
        self.assertEqual(open(path).read(), OLD)
        r = actions.run("identity-fix", "claude-bot-zzfix", "", False, N, db=self.db)
        self.assertEqual(r["rc"], 0, r)
        self.assertEqual(actions.identity_check("claude-bot-zzfix")["ok"], True)
        u = actions.run("identity-undo", "claude-bot-zzfix", "", False, N, db=self.db)
        self.assertEqual(u["rc"], 0, u)
        self.assertEqual(open(path).read(), OLD)
        self.assertEqual(actions.identity_check("claude-bot-zzfix")["ok"], False)
        self.assertEqual(actions.identity_check("claude-bot-zzok")["ok"], True)


class Api(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.saved = (server.DB, server.cached, server.sess_index, server.tmux_items, actions._run)
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.cached = lambda key, ttl, fn: {"groups": [{"items": [{"name": "intree"}]}]} if key == "tree" else fn()
        server.sess_index = lambda: {}
        server.tmux_items = lambda idx: []
        actions._run = lambda argv, t: self.calls.append(argv) or (0, json.dumps({"name": "x", "ok": False, "missing": "m"}))
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.DB, server.cached, server.sess_index, server.tmux_items, actions._run = self.saved

    def call(self, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data, {"Content-Type": "application/json", "Host": "localhost"})
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_identities_stay_a_list_of_names(self):
        self.assertEqual(self.call("/api/identities"), (200, ["claude-bot-zzfix", "claude-bot-zzok"]))

    def test_identity_check_endpoint(self):
        self.assertEqual(self.call("/api/identity-check?name=claude-bot-zzfix"), (200, {"ok": False, "missing": "m"}))
        self.assertEqual(self.calls[-1][1:], ["identity", "check", "claude-bot-zzfix", "--json"])

    def test_identity_check_bad_names_are_400_and_run_nothing(self):
        for q in ("", "?name=", "?name=intree", "?name=../x", "?name=nobody"):
            st, r = self.call("/api/identity-check" + q)
            self.assertEqual(st, 400, q)
            self.assertIn("error", r)
        self.assertEqual(self.calls, [])

    def test_action_dry_then_real(self):
        st, r = self.call("/api/action", {"action": "identity-fix", "name": "claude-bot-zzfix", "dry": True})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.calls[-1][1:], ["identity", "fix", "claude-bot-zzfix", "--dry"])
        self.assertEqual(registry.recent(server.DB, 5), [])
        st, r = self.call("/api/action", {"action": "identity-fix", "name": "claude-bot-zzfix", "dry": False})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.calls[-1][1:], ["identity", "fix", "claude-bot-zzfix", "--yes"])
        st, r = self.call("/api/action", {"action": "identity-undo", "name": "claude-bot-zzfix", "dry": False})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.calls[-1][1:], ["identity", "undo", "claude-bot-zzfix"])
        self.assertEqual([(x["kind"], x["detail"]) for x in registry.recent(server.DB, 5)],
                         [("identity-undo", "identity=claude-bot-zzfix"), ("identity-fix", "identity=claude-bot-zzfix")])

    def test_action_bad_input_is_400_and_runs_nothing(self):
        for b in [{"action": "identity-fix", "name": "intree"}, {"action": "identity-fix", "name": "nobody", "dry": False},
                  {"action": "identity-fix", "name": "claude-bot-zzfix", "provider": "claude"},
                  {"action": "identity-undo", "name": "../claude-bot-zzfix", "dry": False}]:
            st, r = self.call("/api/action", b)
            self.assertEqual(st, 400, b)
            self.assertIn("error", r)
        self.assertEqual(self.calls, [])


class Web(unittest.TestCase):
    def test_the_configuration_tab_tells_and_offers_the_fix(self):
        js = read("views/config.js")
        for s in ("Обёртка не исполняет AIA_INNER: смена провайдера не подействует", "Починить обёртку…", "/api/identity-check",
                  "identity-fix", "identity-undo", "Применить", "Откатить", "id=\"fx-go\"", "id=\"fx-undo\"", "id=\"idfix-open\""):
            self.assertIn(s, js, s)
        self.assertIn("Modal", js)

    def test_the_docs_name_the_action_and_the_endpoint(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for f in (os.path.join(here, "CLAUDE.md"), os.path.join(here, "..", "docs", "node-and-panel.md")):
            with open(f, encoding="utf-8") as fh:
                t = fh.read()
            self.assertIn("identity-fix", t, f)
            self.assertIn("/api/identity-check", t, f)
