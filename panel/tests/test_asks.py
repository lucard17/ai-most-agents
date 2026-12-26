"""Questions of agents in the panel: a thin caller of `aimost ask ls|show|answer` (no copy of ai-most's registry).
The collector parses `ask ls --open --json`; an aimost without `ask` is `available: false` and the page draws nothing;
a question with a card in chat gets no answer from the panel, one without gets `ask answer … --where panel`;
the results accepted / already / refused go back as they are; the tree items and the Attention data carry the questions."""
import json, os, sys, threading, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import asks as A, attention

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
T = 1_800_000_000_000
CARD = {"q": "ask-c1", "role": "deployer", "asked": "chat", "title": "Roll now?", "spec": None, "to": ["alice"], "at": T,
        "state": "open", "post": "p1", "link": "https://chat.example/pl/p1", "mirror": None, "session": None, "tool": None,
        "where": None, "answer": None, "by": None}
SPEC = {"parts": [{"title": "Restart", "text": "", "options": ["now", "tonight"]},
                  {"title": "Which", "text": "1. a 2. b", "options": ["a", "b"], "multi": True}]}
LOCAL = {"q": "ask-l1", "role": "ops", "asked": "terminal", "title": "Restart the worker?", "spec": SPEC, "to": [], "at": T + 5,
         "state": "open", "post": None, "link": None, "mirror": "dm", "session": "sid-1", "tool": "tu1", "where": None,
         "answer": None, "by": None}
CLOSED = dict(CARD, q="ask-x", state="answered")


class Fake:
    """Replaces `A._run`: records the argv tails and answers from a table keyed by the first argument."""
    def __init__(self, table):
        self.table, self.calls = table, []
        self.saved = A._run

    def __enter__(self):
        A._run = lambda args: (self.calls.append(list(args)), self.table.get(args[0], (None, "", "no")))[1]
        return self

    def __exit__(self, *a):
        A._run = self.saved


def ls(*rows):
    return (0, json.dumps({"questions": list(rows)}), "")


class Collector(unittest.TestCase):
    def test_ls_is_parsed_grouped_by_role_and_only_open_ones_kept(self):
        with Fake({"ls": ls(LOCAL, CARD, CLOSED, CARD | {"q": "ask-c2"})}) as f:
            d = A.data()
        self.assertEqual(f.calls, [["ls", "--open", "--json"]])
        self.assertTrue(d["available"])
        self.assertEqual([a["q"] for a in d["asks"]], ["ask-c1", "ask-c2", "ask-l1"])        # oldest first, the answered one dropped
        self.assertEqual(d["by_role"], {"deployer": 2, "ops": 1})
        by = {a["q"]: a for a in d["asks"]}
        self.assertFalse(by["ask-c1"]["answerable"])                                          # a card in chat: no answer here
        self.assertTrue(by["ask-l1"]["answerable"])
        self.assertEqual((by["ask-l1"]["asked"], by["ask-l1"]["mirror"]), ("terminal", "dm"))

    def test_an_aimost_without_ask_or_a_failure_is_unavailable_and_empty(self):
        for res in [(2, "", "aimost: error: argument cmd: invalid choice: 'ask'"), (None, "", "no aimost"), (0, "not json", ""),
                    (0, "[]", ""), (0, json.dumps({"questions": "x"}), "")]:
            with Fake({"ls": res}):
                d = A.data()
            self.assertEqual(d, {"available": False, "asks": [], "by_role": {}}, res)

    def test_no_bridge_is_unavailable_without_a_call(self):
        saved = os.environ.get("AIA_AIMOST")
        os.environ["AIA_AIMOST"] = "-"
        try:
            self.assertEqual(A._run(["ls"])[0], None)
            self.assertFalse(A.data()["available"])
        finally:
            os.environ.pop("AIA_AIMOST") if saved is None else os.environ.__setitem__("AIA_AIMOST", saved)

    def test_show_calls_aimost_and_rejects_a_bad_id_without_a_call(self):
        with Fake({"show": (0, json.dumps(LOCAL), "")}) as f:
            a = A.show("ask-l1")
            self.assertEqual((a["q"], a["answerable"]), ("ask-l1", True))
            self.assertIsNone(A.show("../x; rm"))
            self.assertIsNone(A.show(""))
        self.assertEqual(f.calls, [["show", "ask-l1", "--json"]])

    def test_a_session_gets_its_questions_by_role_and_a_terminal_one_also_by_session_id(self):
        asks = [A.row(r) for r in (CARD, LOCAL, dict(LOCAL, q="ask-l2", role="other", session="sid-9"))]
        self.assertEqual([a["q"] for a in A.for_item(asks, "ops")], ["ask-l1"])
        self.assertEqual([a["q"] for a in A.for_item(asks, "renamed", "sid-9")], ["ask-l2"])
        self.assertEqual(A.for_item(asks, "renamed", "sid-none"), [])
        items = [{"name": "deployer"}, {"name": "ops"}, {"name": "idle-one"}]
        A.attach(items, asks)
        self.assertEqual([i.get("asks") for i in items], [1, 1, None])                       # the badge "❓ N"


class Latest(unittest.TestCase):
    def test_latest_never_waits_for_a_slow_ls_and_serves_the_last_read_after_it(self):
        import time
        gate = threading.Event()
        saved = (A._run, dict(A._state))
        A._state.update(val=None, t=0.0, busy=False)
        try:
            A._run = lambda args: (gate.wait(5), ls(CARD))[1]
            t0 = time.time()
            first = A.latest()
            self.assertLess(time.time() - t0, 1)                                          # returned at once, empty and unavailable
            self.assertEqual((first["available"], first["asks"]), (False, []))
            gate.set()
            for _ in range(50):
                if A._state["val"]:
                    break
                time.sleep(0.05)
            self.assertEqual([a["q"] for a in A.latest()["asks"]], ["ask-c1"])
            A.invalidate()
            self.assertEqual(A._state["t"], 0.0)
        finally:
            A._run = saved[0]
            A._state.update(saved[1])


class Answer(unittest.TestCase):
    def test_option_text_and_part_go_to_ask_answer_with_where_panel(self):
        ok = (0, json.dumps({"result": "accepted", "where": "panel", "by": "me", "answer": {"2": "a"}}), "")
        with Fake({"answer": ok}) as f:
            r = A.answer("ask-l1", 2, option=1)
            A.answer("ask-l1", None, text="1,2")
            A.answer("ask-l1", 1, text="--force")
        self.assertEqual(r["result"], "accepted")
        self.assertEqual(f.calls, [["answer", "ask-l1", "--part", "2", "--option", "1", "--where", "panel", "--json"],
                                   ["answer", "ask-l1", "--part", "1", "--text", "1,2", "--where", "panel", "--json"],
                                   ["answer", "ask-l1", "--part", "1", "--text", "--force", "--where", "panel", "--json"]])

    def test_already_and_refused_come_back_as_aimost_gave_them_even_with_a_nonzero_exit(self):
        already = {"result": "already", "where": "terminal", "by": "me", "answer": {"1": "now"}}
        refused = {"result": "refused", "why": "the question has a card", "link": "https://chat.example/pl/p1"}
        with Fake({"answer": (1, json.dumps(already), "")}):
            self.assertEqual(A.answer("ask-l1", 1, option=1), already)
        with Fake({"answer": (2, json.dumps(refused), "")}):
            self.assertEqual(A.answer("ask-c1", 1, option=1), refused)
        with Fake({"answer": (2, "", "aimost ask: no question ask-zz")}):
            r = A.answer("ask-zz", 1, option=1)
        self.assertEqual((r["result"], r["why"]), ("refused", "aimost ask: no question ask-zz"))

    def test_a_bad_request_never_reaches_aimost(self):
        with Fake({"answer": (0, "{}", "")}) as f:
            for kw in [dict(q="", option=1), dict(q="a b", option=1), dict(q="ask-1"), dict(q="ask-1", option=1, text="x"),
                       dict(q="ask-1", option=0), dict(q="ask-1", option="1"), dict(q="ask-1", option=True),
                       dict(q="ask-1", text="  "), dict(q="ask-1", text="x" * 2001), dict(q="ask-1", part=0, option=1),
                       dict(q="ask-1", part="x", option=1)]:
                with self.assertRaises(ValueError, msg=kw):
                    A.answer(**kw)
        self.assertEqual(f.calls, [])


class Attention(unittest.TestCase):
    def test_attention_carries_the_open_questions_and_the_availability(self):
        tree = {"groups": [{"name": "g", "items": []}]}
        d = A.row(CARD)
        r = attention.build(tree, path="/nonexistent", asks={"available": True, "asks": [d], "by_role": {"deployer": 1}})
        self.assertEqual((r["asks"], r["asks_available"]), ([d], True))
        r = attention.build(tree, path="/nonexistent")
        self.assertEqual((r["asks"], r["asks_available"]), ([], False))


class Routes(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, A._run, server.sess_index, A.latest)
        A.latest = A.data                                    # the async cache is tested apart
        server.cached = lambda key, ttl, fn: fn()
        server.sess_index = lambda: {"ops": {"sid": "sid-1"}}
        self.calls = []
        self.table = {"ls": ls(CARD, LOCAL), "show": (0, json.dumps(LOCAL), "")}
        A._run = lambda args: (self.calls.append(list(args)), self.table.get(args[0], (None, "", "no")))[1]
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, A._run, self.server.sess_index, A.latest = self.saved

    def call(self, path, body=None, headers=None):
        h = {"Host": "localhost", "Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), headers=h,
                                     data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                raw = e.read().decode()
                try:
                    return e.code, json.loads(raw)
                except ValueError:
                    return e.code, raw

    def test_get_asks_lists_them_and_filters_by_session(self):
        st, d = self.call("/api/asks")
        self.assertEqual((st, d["available"], [a["q"] for a in d["asks"]]), (200, True, ["ask-c1", "ask-l1"]))
        st, d = self.call("/api/asks?name=ops")
        self.assertEqual([a["q"] for a in d["asks"]], ["ask-l1"])
        st, d = self.call("/api/asks?name=nobody")
        self.assertEqual((d["available"], d["asks"]), (True, []))

    def test_an_aimost_without_ask_gives_available_false(self):
        self.table["ls"] = (2, "", "invalid choice: 'ask'")
        st, d = self.call("/api/asks")
        self.assertEqual((st, d), (200, {"available": False, "asks": [], "by_role": {}}))

    def test_get_ask_shows_one_and_404s_an_unknown(self):
        st, d = self.call("/api/ask?q=ask-l1")
        self.assertEqual((st, d["q"]), (200, "ask-l1"))
        self.table["show"] = (2, "", "no question")
        self.assertEqual(self.call("/api/ask?q=ask-zz")[0], 404)

    def test_post_answer_option_text_and_part_reach_aimost_and_the_results_come_back(self):
        self.table["answer"] = (0, json.dumps({"result": "accepted", "where": "panel", "by": "me", "answer": {"1": "now"}}), "")
        st, r = self.call("/api/ask/answer", {"q": "ask-l1", "part": 1, "option": 1})
        self.assertEqual((st, r["result"]), (200, "accepted"))
        self.call("/api/ask/answer", {"q": "ask-l1", "part": 2, "text": "1,2"})
        self.assertEqual([c for c in self.calls if c[0] == "answer"],
                         [["answer", "ask-l1", "--part", "1", "--option", "1", "--where", "panel", "--json"],
                          ["answer", "ask-l1", "--part", "2", "--text", "1,2", "--where", "panel", "--json"]])
        self.table["answer"] = (1, json.dumps({"result": "already", "where": "chat", "by": "x", "answer": {"1": "tonight"}}), "")
        self.assertEqual(self.call("/api/ask/answer", {"q": "ask-l1", "option": 1})[1]["result"], "already")
        self.table["answer"] = (2, json.dumps({"result": "refused", "why": "card", "link": "https://chat.example/pl/p1"}), "")
        st, r = self.call("/api/ask/answer", {"q": "ask-c1", "option": 1})
        self.assertEqual((st, r["result"], r["link"]), (200, "refused", "https://chat.example/pl/p1"))

    def test_post_bad_body_is_400_and_foreign_origin_is_403(self):
        n = len(self.calls)
        for body in ({}, {"q": "ask-1"}, {"q": "ask-1", "option": 1, "text": "x"}, {"q": "a b", "option": 1}):
            self.assertEqual(self.call("/api/ask/answer", body)[0], 400, body)
        self.assertEqual(len(self.calls), n)
        st, _ = self.call("/api/ask/answer", {"q": "ask-1", "option": 1}, {"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        st, _ = self.call("/api/ask/answer", {"q": "ask-1", "option": 1}, {"Host": "evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(len(self.calls), n)

    def test_the_tree_items_carry_the_question_badge(self):
        server = self.server
        saved = server.ctree.build_tree
        server.ctree.build_tree = lambda *a: {"groups": [{"name": "g", "items": [{"name": "ops"}, {"name": "deployer"}, {"name": "idle"}]}]}
        try:
            t = server.build_tree()
        finally:
            server.ctree.build_tree = saved
        self.assertEqual([i.get("asks") for i in t["groups"][0]["items"]], [1, 1, None])


class Page(unittest.TestCase):
    def read(self, rel):
        with open(os.path.join(WEB, rel), encoding="utf-8") as f:
            return f.read()

    def test_the_page_draws_questions_only_when_available_and_keeps_the_open_one_in_the_address(self):
        att, ui = self.read("views/attention.js"), self.read("ui/asks.js")
        self.assertIn("aq && aq.available", att)                                  # no `ask` in aimost: no section
        self.assertIn("route.params.q", att)                                      # `#/…?m=attention&q=<id>`
        self.assertIn("'/api/ask/answer'", ui)
        self.assertIn("if (!a.answerable)", ui)                                   # a card in chat: a link, no buttons
        self.assertIn("a.link", ui)
        self.assertIn("i.asks", self.read("views/sessions/meta.js"))              # the badge
        self.assertIn("/api/asks?name=", self.read("views/agent.js"))             # the card of the session


if __name__ == "__main__":
    unittest.main()
