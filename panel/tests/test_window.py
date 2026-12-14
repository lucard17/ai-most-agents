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


if __name__ == "__main__":
    unittest.main()
