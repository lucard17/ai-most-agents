import json, os, re, sys, tempfile, unittest
import unittest.mock as mock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import agent, inbox_mode, params

def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


HERE = os.path.join(os.path.dirname(__file__), "..")


class OneInboxDir(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for k in ("AIMOST_INBOX_DIR", "AIMOST_STATE_DIR"):
            self.addCleanup(os.environ.pop, k, None) if k not in os.environ else None

    def put(self, root, name="r", lines=3, cursor=1):
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, name + ".jsonl"), "w") as f:
            f.write("".join(json.dumps({"at": "t%d" % i, "from": "x", "kind": "message", "text": "m"}) + "\n" for i in range(lines)))
        with open(os.path.join(root, name + ".cursor"), "w") as f:
            f.write(str(cursor))

    def test_the_inbox_dir_override_is_honoured_by_the_badge_the_card_and_the_probe(self):
        import server
        root = os.path.join(self.d, "custom")
        self.put(root)
        with mock.patch.dict(os.environ, {"AIMOST_INBOX_DIR": root}):
            server._cache.clear()
            self.assertEqual(server.unread("r"), 2)                       # the tree badge
            self.assertEqual(agent.inbox_events("r")["unread"], 2)        # the card feed
            self.assertEqual(inbox_mode.inbox_dir(), inbox_mode.Path(root))   # the mode badge and the probe
        server._cache.clear()

    def test_the_state_dir_override_moves_inbox_and_reminders_together(self):
        state = os.path.join(self.d, "st")
        self.put(os.path.join(state, "inbox"), "q", lines=2, cursor=0)
        os.makedirs(os.path.join(state, "reminders"))
        with open(os.path.join(state, "reminders", "q.json"), "w") as f:
            json.dump({"items": [{}, {}, {}]}, f)
        env = {"AIMOST_STATE_DIR": state}
        with mock.patch.dict(os.environ, env), mock.patch.dict(os.environ, {"AIMOST_INBOX_DIR": ""}):
            os.environ.pop("AIMOST_INBOX_DIR")
            self.assertEqual(inbox_mode.unread_count("q"), 2)
            self.assertEqual(agent.inbox_events("q")["total"], 2)
            self.assertEqual(params.extras_for("q", None)["reminders"], 3)

    def test_nobody_else_spells_the_default_inbox_path(self):
        files = [os.path.join(HERE, "server.py")] + [os.path.join(HERE, "collectors", f) for f in os.listdir(os.path.join(HERE, "collectors")) if f.endswith(".py")]
        for f in files:
            if f.endswith("inbox_mode.py"):
                continue
            text = _read(f)
            self.assertNotIn("aimost/inbox", text, f)
            self.assertNotIn("aimost/reminders", text, f)


if __name__ == "__main__":
    unittest.main()
