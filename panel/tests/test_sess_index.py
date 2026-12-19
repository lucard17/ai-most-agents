import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server


class T(unittest.TestCase):
    """sess_index: a live `claude --bg` session is an agent, a one-shot helper with a harness-derived name is not."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        self.dir = os.path.join(self.home, ".claude", "sessions")
        os.makedirs(self.dir)

    def tearDown(self):
        if self.old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old_home

    def put(self, pid, name, source="user"):
        j = {"pid": pid, "sessionId": "s-" + name, "name": name, "status": "idle"}
        if source is not None:
            j["nameSource"] = source
        with open(os.path.join(self.dir, f"{pid}.json"), "w") as f:
            json.dump(j, f)

    def test_a_derived_name_is_not_an_agent(self):
        # the ai-most wake courier: claude -p in ~/.local/state/aimost/wake, named `wake-3f` by the harness
        self.put(os.getpid(), "wake-3f", "derived")
        self.assertEqual(server.sess_index(), {})

    def test_a_user_named_session_is_an_agent(self):
        self.put(os.getpid(), "builder", "user")
        self.assertEqual(sorted(server.sess_index()), ["builder"])

    def test_a_session_without_name_source_is_kept(self):
        self.put(os.getpid(), "old-role", None)                      # older harness: no nameSource field
        self.assertEqual(sorted(server.sess_index()), ["old-role"])

    def test_a_dead_pid_is_skipped(self):
        self.put(999999999, "gone", "user")
        self.assertEqual(server.sess_index(), {})


if __name__ == "__main__":
    unittest.main()
