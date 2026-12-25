"""tmuxscan — the shared tmux window scan."""

from __future__ import annotations

from unittest import mock

from aia import tmuxscan

OUT = ("agents\t@1\tr\t10\tcodex\t%1\n"
       "view-x\t@2\tr\t11\tcodex\t%2\n"
       "agents\t@3\tother\t12\tcodex\t%3\n"
       "agents\t@4\tr\tbad\tnode\t%4\n"
       "agents\t@5\tr\t14\tbash\t%5\n")


def fake(out):
    t = mock.Mock()
    t.run.return_value = out
    return mock.patch.object(tmuxscan.terminal, "get", return_value=t)


class T(__import__("unittest").TestCase):
    def test_filters_name_views_and_command(self):
        with fake(OUT):
            rows = tmuxscan.windows({}, "r", lambda c: c in ("codex", "node"))
        self.assertEqual(rows, [{"tsession": "agents", "wid": "@1", "pid": 10},
                                {"tsession": "agents", "wid": "@4", "pid": 0}])

    def test_pane_and_no_tmux(self):
        with fake(OUT):
            self.assertEqual(tmuxscan.windows({}, "r", lambda c: c == "codex", pane=True)[0]["pane"], "%1")
        with fake(None):
            self.assertEqual(tmuxscan.windows({}, "r", lambda c: True), [])

    def test_wait_live(self):
        with mock.patch.object(tmuxscan.time, "sleep"):
            self.assertIsNone(tmuxscan.wait_live(lambda: [1], 1, "x %d"))
            self.assertEqual(tmuxscan.wait_live(lambda: [], 0.01, "gone in %d s"), "gone in 0 s")
