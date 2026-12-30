"""The ai-most questions Chrome extension (panel/extension): a valid MV3 manifest, its files, and the pure matching
logic (logic.js) run by node: an open question -> the tab that holds it, the panel tab, new questions, the badge."""
import json, os, shutil, subprocess, unittest

EXT = os.path.join(os.path.dirname(__file__), "..", "extension")
LOGIC = os.path.join(EXT, "logic.js")


def node_eval(expr):
    """Evaluate an expression over logic.js's exports with node -> parsed JSON."""
    code = ("import * as L from %s;\nprocess.stdout.write(JSON.stringify((%s)));"
            % (json.dumps("file://" + os.path.abspath(LOGIC)), expr))
    r = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


CHAT = "https://chat.example/pl/"
TABS = [
    {"id": 1, "url": "http://agents.localhost/#/sessions", "title": "Workbench", "active": False},
    {"id": 2, "url": CHAT + "p1", "title": "Mattermost — thread", "active": False},
    {"id": 3, "url": "https://elsewhere.example/x", "title": "Other", "active": True},
]
ASK1 = {"q": "ask-1", "role": "deployer", "title": "Roll now?", "link": CHAT + "p1", "state": "open"}
ASK2 = {"q": "ask-2", "role": "ai-most", "title": "Which key?", "link": CHAT + "p2", "state": "open"}


class Manifest(unittest.TestCase):
    def test_manifest_is_mv3_with_the_expected_files(self):
        with open(os.path.join(EXT, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(m["manifest_version"], 3)
        for perm in ("tabs", "notifications", "storage", "scripting"):
            self.assertIn(perm, m["permissions"])
        self.assertIn("http://agents.localhost/*", m["host_permissions"])
        self.assertEqual(m["background"]["type"], "module")
        for rel in (m["background"]["service_worker"], m["action"]["default_popup"], "logic.js", "content.js",
                    "icon.png", "README.md"):
            self.assertTrue(os.path.isfile(os.path.join(EXT, rel)), rel)
        self.assertTrue(m["optional_host_permissions"])

    def test_no_other_hosts_are_hardcoded(self):
        for name in ("logic.js", "background.js", "content.js", "popup.js", "popup.html"):
            with open(os.path.join(EXT, name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("chat.btlz", text, name)
            self.assertNotIn("https://chat.", text, name)


@unittest.skipUnless(shutil.which("node"), "node is needed for logic.js")
class Logic(unittest.TestCase):
    def test_same_page_ignores_query_and_trailing_slash(self):
        r = node_eval('L.samePage("https://chat.example/pl/p1?x=1#y", "https://chat.example/pl/p1/")')
        self.assertTrue(r)
        self.assertFalse(node_eval('L.samePage("https://chat.example/pl/p1", "https://chat.example/pl/p2")'))
        self.assertFalse(node_eval('L.samePage("https://chat.example/pl/p1", "https://other.example/pl/p1")'))
        self.assertFalse(node_eval('L.samePage("not a url", "https://chat.example/pl/p1")'))

    def test_find_tab_prefers_the_exact_link_then_the_chat_origin(self):
        tabs = json.dumps(TABS)
        self.assertEqual(node_eval("L.findTab(%s, %s)" % (json.dumps(ASK1), tabs)), {"tab": TABS[1], "how": "exact"})
        ask_other = dict(ASK1, link=CHAT + "p9")
        self.assertEqual(node_eval("L.findTab(%s, %s)" % (json.dumps(ask_other), tabs)),
                         {"tab": TABS[1], "how": "origin"})
        self.assertEqual(node_eval("L.findTab(%s, %s)" % (json.dumps(dict(ASK1, link="https://nowhere.example/p")), tabs)),
                         {"tab": None, "how": ""})
        self.assertEqual(node_eval("L.findTab(%s, [])" % json.dumps(ASK1)), {"tab": None, "how": ""})

    def test_panel_tabs_badge_new_asks_marks_and_origins(self):
        self.assertEqual(node_eval("L.panelTabs(%s).map((t) => t.id)" % json.dumps(TABS)), [1])
        self.assertEqual(node_eval("L.badgeText([])"), "")
        self.assertEqual(node_eval("L.badgeText([%s, %s])" % (json.dumps(ASK1), json.dumps(ASK2))), "2")
        self.assertEqual(node_eval("L.newAsks([\"ask-1\"], %s).map((a) => a.q)" % json.dumps([ASK1, ASK2])), ["ask-2"])
        marks = node_eval("L.marks(%s, %s)" % (json.dumps([ASK1, ASK2]), json.dumps(TABS)))
        by = {m["tabId"]: m["n"] for m in marks}
        self.assertEqual(by.get(1), 2)   # the panel tab shows every open question
        self.assertEqual(by.get(2), 2)   # the chat tab (exact for ask-1, the chat origin for ask-2)
        self.assertNotIn(3, by)
        self.assertEqual(node_eval("L.markOrigins(%s)" % json.dumps([ASK1, ASK2])), ["https://chat.example/*"])
        self.assertEqual(node_eval("L.label(%s)" % json.dumps(ASK1)), "deployer: Roll now?")
        self.assertEqual(node_eval("L.openUrl(%s)" % json.dumps(ASK1)), CHAT + "p1")
        self.assertEqual(node_eval("L.openUrl({})"), "http://agents.localhost/")


if __name__ == "__main__":
    unittest.main()
