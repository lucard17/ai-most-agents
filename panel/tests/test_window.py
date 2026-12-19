import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import window as W


def fake(env="", argv=""):
    d = tempfile.mkdtemp(); os.makedirs(d + "/7")
    open(d + "/7/environ", "wb").write(env.replace(" ", "\0").encode() + b"\0")
    open(d + "/7/cmdline", "wb").write(argv.replace(" ", "\0").encode())
    return d


class T(unittest.TestCase):
    def test_order(self):
        self.assertEqual(W.context_window(7, fake("CLAUDE_CODE_MAX_CONTEXT_TOKENS=253952 AIA_CONTEXT_WINDOW=1000000")), {"tokens": 253952, "source": "environ"})
        self.assertEqual(W.context_window(7, fake(argv="claude --model sonnet[1m]"))["source"], "model-1m")
        self.assertEqual(W.context_window(7, fake("AIA_CONTEXT_WINDOW=500000")), {"tokens": 500000, "source": "aia-env"})
        self.assertEqual(W.context_window(7, fake("PATH=/x")), {"tokens": 1_000_000, "source": "default"})

    def test_bad_values_and_missing(self):
        self.assertEqual(W.context_window(7, fake("CLAUDE_CODE_MAX_CONTEXT_TOKENS=abc"))["source"], "default")
        self.assertEqual(W.context_window(None)["source"], "default")
        self.assertEqual(W.context_window(99, tempfile.mkdtemp())["source"], "default")

    def test_other_env_not_returned(self):
        r = W.context_window(7, fake("SECRET_TOKEN=abc CLAUDE_CODE_MAX_CONTEXT_TOKENS=200000"))
        self.assertEqual(set(r), {"tokens", "source"})

    def test_settings_env_wins_over_process_environ(self):
        # Claude Code applies the --settings env over its process environment (deployer: 1000000 vs 400000)
        argv = 'claude --settings {"env":{"CLAUDE_CODE_MAX_CONTEXT_TOKENS":"1000000"}}'
        self.assertEqual(W.context_window(7, fake("CLAUDE_CODE_MAX_CONTEXT_TOKENS=400000", argv=argv)), {"tokens": 1_000_000, "source": "settings"})

    def test_later_settings_win_over_earlier(self):
        # sl-clients: --settings <profile: 200000> then --settings {"env":{…:1000000}} — the later one wins
        d = tempfile.mkdtemp(); f = os.path.join(d, "go.json")
        open(f, "w").write('{"env":{"CLAUDE_CODE_MAX_CONTEXT_TOKENS":"200000"}}')
        argv = 'claude --settings %s --settings {"env":{"CLAUDE_CODE_MAX_CONTEXT_TOKENS":"1000000"}}' % f
        self.assertEqual(W.context_window(7, fake("", argv=argv)), {"tokens": 1_000_000, "source": "settings"})

    def test_settings_env_equals_form(self):
        argv = 'claude --settings={"env":{"CLAUDE_CODE_MAX_CONTEXT_TOKENS":"500000"}}'
        self.assertEqual(W.context_window(7, fake("", argv=argv)), {"tokens": 500_000, "source": "settings"})

    def test_settings_without_the_key_falls_back(self):
        argv = 'claude --settings {"env":{"OTHER":"1"}}'
        self.assertEqual(W.context_window(7, fake("CLAUDE_CODE_MAX_CONTEXT_TOKENS=400000", argv=argv)), {"tokens": 400000, "source": "environ"})

    def test_settings_broken_json_is_ignored(self):
        self.assertEqual(W.context_window(7, fake("CLAUDE_CODE_MAX_CONTEXT_TOKENS=400000", argv="claude --settings {broken")), {"tokens": 400000, "source": "environ"})


if __name__ == "__main__":
    unittest.main()
