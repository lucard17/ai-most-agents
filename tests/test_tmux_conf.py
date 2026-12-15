"""deploy/install-tmux-conf.sh: one marked include line in the tmux config, added once, moved with the checkout, removable."""

import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "deploy", "install-tmux-conf.sh")


def run(conf, *args):
    subprocess.run(["bash", SCRIPT, *args], check=True, capture_output=True, env=dict(os.environ, TMUX_CONF=conf))


class TmuxConf(unittest.TestCase):
    def setUp(self):
        self.conf = os.path.join(tempfile.mkdtemp(), "tmux.conf")

    def lines(self):
        with open(self.conf) as f:
            return f.read().splitlines()

    def test_added_once_and_keeps_other_lines(self):
        with open(self.conf, "w") as f:
            f.write("set -g mouse on\n")
        run(self.conf)
        run(self.conf)
        got = self.lines()
        self.assertEqual(got[0], "set -g mouse on")
        self.assertEqual(sum("Ctrl+Z guard" in x for x in got), 1)
        self.assertTrue(got[-1].startswith("source-file -q ") and got[-1].split()[2].endswith("deploy/tmux.conf"))

    def test_remove_leaves_the_rest(self):
        with open(self.conf, "w") as f:
            f.write("set -g mouse on\n")
        run(self.conf)
        run(self.conf, "--remove")
        self.assertEqual(self.lines(), ["set -g mouse on"])

    def test_the_guard_binds_ctrl_z_for_claude_only(self):
        text = open(os.path.join(os.path.dirname(SCRIPT), "tmux.conf")).read()
        self.assertIn("bind -n C-z", text)
        self.assertIn("#{m:*claude*,#{pane_current_command}}", text)
        self.assertIn("send-keys C-z", text)


if __name__ == "__main__":
    unittest.main()
