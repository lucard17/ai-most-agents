import http.server, json, os, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import nodes, registry, agent

PY = sys.executable


def fake(code):
    """A node command: python prints what `code` says (stands in for `ssh host aia node tree --json`)."""
    return [PY, "-c", code]


def tree_json(*items):
    return json.dumps({"node": "host-a", "ts": 1, "items": list(items)})


ITEM = {"name": "builder", "mark": "\U0001F528", "status": "working", "model": "opus", "ctx": 25, "idle": 40, "unread": 2,
        "cwd": "/work", "window": "@3", "launcher": ""}


def poller(cmd, interval=15, timeout=5, clock=None):
    return nodes.Poller({"n1": {"cmd": cmd, "interval": interval, "timeout": timeout}}, **({"clock": clock} if clock else {}))


class Config(unittest.TestCase):
    def write(self, data):
        p = os.path.join(tempfile.mkdtemp(), "config.json")
        with open(p, "w") as f:
            json.dump(data, f)
        return p

    def test_valid_node_and_defaults(self):
        c = nodes.load_config(self.write({"nodes": {"n1": {"cmd": ["ssh", "-o", "BatchMode=yes", "h", "aia", "node", "tree", "--json"]}}}))
        self.assertEqual(c["n1"]["cmd"][0], "ssh")
        self.assertEqual((c["n1"]["interval"], c["n1"]["timeout"]), (15, 10))

    def test_interval_and_timeout_are_clamped(self):
        c = nodes.load_config(self.write({"nodes": {"a": {"cmd": ["x"], "interval": 1, "timeout": 999}, "b": {"cmd": ["x"], "interval": 10**6}}}))
        self.assertEqual((c["a"]["interval"], c["a"]["timeout"]), (5, 30))
        self.assertEqual(c["b"]["interval"], 3600)

    def test_bad_entries_are_dropped(self):
        c = nodes.load_config(self.write({"nodes": {"ok": {"cmd": ["x"]}, "bad name": {"cmd": ["x"]}, "str": {"cmd": "ssh host"},
                                                    "empty": {"cmd": []}, "nonstr": {"cmd": ["x", 1]}, "nocmd": {}, "notdict": 5}}))
        self.assertEqual(list(c), ["ok"])

    def test_no_file_or_no_nodes_key_or_garbage(self):
        self.assertEqual(nodes.load_config("/nonexistent/config.json"), {})
        self.assertEqual(nodes.load_config(self.write({"providers": {}})), {})
        self.assertEqual(nodes.load_config(self.write({"nodes": [1, 2]})), {})
        p = os.path.join(tempfile.mkdtemp(), "c.json")
        with open(p, "w") as f:
            f.write("{not json")
        self.assertEqual(nodes.load_config(p), {})

    def test_the_doc_command_is_read_and_takes_only_the_path_placeholder(self):
        c = nodes.load_config(self.write({"nodes": {
            "n1": {"cmd": ["x"], "doc": ["ssh", "h", "aia", "node", "read", "{path}"]},
            "n2": {"cmd": ["x"], "doc": ["x", "{agent}"]},
            "n3": {"cmd": ["x"], "attach": ["ssh", "{path}"]},
            "n4": {"cmd": ["x"], "doc": "cat"}}}))
        self.assertEqual(c["n1"]["doc"][-1], "{path}")
        self.assertIsNone(c["n2"]["doc"])           # doc knows only {path}
        self.assertIsNone(c["n3"]["attach"])        # attach/actions know only {agent}/{window}
        self.assertIsNone(c["n4"]["doc"])
        self.assertEqual(c["n2"]["cmd"], ["x"])     # a bad doc drops the command alone, the node stays


class Reload(unittest.TestCase):
    """The config file is watched: no restart of the panel for a new node."""
    A = {"cmd": fake("print(%r)" % tree_json(ITEM))}

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "config.json")
        self.write({"nodes": {"a": self.A, "b": self.A}})
        self.p = nodes.Poller(nodes.load_config(self.path), path=self.path)

    def write(self, data):
        with open(self.path + ".new", "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        os.replace(self.path + ".new", self.path)      # another inode: seen even within one clock tick

    def test_unchanged_file_changes_nothing(self):
        self.assertEqual(self.p.reload(), [])

    def test_added_node_is_polled_and_the_others_keep_their_answers(self):
        self.p.poll_once("a")
        kept = self.p.nodes["a"]
        self.write({"nodes": {"a": self.A, "b": self.A, "c": self.A}})
        self.assertEqual(self.p.reload(), ["c"])
        self.assertIs(self.p.nodes["a"], kept)         # its thread goes on
        self.p.poll_once("c")
        self.assertEqual([(s["name"], s["ok"]) for s in self.p.snapshot()], [("a", True), ("b", False), ("c", True)])

    def test_removed_node_leaves_and_its_late_poll_is_harmless(self):
        self.write({"nodes": {"a": self.A}})
        self.assertEqual(self.p.reload(), [])
        self.p.poll_once("b")
        self.assertEqual([s["name"] for s in self.p.snapshot()], ["a"])

    def test_changed_node_starts_again(self):
        old = self.p.nodes["b"]
        self.write({"nodes": {"a": self.A, "b": dict(self.A, interval=60)}})
        self.assertEqual(self.p.reload(), ["b"])
        self.assertIsNot(self.p.nodes["b"], old)       # the old thread stops on this

    def test_broken_or_missing_file_keeps_the_nodes(self):
        self.write('{"nodes": {')
        self.assertEqual(self.p.reload(), [])
        os.unlink(self.path)
        self.assertEqual(self.p.reload(), [])
        self.assertEqual(sorted(self.p.nodes), ["a", "b"])
        self.write({"nodes": {"a": self.A}})           # repaired: taken
        self.p.reload()
        self.assertEqual(sorted(self.p.nodes), ["a"])

    def test_first_polls_are_spread(self):
        delays = []
        self.p._loop = lambda name, spec, delay=0: delays.append(delay)
        self.p._begin(self.p.nodes)
        self.assertEqual(sorted(delays), [0, nodes.START_GAP])


class Poll(unittest.TestCase):
    def test_good_answer(self):
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        s = p.snapshot()[0]
        self.assertTrue(s["ok"])
        it = s["items"][0]
        self.assertEqual((it["name"], it["status"], it["ctx"], it["unread"]), ("builder", "working", 25, 2))

    def test_garbage_json_is_unavailable(self):
        for code in ("print('hello')", "print('[1,2]')", "print('{\"items\": 5}')", "print('')"):
            p = poller(fake(code))
            p.poll_once("n1")
            s = p.snapshot()[0]
            self.assertFalse(s["ok"], code)
            self.assertEqual(s["items"], [])

    def test_failed_command_and_missing_binary_are_unavailable(self):
        for cmd in (fake("import sys; sys.exit(255)"), ["/nonexistent/ssh", "host"]):
            p = poller(cmd)
            p.poll_once("n1")
            self.assertFalse(p.snapshot()[0]["ok"])
            self.assertTrue(p.snapshot()[0]["error"])

    def test_timeout_is_hard(self):
        p = poller(fake("import time; time.sleep(30)"), timeout=1)
        t0 = __import__("time").monotonic()
        p.poll_once("n1")
        self.assertLess(__import__("time").monotonic() - t0, 5)
        s = p.snapshot()[0]
        self.assertFalse(s["ok"])
        self.assertEqual(s["error"], "timeout")

    def test_huge_output_is_cut(self):
        p = poller(fake("import sys\nwhile True: sys.stdout.write('x' * 100000)"), timeout=5)
        p.poll_once("n1")
        self.assertEqual(p.snapshot()[0]["error"], "output too large")

    def test_fields_are_sanitized(self):
        bad = {"name": "ok", "mark": "<script>", "status": "<b>x</b>", "model": "m" * 100, "ctx": "75", "idle": -5, "unread": True, "cwd": 7, "extra": "x"}
        junk = [{"name": "bad name"}, {"name": 5}, "str", None, {"name": "ok"}]
        p = poller(fake("print(%r)" % tree_json(bad, *junk)))
        p.poll_once("n1")
        items = p.snapshot()[0]["items"]
        self.assertEqual(len(items), 1)                              # junk and the duplicate are gone
        it = items[0]
        self.assertEqual((it["mark"], it["status"], len(it["model"]), it["ctx"], it["idle"], it["unread"], it["cwd"]), ("", "unknown", 24, None, None, 0, ""))
        self.assertNotIn("extra", it)

    def test_item_count_is_capped(self):
        many = [dict(ITEM, name="a%d" % i) for i in range(nodes.MAX_ITEMS + 30)]
        p = poller(fake("print(%r)" % tree_json(*many)))
        p.poll_once("n1")
        self.assertEqual(len(p.snapshot()[0]["items"]), nodes.MAX_ITEMS)

    def test_stale_after_three_intervals_and_recovery(self):
        now = [1000.0]
        p = poller(fake("print(%r)" % tree_json(ITEM)), interval=10, clock=lambda: now[0])
        self.assertFalse(p.snapshot()[0]["ok"])                       # not polled yet: unavailable, not stale
        p.poll_once("n1")
        now[0] += 30
        self.assertFalse(p.snapshot()[0]["stale"])
        now[0] += 1
        s = p.snapshot()[0]
        self.assertTrue(s["stale"] and s["ok"])
        p.poll_once("n1")
        self.assertFalse(p.snapshot()[0]["stale"])

    def test_failure_after_success_keeps_the_last_answer_and_marks_it(self):
        now = [1000.0]
        p = poller(fake("print(%r)" % tree_json(ITEM)), interval=10, clock=lambda: now[0])
        p.poll_once("n1")
        p.nodes["n1"]["cmd"] = fake("import sys; sys.exit(1)")
        now[0] += 5
        p.poll_once("n1")
        s = p.snapshot()[0]
        self.assertFalse(s["ok"])                                      # unavailable ...
        self.assertFalse(s["stale"])                                   # ... but the answer is young
        self.assertEqual([i["name"] for i in s["items"]], ["builder"])  # ... and still there
        now[0] += 40                                                   # the last SUCCESS is now older than 3 intervals
        p.poll_once("n1")
        s = p.snapshot()[0]
        self.assertTrue(s["stale"] and not s["ok"])
        self.assertEqual(len(s["items"]), 1)
        p.nodes["n1"]["cmd"] = fake("print(%r)" % tree_json())        # the node recovers with an empty list
        p.poll_once("n1")
        self.assertEqual(p.snapshot()[0]["items"], [])

    def test_no_success_at_all_means_no_items(self):
        p = poller(fake("import sys; sys.exit(1)"))
        p.poll_once("n1")
        s = p.snapshot()[0]
        self.assertEqual((s["ok"], s["stale"], s["items"], s["age"]), (False, False, [], None))


class Merge(unittest.TestCase):
    def snap(self, node, *names, ok=True, stale=False):
        return {"name": node, "ok": ok, "stale": stale, "error": "" if ok else "timeout", "age": 1,
                "items": [dict(nodes.parse(tree_json(dict(ITEM, name=n)).encode())[0]) for n in names]}

    def test_remote_name_is_always_name_at_node(self):
        items, state = nodes.merge([self.snap("n1", "builder", "solo")], {"builder"})
        by = {i["name"]: i for i in items}
        self.assertEqual(sorted(by), ["builder@n1", "solo@n1"])        # no suffix-only-on-clash: the identity does not depend on who else exists
        c = by["builder@n1"]
        self.assertEqual((c["node"], c["remote"], c["mux"], c["remote_name"], c["live"], c["down"]), ("n1", True, "node:n1", "builder", True, False))
        self.assertEqual(state, [{"name": "n1", "ok": True, "stale": False, "error": "", "age": 1, "count": 2}])

    def test_two_nodes_same_name(self):
        items, _ = nodes.merge([self.snap("n1", "x"), self.snap("n2", "x")], set())
        self.assertEqual([i["name"] for i in items], ["x@n1", "x@n2"])

    def test_unavailable_node_keeps_its_cards_marked_down(self):
        items, state = nodes.merge([self.snap("n1", "a", ok=False, stale=True)], set())
        self.assertEqual([(i["name"], i["down"], i["stale"]) for i in items], [("a@n1", True, True)])
        self.assertFalse(state[0]["ok"])
        self.assertEqual(state[0]["error"], "timeout")

    def test_remote_card_has_no_usage_or_process_data(self):
        items, _ = nodes.merge([self.snap("n1", "builder")], set())
        card = agent.remote_card(items[0])
        self.assertTrue(card["remote"] and card["live"])
        for k in ("pid", "sid", "inbox", "window"):
            self.assertNotIn(k, card)


class Tree(unittest.TestCase):
    """server.build_tree with a fake node; local tmux and sessions replaced."""

    def setUp(self):
        import server
        self.server = server
        self.real_tmux_items = server.tmux_items
        self.real_run = server.actions.run
        os.environ["AIA_MCODE_WAKE_LIST"] = os.path.join(tempfile.mkdtemp(), "nonewake.list")
        self.addCleanup(os.environ.pop, "AIA_MCODE_WAKE_LIST", None)
        os.environ["AIA_CODEX_WAKE_LIST"] = os.path.join(tempfile.mkdtemp(), "nonewake.list")
        self.addCleanup(os.environ.pop, "AIA_CODEX_WAKE_LIST", None)
        self.old = (server.DB, server.POLL, server.tmux_items, server.sess_index)
        server._cache.clear()
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.sess_index = lambda: {"builder": {}}
        server.tmux_items = lambda idx: [{"name": "builder", "mark": "", "status": "idle", "mux": "tmux", "kind": "tmux", "tsession": "agents", "window": "@1", "model": "m"}]

    def tearDown(self):
        s = self.server
        s.DB, s.POLL, s.tmux_items, s.sess_index = self.old

    def names(self, tree):
        return [i["name"] for g in tree["groups"] for i in g["items"]]

    def test_remote_items_join_the_tree(self):
        p = poller(fake("print(%r)" % tree_json(ITEM, dict(ITEM, name="other"))))
        p.poll_once("n1")
        self.server.POLL = p
        t = self.server.build_tree()
        self.assertEqual(sorted(self.names(t)), ["builder", "builder@n1", "other@n1"])
        rem = [i for g in t["groups"] for i in g["items"] if i.get("remote")]
        self.assertTrue(all(i["mux"] == "node:n1" and i["node"] == "n1" for i in rem))
        self.assertNotIn("tsession", rem[0])                         # no terminal for a remote agent
        self.assertEqual(t["nodes"][0]["ok"], True)
        self.assertEqual(self.server.remote_item("other@n1")["remote_name"], "other")
        self.assertIsNone(self.server.remote_item("builder"))        # the local one

    def test_local_window_named_like_a_remote_agent_does_not_hide_it(self):
        s = self.server
        real = self.real_tmux_items
        import subprocess
        old = subprocess.run
        subprocess.run = lambda *a, **k: type("R", (), {"stdout": "agents\t@1\tbuilder@n1\nagents\t@2\tbuilder\n"})()
        try:
            local = real({})
        finally:
            subprocess.run = old
        self.assertEqual([i["name"] for i in local], ["builder"])    # '@' is reserved for remote agents
        s.tmux_items = lambda idx: local
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        s.POLL = p
        self.assertEqual(sorted(self.names(s.build_tree())), ["builder", "builder@n1"])

    def test_failed_poll_keeps_cards_in_the_tree_marked_down(self):
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        p.nodes["n1"]["cmd"] = fake("import sys; sys.exit(1)")
        p.poll_once("n1")
        self.server.POLL = p
        t = self.server.build_tree()
        card = self.server.remote_item("builder@n1")
        self.assertTrue(card["down"])
        self.assertFalse(t["nodes"][0]["ok"])

    def test_broken_node_does_not_break_the_tree(self):
        p = poller(fake("print('garbage')"))
        p.poll_once("n1")
        self.server.POLL = p
        t = self.server.build_tree()
        self.assertEqual(self.names(t), ["builder"])
        self.assertFalse(t["nodes"][0]["ok"])

    def test_remote_agents_are_not_registered_as_known_local_ones(self):
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        self.server.POLL = p
        self.server.build_tree()
        self.server.build_tree()
        self.assertNotIn("builder@n1", registry.agents(self.server.DB))
        p2 = poller(fake("print(%r)" % tree_json(dict(ITEM, name="other"))))   # an agent that clashes with nothing
        p2.poll_once("n1")
        self.server.POLL = p2
        self.server.build_tree()
        self.assertNotIn("other@n1", registry.agents(self.server.DB))
        self.assertNotIn("other", registry.agents(self.server.DB))

    def test_no_nodes_configured(self):
        self.server.POLL = None
        t = self.server.build_tree()
        self.assertEqual((self.names(t), t["nodes"]), (["builder"], []))

    def post(self, body):
        import http.client, threading
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self.server.H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
            c.request("POST", "/api/action", json.dumps(body), {"Host": "localhost", "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            srv.shutdown()
            srv.server_close()

    def test_action_on_a_remote_agent_is_refused_by_the_handler(self):
        p = poller(fake("print(%r)" % tree_json(dict(ITEM, name="other"))))     # `other` exists only on the node
        p.poll_once("n1")
        self.server.POLL = p
        calls = []
        self.server.actions.run = lambda *a, **k: calls.append(a) or {"cmd": "", "rc": 0, "out": ""}
        try:
            for dry in (True, False):
                code, body = self.post({"action": "close", "name": "other@n1", "dry": dry})
                self.assertEqual(code, 400)
                self.assertIn("удалённый агент", body["error"])               # the remote_item guard, not the generic "unknown name"
        finally:
            self.server.actions.run = self.real_run
        self.assertEqual(calls, [])


    def test_remote_action_through_the_handler_runs_only_configured_ones(self):
        rec = os.path.join(tempfile.mkdtemp(), "calls")
        spec = {"cmd": fake("print(%r)" % tree_json(ITEM)), "interval": 15, "timeout": 5, "attach": None,
                "actions": {"restart": [PY, "-c", REC, rec, "restart", "{agent}"]}}
        p = nodes.Poller({"n1": spec})
        p.poll_once("n1")
        self.server.POLL = p
        code, body = self.post({"action": "restart", "name": "builder@n1", "dry": True})
        self.assertEqual(code, 200)
        self.assertFalse(os.path.exists(rec))
        code, body = self.post({"action": "restart", "name": "builder@n1", "dry": False})
        self.assertEqual((code, body["rc"], open(rec).read()), (200, 0, "restart builder\n"))
        self.assertEqual([a["kind"] for a in registry.recent(self.server.DB, 5)], ["restart"])
        code, body = self.post({"action": "close", "name": "builder@n1", "dry": False})      # not configured
        self.assertEqual(code, 400)
        code, body = self.post({"action": "restart", "name": "ghost@n1", "dry": False})      # not in the tree
        self.assertEqual(code, 400)
        self.assertEqual(open(rec).read(), "restart builder\n")
        self.server._cache.clear()
        self.server.build_tree()
        self.assertEqual(self.server.remote_item("builder@n1")["ops"], ["restart"])


REC = "import sys; open(sys.argv[1], 'a').write(' '.join(sys.argv[2:]) + '\\n')"      # a fake node command: records its arguments in a file


class RemoteConfig(unittest.TestCase):
    def cfg(self, **node):
        p = os.path.join(tempfile.mkdtemp(), "config.json")
        with open(p, "w") as f:
            json.dump({"nodes": {"n1": dict({"cmd": ["x"]}, **node)}}, f)
        return nodes.load_config(p)["n1"]

    def test_no_attach_or_actions_means_read_only(self):
        c = self.cfg()
        self.assertEqual((c["attach"], c["actions"]), (None, {}))

    def test_attach_and_actions_are_read(self):
        c = self.cfg(attach=["ssh", "-t", "host-a", "tmux", "attach", "-t", "agents:{window}"],
                     actions={"restart": ["docker", "restart", "container-a"], "close": ["ssh", "host-a", "kill", "{agent}"], "forget": ["rm", "-rf", "/"]})
        self.assertEqual(c["attach"][-1], "agents:{window}")
        self.assertEqual(sorted(c["actions"]), ["close", "restart"])             # only restart/close exist

    def test_bad_templates_are_dropped_alone(self):
        c = self.cfg(attach="ssh host", actions={"restart": ["x", "{evil}"], "close": ["x", "{agent"], "bogus": ["x"]})
        self.assertEqual((c["attach"], c["actions"]), (None, {}))
        self.assertEqual(c["cmd"], ["x"])                                          # the node itself stays
        self.assertIsNone(self.cfg(attach=["ssh", "{agent}{node}"])["attach"])
        self.assertIsNone(self.cfg(attach=[])["attach"])
        self.assertIsNone(self.cfg(attach=["a", 1])["attach"])

    def test_expand_substitutes_only_inside_arguments_without_a_shell(self):
        self.assertEqual(nodes.expand(["tmux", "-t", "agents:{window}", "--name={agent}"], "builder", "@3"), ["tmux", "-t", "agents:@3", "--name=builder"])
        self.assertEqual(nodes.expand(["echo", "{agent}"], "builder"), ["echo", "builder"])          # no window needed
        self.assertEqual(nodes.expand(["tmux", "{window}"], "builder", "@123456789"), ["tmux", "@123456789"])  # as broad as the node's WINDOW_RE

    def test_expand_refuses_bad_values(self):
        for bad in ("a b", "a;b", "$(x)", "a/b", "", "x" * 61, None):
            with self.assertRaises(ValueError):
                nodes.expand(["echo", "{agent}"], bad)
        for bad in ("", "3", "@", "@x", "@1;ls", "@1234567890"):
            with self.assertRaises(ValueError):
                nodes.expand(["tmux", "{window}"], "builder", bad)

    def test_expand_doc_substitutes_only_the_path_as_one_argument(self):
        self.assertEqual(nodes.expand_doc(["ssh", "h", "aia", "node", "read", "{path}"], "/home/agent/файл.md"),
                         ["ssh", "h", "aia", "node", "read", "/home/agent/файл.md"])
        for bad in ("relative/x.md", "", "/a/../b", "/a\x00b", "/a\nb", "/" + "x" * 1000, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                nodes.expand_doc(["a", "{path}"], bad)
        with self.assertRaises(ValueError):
            nodes.expand_doc(["a", "{agent}"], "/a/b")               # no {path} in the command
        with self.assertRaises(ValueError):
            nodes.expand_doc(["a", "{path}", "{agent}"], "/a/b")     # a foreign placeholder

    def test_window_is_kept_only_when_valid(self):
        p = poller(fake("print(%r)" % tree_json(ITEM, dict(ITEM, name="b2", window="@1;rm"))))
        p.poll_once("n1")
        self.assertEqual([i["window"] for i in p.snapshot()[0]["items"]], ["@3", ""])

    def test_snapshot_and_cards_say_what_the_node_can_do(self):
        spec = {"cmd": fake("print(%r)" % tree_json(ITEM)), "interval": 15, "timeout": 5, "attach": ["x"], "actions": {"close": ["x"]}}
        p = nodes.Poller({"n1": spec, "n2": dict(spec, attach=None, actions={})})
        p.poll_once("n1")
        p.poll_once("n2")
        items, _ = nodes.merge(p.snapshot(), set())
        by = {i["node"]: i for i in items}
        self.assertEqual((by["n1"]["term"], by["n1"]["ops"]), (True, ["close"]))
        self.assertEqual((by["n2"]["term"], by["n2"]["ops"]), (False, []))


class Attach(unittest.TestCase):
    """panel/remote-attach.main: the argv that ttyd's helper would exec."""

    def setUp(self):
        spec = {"cmd": ["x"], "attach": ["ssh", "-t", "host-a", "tmux", "attach", "-t", "agents:{window}"], "actions": {}}
        self.cfg = {"n1": spec, "n2": {"cmd": ["x"], "attach": None, "actions": {}}}
        self.tree = {"groups": [{"items": [
            {"name": "builder@n1", "remote": True, "node": "n1", "remote_name": "builder", "window": "@3"},
            {"name": "builder@n2", "remote": True, "node": "n2", "remote_name": "builder", "window": "@3"},
            {"name": "local", "tsession": "agents", "window": "@1"}]}]}
        import importlib.machinery, importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "remote-attach")
        loader = importlib.machinery.SourceFileLoader("remote_attach", path)
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("remote_attach", loader))
        loader.exec_module(mod)
        self.ra = mod

    def go(self, *argv):
        return self.ra.main(list(argv), cfg=self.cfg, fetch=lambda port: self.tree)

    def test_attach_argv(self):
        self.assertEqual(self.go("n1", "builder"), ["ssh", "-t", "host-a", "tmux", "attach", "-t", "agents:@3"])

    def test_refusals(self):
        for args in (("n2", "builder"),             # node without attach
                     ("n3", "builder"),             # unknown node
                     ("n1", "ghost"),               # not in the node's tree
                     ("n1", "local"),               # a local agent is not a remote one
                     ("n1", "builder; ls"), ("n1", "a b"), ("n 1", "builder"), ("n1",), ("n1", "builder", "x")):
            with self.assertRaises(ValueError, msg=str(args)):
                self.go(*args)

    def test_tmux_view_routes_node_sessions_and_keeps_local_checks(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "tmux-view")).read()
        self.assertIn('[[ "$s" == node:* ]]', src)
        self.assertLess(src.index("node:*"), src.index("has-session"))
        self.assertNotIn("eval", src)
        self.assertTrue(os.access(os.path.join(os.path.dirname(__file__), "..", "remote-attach"), os.X_OK))


class RemoteActions(unittest.TestCase):
    def setUp(self):
        self.rec = os.path.join(tempfile.mkdtemp(), "calls")
        self.spec = {"actions": {"restart": [PY, "-c", REC, self.rec, "restart", "{agent}", "{window}"], "close": [PY, "-c", REC, self.rec, "close", "{agent}"]}}
        self.item = {"name": "builder@n1", "node": "n1", "remote_name": "builder", "window": "@3", "remote": True}
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(self.db, tempfile.mkdtemp())

    def calls(self):
        return open(self.rec).read().splitlines() if os.path.exists(self.rec) else []

    def test_dry_shows_the_command_and_runs_nothing(self):
        from collectors import actions
        r = actions.run_remote("restart", self.item, self.spec, dry=True, db=self.db)
        self.assertEqual(r["rc"], 0)
        self.assertIn("builder", r["out"])
        self.assertEqual(self.calls(), [])
        self.assertEqual(registry.recent(self.db, 10), [])                           # a dry run is not journaled

    def test_confirm_runs_the_argv_and_journals(self):
        from collectors import actions
        r = actions.run_remote("restart", self.item, self.spec, dry=False, db=self.db)
        self.assertEqual((r["rc"], self.calls()), (0, ["restart builder @3"]))
        actions.run_remote("close", self.item, self.spec, dry=False, db=self.db)
        self.assertEqual(self.calls()[-1], "close builder")
        j = registry.recent(self.db, 10)
        self.assertEqual(sorted((x["kind"], x["name"], x["rc"]) for x in j), [("close", "builder@n1", 0), ("restart", "builder@n1", 0)])

    def test_failed_command_is_reported_and_journaled(self):
        from collectors import actions
        spec = {"actions": {"close": [PY, "-c", "import sys; sys.exit(3)"]}}
        r = actions.run_remote("close", self.item, spec, dry=False, db=self.db)
        self.assertEqual(r["rc"], 3)
        self.assertEqual(registry.recent(self.db, 10)[0]["rc"], 3)

    def test_refusals(self):
        from collectors import actions
        for action, spec, kw in (("up", self.spec, {}), ("compact", self.spec, {}), ("forget", self.spec, {}), ("restart", {"actions": {}}, {}),
                                 ("restart", None, {}), ("close", {"actions": {"restart": ["x"]}}, {}), ("restart", self.spec, {"provider": "go"})):
            with self.assertRaises(ValueError, msg=action):
                actions.run_remote(action, self.item, spec, dry=False, db=self.db, **kw)
        with self.assertRaises(ValueError):                                          # needs {window}, the node did not report one
            actions.run_remote("restart", dict(self.item, window=""), self.spec, dry=False, db=self.db)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
