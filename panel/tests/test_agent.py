import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import agent


class T(unittest.TestCase):
    def test_inbox_unread_by_cursor(self):
        d = tempfile.mkdtemp()
        os.environ['AIMOST_INBOX_DIR'] = d
        self.addCleanup(os.environ.pop, 'AIMOST_INBOX_DIR', None)
        ev = [{"at": "2026-12-14T10:00:00+03:00", "from": "a", "kind": "message", "text": "x" * 500}, {"at": "t2", "from": "b", "kind": "notice", "text": "y"}, {"at": "t3", "from": "c", "kind": "message", "text": "z"}]
        open(d + "/r.jsonl", "w").write("\n".join(json.dumps(e) for e in ev) + "\n\nнеjson\n")
        open(d + "/r.cursor", "w").write("1")
        r = agent.inbox_events("r")
        self.assertEqual(r["unread"], 4)                                    # строк 5, курсор 1
        self.assertEqual(len(r["events"][-1]["text"]), 300)                   # текст обрезается
        self.assertEqual(r["events"][-1]["read"], True)                       # самое старое — до курсора
        self.assertFalse(r["events"][0]["read"])

    def test_flat_hides_internals(self):
        t = {"groups": [{"name": "g", "items": [{"name": "a", "status": "idle", "mux": "tmux", "ctx": 5, "pane": 3, "window": "@1", "zsession": "z"}]}]}
        r = agent.flat(t)
        self.assertEqual(r[0]["group"], "g")
        self.assertEqual(r[0]["ctx"], 5)
        self.assertNotIn("pane", r[0])
        self.assertNotIn("window", r[0])

    def test_missing_inbox(self):
        os.environ['AIMOST_INBOX_DIR'] = tempfile.mkdtemp()
        self.addCleanup(os.environ.pop, 'AIMOST_INBOX_DIR', None)
        self.assertEqual(agent.inbox_events("none"), {"events": [], "total": 0, "unread": 0})

    def test_card_carries_the_inbox_mode(self):
        import unittest.mock as mock
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "inbox"))
        env = {"AIMOST_INBOX_DIR": os.path.join(d, "inbox"), "AIMOST_WAKE_LIST": os.path.join(d, "wake.list")}
        open(env["AIMOST_WAKE_LIST"], "w").write('version = 1\n\n[[entry]]\nname = "a"\n')
        with mock.patch.dict(os.environ, env), mock.patch.object(agent, "session_json", return_value=None), \
             mock.patch.object(agent, "_params", return_value={"groups": []}), \
             mock.patch.object(agent, "_identity", return_value=None), mock.patch.object(agent, "_focus", return_value=None):
            r = agent.card("a", {"name": "a", "mux": "tmux"})
        self.assertEqual(r["inbox_mode"], {"mode": "chat", "value": "auto", "source": "wake list", "global": "off"})

    def test_card_takes_the_window_of_a_codex_role_from_its_rollout(self):
        import unittest.mock as mock
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "inbox"))
        env = {"AIMOST_INBOX_DIR": os.path.join(d, "inbox"), "AIMOST_WAKE_LIST": os.path.join(d, "wake.list")}
        open(env["AIMOST_WAKE_LIST"], "w").write('version = 1\n\n[[entry]]\nname = "a"\nadapter = "codex"\n')
        with mock.patch.dict(os.environ, env), mock.patch.object(agent, "session_json", return_value=None), \
             mock.patch.object(agent, "_params", return_value={"groups": []}), \
             mock.patch.object(agent, "_identity", return_value=None), mock.patch.object(agent, "_focus", return_value=None):
            r = agent.card("a", {"name": "a", "mux": "tmux", "launcher": "codex", "ctx_window": 828400})
        self.assertEqual(r["window"], {"tokens": 828400, "source": "rollout"})

    def test_focus_reads_the_home_focus_md_bounded(self):
        import unittest.mock as mock
        src = os.path.join(os.path.dirname(__file__), "..", "..", "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        import aia.config as acfg, aia.home as ahome, aia.recipe as arecipe
        d = tempfile.mkdtemp()
        open(os.path.join(d, "focus.md"), "w", encoding="utf-8").write("# Фокус\n- шаг 1\n")
        with mock.patch.object(acfg, "load", return_value={}), \
             mock.patch.object(arecipe, "read", return_value={"session_id": "s1"}), \
             mock.patch.object(ahome, "home_of", return_value=d):
            self.assertEqual(agent._focus("a"), "# Фокус\n- шаг 1")
        with mock.patch.object(acfg, "load", return_value={}), \
             mock.patch.object(arecipe, "read", return_value={}), \
             mock.patch.object(ahome, "home_of", return_value=None):
            self.assertIsNone(agent._focus("a"))


if __name__ == "__main__":
    unittest.main()
