"""Identity (the account wrapper) in the panel: the identity list, the whitelist of the configuration form, the «Новый агент» flag,
the card's tag, and the `copy` action («Копия…») — argv, refusals, the journal (names only), the endpoints and the page files."""
import json, os, re, shutil, sqlite3, stat, sys, tempfile, threading, unittest, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server
from collectors import actions, agent, params, registry

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
_CFG = tempfile.mkdtemp()
_BIN = tempfile.mkdtemp()
_DATA = tempfile.mkdtemp()
for n in ("claude-bot-a", "claude-bot-b", "claude-go"):
    with open(os.path.join(_BIN, n), "w") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(os.path.join(_BIN, n), stat.S_IRWXU)
with open(os.path.join(_CFG, "config.json"), "w") as f:
    json.dump({"providers": {"go": "claude-go"}, "protected_launcher_prefixes": ["claude-bot-"]}, f)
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


N = {"a-b", "deployer"}


def read(rel):
    with open(os.path.join(WEB, rel), encoding="utf-8") as f:
        return f.read()


class Actions(unittest.TestCase):
    def test_identities_are_the_engines_discovery_and_names_only(self):
        self.assertEqual(actions.identities(), ["claude-bot-a", "claude-bot-b"])

    def test_the_config_form_whitelist_has_the_identity(self):
        self.assertIn("identity", actions.edit_keys())
        A = actions.AIA
        self.assertEqual(actions.build("config", "a-b", "", True, N, changes={"identity": "claude-bot-a"}),
                         [A, "session", "set", "a-b", "identity=claude-bot-a", "--json", "--dry"])
        self.assertEqual(actions.build("config", "a-b", "", False, N, changes={"identity": None}),
                         [A, "session", "set", "a-b", "identity=default", "--json"])

    def test_new_agent_carries_the_identity_flag(self):
        argv = actions.build_new("dir", "fresh", dir=tempfile.gettempdir(), provider="go", identity="claude-bot-a", model="m-x")
        self.assertEqual(argv[argv.index("--provider"):], ["--provider", "go", "--identity", "claude-bot-a", "--", "--model", "m-x"])
        argv = actions.build_new("role", "fresh", role="builder", roles=["builder"], identity="claude-bot-b")
        self.assertEqual(argv[-2:], ["--identity", "claude-bot-b"])
        self.assertNotIn("--identity", actions.build_new("role", "fresh", role="builder", roles=["builder"]))

    def test_new_agent_refuses_an_identity_that_is_not_in_the_list(self):
        for bad in ("claude-go", "nope", "claude-bot-a; ls", "../x"):
            with self.assertRaises(ValueError, msg=bad):
                actions.build_new("role", "fresh", role="builder", roles=["builder"], identity=bad)

    def test_new_agent_journal_names_the_identity(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        old = actions._run
        actions._run = lambda argv, t: (0, "ok")
        try:
            actions.run_new("role", "fresh", role="builder", roles=["builder"], identity="claude-bot-a", dry=False, db=db)
        finally:
            actions._run = old
        self.assertEqual(registry.recent(db, 1)[0]["detail"], "role=builder identity=claude-bot-a")

    def test_copy_argv_and_dry(self):
        A = actions.AIA
        self.assertEqual(actions.build("copy", "a-b", "", True, N, to="a-b-2"), [A, "session", "copy", "a-b", "a-b-2", "--json", "--dry"])
        self.assertEqual(actions.build("copy", "a-b", "", False, N, to="a-b-2"), [A, "session", "copy", "a-b", "a-b-2", "--json"])

    def test_copy_refusals(self):
        bad = [dict(to=""), dict(to="A-b"), dict(to="a b"), dict(to="a;ls"), dict(to="../x"), dict(to="-x"), dict(to="a-b"), dict(to="deployer"),
               dict(to="x" * 61), dict(to="ok", provider="go"), dict(to="ok", model="m"), dict(to="ok", force=True), dict(to="ok", changes={"model": "m"})]
        for kw in bad:
            with self.assertRaises(ValueError, msg=kw):
                actions.build("copy", "a-b", kw.pop("provider", ""), True, N, **kw)
        with self.assertRaises(ValueError):
            actions.build("copy", "unknown", "", True, N, to="ok")
        with self.assertRaises(ValueError):
            actions.build("up", "a-b", "", True, N, to="ok")          # `to` is only for the copy

    def test_copy_refuses_a_name_that_has_a_recipe(self):
        d = os.path.join(_DATA, "recipes")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "taken-one.json"), "w") as f:
            f.write("{}")
        try:
            with self.assertRaises(ValueError):
                actions.build("copy", "a-b", "", True, N, to="taken-one")
            self.assertIn("taken-one", actions.recipe_names())
            # a copy with a recipe but no window yet can be started
            self.assertEqual(actions.build("up", "taken-one", "", False, N), [actions.AIA, "up", "taken-one"])
            with self.assertRaises(ValueError):
                actions.build("close", "taken-one", "", False, N)
        finally:
            os.unlink(os.path.join(d, "taken-one.json"))

    def test_copy_journal_has_names_only_and_the_result_is_parsed(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        old = actions._run
        answer = {"from": "a-b", "to": "a-b-2", "dry": False, "copied": ["agent", "identity", "args"]}
        actions._run = lambda argv, t: (0, json.dumps(answer))
        try:
            r = actions.run("copy", "a-b", "", False, N, db=db, to="a-b-2")
            d = actions.run("copy", "a-b", "", True, N, db=db, to="a-b-2")
        finally:
            actions._run = old
        self.assertEqual(r["result"], answer)
        self.assertIn("--dry", d["cmd"])
        rows = registry.recent(db, 5)
        self.assertEqual(len(rows), 1)                                 # the dry call writes nothing
        self.assertEqual((rows[0]["kind"], rows[0]["name"], rows[0]["detail"], rows[0]["rc"]), ("copy", "a-b", "to=a-b-2", 0))

    def test_the_card_has_the_identity_name_only(self):
        from aia import recipe
        recipe._write({"name": "a-b", "session_id": "x", "cwd": tempfile.gettempdir(), "agent": None, "kind": "interactive", "args": [],
                       "identity": "claude-bot-a", "user_set": ["identity"]})
        try:
            self.assertEqual(agent._identity("a-b"), "claude-bot-a")
            self.assertIsNone(agent._identity("nobody"))
            self.assertIsNone(agent._identity("a b"))
        finally:
            recipe.remove("a-b")

    def test_the_params_recipe_group_shows_the_identity_row(self):
        src = open(params.__file__, encoding="utf-8").read()
        self.assertIn('("Учётка (identity)"', src)


class Api(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.saved = (server.DB, server.cached, server.sess_index, server.tmux_items, actions._run)
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.cached = lambda key, ttl, fn: {"groups": [{"items": [{"name": "intree"}, {"name": "far@node", "remote": True, "node": "node"},
                                                                    {"name": "mc", "launcher": "mcode"}]}]} if key == "tree" else fn()
        server.sess_index = lambda: {}
        server.tmux_items = lambda idx: []
        actions._run = lambda argv, t: self.calls.append(argv) or (0, "{}")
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

    def test_identities_endpoint_answers_names(self):
        self.assertEqual(self.call("/api/identities"), (200, ["claude-bot-a", "claude-bot-b"]))

    def test_action_copy_runs_session_copy_and_dry_writes_nothing(self):
        st, r = self.call("/api/action", {"action": "copy", "name": "intree", "to": "intree-2", "dry": True})
        self.assertEqual(st, 200, r)
        self.assertEqual(self.calls[-1][1:], ["session", "copy", "intree", "intree-2", "--json", "--dry"])
        self.assertEqual(registry.recent(server.DB, 5), [])
        st, r = self.call("/api/action", {"action": "copy", "name": "intree", "to": "intree-2", "dry": False})
        self.assertEqual(st, 200, r)
        self.assertNotIn("--dry", self.calls[-1])
        self.assertEqual(registry.recent(server.DB, 1)[0]["detail"], "to=intree-2")

    def test_action_copy_bad_input_is_400_and_runs_nothing(self):
        for b in [{"action": "copy", "name": "intree"}, {"action": "copy", "name": "intree", "to": "Bad Name"}, {"action": "copy", "name": "intree", "to": "intree"},
                  {"action": "copy", "name": "nobody", "to": "x"}, {"action": "copy", "name": "intree", "to": "x", "provider": "claude"},
                  {"action": "copy", "name": "mc", "to": "x"}, {"action": "copy", "name": "far@node", "to": "x"},
                  {"action": "up", "name": "intree", "to": "x"}]:
            st, r = self.call("/api/action", b)
            self.assertEqual(st, 400, b)
            self.assertIn("error", r)
        self.assertEqual(self.calls, [])

    def test_new_agent_passes_the_identity(self):
        st, r = self.call("/api/agent/new", {"kind": "dir", "name": "fresh", "dir": tempfile.gettempdir(), "identity": "claude-bot-a"})
        self.assertEqual(st, 200, r)
        self.assertIn("--identity claude-bot-a", r["cmd"])
        st, r = self.call("/api/agent/new", {"kind": "dir", "name": "fresh", "dir": tempfile.gettempdir(), "identity": "claude-go"})
        self.assertEqual(st, 400, r)
        self.assertEqual(self.calls, [])


class Web(unittest.TestCase):
    def test_the_configuration_form_has_the_identity_field_with_a_none_option(self):
        js = read("views/config.js")
        self.assertRegex(js, r"\['identity', 'Учётка', 'select'\]")
        self.assertIn("<option value=\"\">нет</option>", js)
        self.assertNotIn("'identity'", re.search(r"const NO_CLEAR = \[[^\]]*\]", js).group(0))   # it can be cleared

    def test_the_builder_has_the_identity_select_in_the_address(self):
        js = read("views/builder.js")
        self.assertIn("IdentitySelect", js)
        self.assertIn("i=<учётка>", js)
        self.assertIn("p.i ? dec(p.i)", js)
        self.assertIn("identity, model, dry", js)
        self.assertIn("IDENTITIES", read("ui/modelfield.js"))
        self.assertIn("/api/identities", read("ui/actions.js"))

    def test_the_card_shows_the_tag_and_the_copy_dialog_uses_the_shared_modal(self):
        js = read("views/agent.js")
        self.assertIn('id="ct-identity"', js)
        self.assertIn("a.identity", js)
        self.assertIn("Копия…", js)
        self.assertIn("import { Modal } from '/ui/modal.js'", js)
        self.assertIn("call('copy'", js)
        self.assertIn("call('up', to", js)
        # the answer of a long action may be a {job}: every call of the dialog waits for it with `finish`, like Controls.act
        self.assertRegex(js, r"const call = async \([^)]*\) => finish\(await post\('/api/action'")
        self.assertIn("import { finish, runAction } from '/ui/actions.js'", js)

    def test_the_builders_empty_identity_is_named_differently_from_the_forms_clearing(self):
        self.assertIn("empty: 'как у роли'", read("views/builder.js"))
        self.assertIn("empty = 'нет'", read("ui/modelfield.js"))
        self.assertIn(">нет</option>", read("views/config.js"))


if __name__ == "__main__":
    unittest.main()
