import json, os, re, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import status as sts, nodes, attention, mcode, codex, opencode, params

def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


HERE = os.path.join(os.path.dirname(__file__), "..")


class Codes(unittest.TestCase):
    def test_codes_are_ascii_and_each_has_a_russian_text(self):
        for c in sts.CODES:
            self.assertTrue(re.match(r"^[a-z_]+\Z", c), c)
            self.assertTrue(sts.TEXT[c])
        self.assertEqual(sts.text("waiting_you"), "ждёт вас")
        self.assertEqual(sts.text("nonsense"), "—")

    def test_decorate_adds_the_text_and_makes_a_foreign_status_unknown(self):
        self.assertEqual(sts.decorate({"status": "stopped"}), {"status": "stopped", "status_text": "не запущен"})
        self.assertEqual(sts.decorate({"status": "ждёт вас"}), {"status": "unknown", "status_text": "—"})   # a label is never a status
        self.assertEqual(sts.decorate({})["status"], "unknown")

    def test_marks_and_node_words_map_to_codes(self):
        self.assertEqual([sts.of_mark(m) for m in ("🔨", "✋", "💤", "⏳", "", "x")],
                         ["working", "waiting_you", "idle", "waiting_others", "unknown", "unknown"])
        self.assertEqual([sts.from_node(w) for w in ("working", "waiting-you", "idle", "waiting-others", "?")],
                         ["working", "waiting_you", "idle", "waiting_others", "unknown"])

    def test_the_tree_item_carries_both_code_and_text(self):
        import sqlite3, tempfile, server
        from collectors import registry
        old = (server.DB, server.POLL, server.tmux_items, server.sess_index)
        self.addCleanup(lambda: (setattr(server, "DB", old[0]), setattr(server, "POLL", old[1]), setattr(server, "tmux_items", old[2]), setattr(server, "sess_index", old[3])))
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.POLL = None
        server.sess_index = lambda: {}
        server.tmux_items = lambda idx: [{"name": "a", "mark": "✋", "status": "waiting_you", "mux": "tmux"}]
        items = [i for g in server.build_tree()["groups"] for i in g["items"] if i["name"] == "a"]
        self.assertEqual((items[0]["status"], items[0]["status_text"]), ("waiting_you", "ждёт вас"))


class Consumers(unittest.TestCase):
    def test_attention_picks_by_code_not_by_label(self):
        tree = {"groups": [{"name": "g", "items": [{"name": "a", "status": "waiting_you"}, {"name": "b", "status": "idle"}, {"name": "c", "status": "ждёт вас"}]}]}
        self.assertEqual([i["name"] for i in attention.build(tree, path="/nonexistent")["waiting"]], ["a"])

    def test_adapter_collectors_report_codes(self):
        it = codex.apply({"name": "x"}, {"status": "working", "model": "m"})
        self.assertEqual((it["status"], it["mark"], it["launcher"]), ("working", "🔨", "codex"))
        it = opencode.apply({"name": "x"}, {"status": "waiting_you"})
        self.assertEqual((it["status"], it["mark"]), ("waiting_you", "✋"))
        it = mcode.apply({"name": "x"}, {"status": "idle", "idle": 4})
        self.assertEqual((it["status"], it["mark"], it["idle"]), ("idle", "💤", 4))

    def test_no_python_module_compares_a_russian_status_label(self):
        bad = re.compile(r"""status["']?\)?\s*(==|!=)\s*["'](работает|простой|ждёт вас|ждёт других|не запущен)""")
        files = [os.path.join(HERE, "server.py")] + [os.path.join(HERE, "collectors", f) for f in os.listdir(os.path.join(HERE, "collectors")) if f.endswith(".py")]
        for f in files:
            self.assertIsNone(bad.search(_read(f)), f)

    def test_the_web_compares_codes_and_keeps_the_words_in_the_label_map(self):
        for rel in ("app.js", "views/sessions.js", "views/agent.js", "views/attention.js", "ui/quick.js") + tuple("views/sessions/" + n for n in sorted(os.listdir(os.path.join(HERE, "web", "views", "sessions")))):
            js = _read(os.path.join(HERE, "web", rel))
            self.assertNotRegex(js, r"status\s*===?\s*'(работает|простой|ждёт вас|не запущен)'", rel)
        kit = _read(os.path.join(HERE, "web", "ui", "kit.js"))
        for c in sts.CODES:
            self.assertIn(c + ":", kit)
        self.assertIn("a.status === 'waiting_you'", _read(os.path.join(HERE, "web", "app.js")))


if __name__ == "__main__":
    unittest.main()
