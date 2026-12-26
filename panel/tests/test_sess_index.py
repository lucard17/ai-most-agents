import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server


class T(unittest.TestCase):
    """sess_index: a live `claude --bg` session is an agent, a one-shot helper with a harness-derived name is not."""

    ENV_DROP = ("AIA_PROVIDERS_DIR", "AIA_CLAUDE_CONFIG_DIRS", "AIA_CONFIG_HOME")

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.old_env = {k: os.environ[k] for k in ("HOME", "XDG_CONFIG_HOME") + self.ENV_DROP if k in os.environ}
        os.environ["HOME"] = self.home
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.home, ".config")  # providers_root() reads XDG_CONFIG_HOME first
        for k in self.ENV_DROP:
            os.environ.pop(k, None)
        self.dir = os.path.join(self.home, ".claude", "sessions")
        os.makedirs(self.dir)

    def tearDown(self):
        for k in ("HOME", "XDG_CONFIG_HOME") + self.ENV_DROP:
            os.environ.pop(k, None)
        os.environ.update(self.old_env)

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

    def test_a_provider_claude_dir_session_and_transcript_are_seen(self):
        cdir = os.path.join(self.home, ".config", "providers", "go-b", "claude")
        sess = os.path.join(cdir, "sessions")
        os.makedirs(sess)
        sid = "22222222-2222-4222-8222-222222222222"
        with open(os.path.join(sess, "1.json"), "w") as f:
            json.dump({"pid": os.getpid(), "sessionId": sid, "name": "prov-builder", "status": "idle"}, f)
        pdir = os.path.join(cdir, "projects", "slug")
        os.makedirs(pdir)
        with open(os.path.join(pdir, sid + ".jsonl"), "w") as f:
            f.write(json.dumps({"message": {"model": "deepseek-v4.1-flash",
                                            "usage": {"input_tokens": 50, "cache_read_input_tokens": 250}}}) + "\n")
        self.assertEqual(sorted(server.sess_index()), ["prov-builder"])
        self.assertEqual(server.ctx_pct(sid, window=1000), 30.0)
        self.assertEqual(server.log_model(sid), "deepseek-v4.1-flash")
        from collectors import agent
        self.assertEqual(agent.session_json("prov-builder")["sessionId"], sid)


if __name__ == "__main__":
    unittest.main()
