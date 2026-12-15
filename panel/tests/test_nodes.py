import json, os, sqlite3, sys, tempfile, unittest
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


class Poll(unittest.TestCase):
    def test_good_answer(self):
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        s = p.snapshot()[0]
        self.assertTrue(s["ok"])
        it = s["items"][0]
        self.assertEqual((it["name"], it["status"], it["ctx"], it["unread"]), ("builder", "работает", 25, 2))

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
        self.assertEqual((it["mark"], it["status"], len(it["model"]), it["ctx"], it["idle"], it["unread"], it["cwd"]), ("", "—", 24, None, None, 0, ""))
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

    def test_failure_after_success_drops_the_items(self):
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        p.nodes["n1"]["cmd"] = fake("import sys; sys.exit(1)")
        p.poll_once("n1")
        s = p.snapshot()[0]
        self.assertFalse(s["ok"])
        self.assertEqual(s["items"], [])


class Merge(unittest.TestCase):
    def snap(self, node, *names, ok=True, stale=False):
        return {"name": node, "ok": ok, "stale": stale, "error": "" if ok else "timeout", "age": 1,
                "items": [dict(nodes.parse(tree_json(dict(ITEM, name=n)).encode())[0]) for n in names]}

    def test_remote_card_fields_and_name_clash(self):
        items, state = nodes.merge([self.snap("n1", "builder", "solo")], {"builder"})
        by = {i["name"]: i for i in items}
        self.assertEqual(sorted(by), ["builder@n1", "solo"])
        c = by["builder@n1"]
        self.assertEqual((c["node"], c["remote"], c["mux"], c["remote_name"], c["live"]), ("n1", True, "node:n1", "builder", True))
        self.assertEqual(state, [{"name": "n1", "ok": True, "stale": False, "error": "", "age": 1, "count": 2}])

    def test_two_nodes_same_name(self):
        items, _ = nodes.merge([self.snap("n1", "x"), self.snap("n2", "x")], set())
        self.assertEqual([i["name"] for i in items], ["x", "x@n2"])

    def test_unavailable_node_has_status_and_no_cards(self):
        items, state = nodes.merge([self.snap("n1", ok=False)], set())
        self.assertEqual(items, [])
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
        self.old = (server.DB, server.POLL, server.tmux_items, server.sess_index)
        server._cache.clear()
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.sess_index = lambda: {"builder": {}}
        server.tmux_items = lambda idx: [{"name": "builder", "mark": "", "status": "простой", "mux": "tmux", "kind": "tmux", "tsession": "agents", "window": "@1", "model": "m"}]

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
        self.assertEqual(sorted(self.names(t)), ["builder", "builder@n1", "other"])
        rem = [i for g in t["groups"] for i in g["items"] if i.get("remote")]
        self.assertTrue(all(i["mux"] == "node:n1" and i["node"] == "n1" for i in rem))
        self.assertNotIn("tsession", rem[0])                         # no terminal for a remote agent
        self.assertEqual(t["nodes"][0]["ok"], True)
        self.assertEqual(self.server.remote_item("other")["remote_name"], "other")
        self.assertIsNone(self.server.remote_item("builder"))        # the local one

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
        self.assertNotIn("builder@n1", registry.agents(self.server.DB))

    def test_no_nodes_configured(self):
        self.server.POLL = None
        t = self.server.build_tree()
        self.assertEqual((self.names(t), t["nodes"]), (["builder"], []))

    def test_action_on_a_remote_agent_is_refused_before_anything_runs(self):
        p = poller(fake("print(%r)" % tree_json(ITEM)))
        p.poll_once("n1")
        self.server.POLL = p
        self.server.build_tree()
        self.assertTrue(self.server.remote_item("builder@n1"))
        from collectors import actions
        self.assertRaises(ValueError, actions.build, "restart", "builder@n1", "", True, {"builder"})   # unknown to the actions' own list too


if __name__ == "__main__":
    unittest.main()
