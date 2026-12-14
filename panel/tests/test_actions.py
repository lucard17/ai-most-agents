import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import actions

N = {"a-b", "deployer"}


class T(unittest.TestCase):
    def test_up_defaults_to_tmux_and_provider(self):
        self.assertEqual(actions.build("up", "deployer", "go", True, N)[1:], ["up", "deployer", "--mux", "tmux", "--provider", "go", "--dry"])
        self.assertEqual(actions.build("restart", "a-b", "", False, N)[1:], ["restart", "a-b"])

    def test_move_close_compact(self):
        self.assertEqual(actions.build("close", "deployer", "", True, N)[1:], ["deployer"])
        self.assertEqual(actions.build("close", "deployer", "", False, N)[1:], ["deployer", "--yes"])
        self.assertIsNone(actions.build("compact", "deployer", "", True, N))              # показ без команды
        self.assertEqual(actions.build("compact", "deployer", "", False, N)[1:4], ["put", "deployer", actions.COMPACT_TEXT.format(n="deployer")])
        self.assertIsNone(actions.build("forget", "deployer", "", False, N))

    def test_refusals(self):
        for a, n, p in [("rm", "deployer", ""), ("up", "x y", ""), ("up", "unknown", ""), ("up", "deployer", "evil"), ("up", "; ls", ""), ("up", "../x", ""),
                        ("close", "deployer", "go"), ("up", "deployer\n", "")]:
            with self.assertRaises(ValueError, msg=(a, n, p)):
                actions.build(a, n, p, True, N)


if __name__ == "__main__":
    unittest.main()
