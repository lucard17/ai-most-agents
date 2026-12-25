import os, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import agent, params, registry
import server
from aia import claude, config


class CardWindow(unittest.TestCase):
    def test_card_window_equals_the_core_with_a_settings_window_above_the_model_ceiling(self):
        # a session setting of 1M on a haiku session: the core caps it (200000); the card must show the same value, with the source
        sid = "11111111-2222-3333-4444-555555555555"
        cfg = config.load()
        with mock.patch("aia.session_settings.by_sid", return_value={"window": 1_000_000, "model": "haiku"}), \
             mock.patch("aia.session_settings.window_in", return_value=1_000_000):
            want = claude.session_window(cfg, sid, None, 0, "haiku")
            got = agent.session_window(sid, None, "haiku", 0)
        self.assertEqual((got["tokens"], got["source"]), want)
        self.assertEqual(got["tokens"], 200_000)

    def test_ctx_percent_takes_the_window_from_a_function_of_the_tokens(self):
        d = tempfile.mkdtemp(); sid = "33333333-2222-3333-4444-555555555555"
        os.makedirs(d + "/p")
        with open(d + "/p/%s.jsonl" % sid, "w") as f:
            f.write('{"message": {"usage": {"input_tokens": 100}}}\n')
        with mock.patch.object(server.ctree, "_projects_dirs", lambda: [d]):
            server._cache.clear()
            self.assertEqual(server.ctx_pct(sid, window=lambda t: 400), 25)


class SettingsDir(unittest.TestCase):
    def test_a_provider_config_dir_settings_file_is_read(self):
        d = "/tmp/prov/claude"
        self.assertEqual(params.settings_paths([], None, d)[0], d + "/settings.json")
        self.assertEqual(params.settings_paths([], None)[0], os.path.expanduser("~/.claude/settings.json"))


class Probe(unittest.TestCase):
    def test_two_probes_in_the_cache_window_build_the_tree_once(self):
        n = []
        server._cache.pop("tree", None)
        with mock.patch.object(server, "build_tree", lambda: n.append(1) or {"groups": []}):
            server.probe(); server.probe()
        self.assertEqual(len(n), 1)

    def test_touch_does_not_rewrite_an_unchanged_row(self):
        import sqlite3
        c = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(c, tempfile.mkdtemp())
        registry.touch(c, ["a"], now=1000)
        registry.touch(c, ["a"], now=1001)
        self.assertEqual(registry.agents(c)["a"]["seen"], 1000)
        registry.touch(c, ["a"], now=2000)
        self.assertEqual(registry.agents(c)["a"]["seen"], 2000)


if __name__ == "__main__":
    unittest.main()
