"""playbook surface (change playbook-command) — the store root is {data}/playbooks/, moved once from {data}/plans/."""

import os
import unittest

from helpers import Isolated

from aia import plan_store as ps
from test_plan import EXAMPLE, aia

DATA = lambda t: os.path.join(t.tmp, "data")  # AIA_DATA_DIR of the isolated world


def old_dir(t, name="delivery"):
    d = os.path.join(DATA(t), "plans", name)
    os.makedirs(d, exist_ok=True)
    return d


class Store(Isolated):
    def test_writes_go_to_playbooks(self):
        path = ps.write("delivery", EXAMPLE)
        self.assertEqual(path, os.path.join(DATA(self), "playbooks", "delivery", "plan.md"))
        self.assertFalse(os.path.exists(os.path.join(DATA(self), "plans")))

    def test_an_old_store_moves_once_on_first_touch(self):
        d = old_dir(self)
        with open(os.path.join(d, "plan.md"), "w", encoding="utf-8") as f:
            f.write(EXAMPLE)
        with open(os.path.join(d, "journal.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"ev": "approve", "by": "alice", "via": "terminal", "sha": "deadbeef"}\n')
        self.assertEqual(ps.names(), ["delivery"])
        self.assertFalse(os.path.exists(os.path.join(DATA(self), "plans")))  # moved, not copied
        self.assertEqual(ps.path("delivery"), os.path.join(DATA(self), "playbooks", "delivery"))
        self.assertEqual(ps.journal("delivery")[0]["by"], "alice")  # the journal survived

    def test_the_move_happens_under_a_tool_call(self):
        d = old_dir(self)
        with open(os.path.join(d, "plan.md"), "w", encoding="utf-8") as f:
            f.write(EXAMPLE)
        rc, out, err = aia("show", "delivery")
        self.assertEqual(rc, 0, err)
        self.assertIn("delivery —", out)
        self.assertFalse(os.path.exists(os.path.join(DATA(self), "plans")))

    def test_playbooks_wins_when_both_exist(self):
        os.makedirs(os.path.join(DATA(self), "playbooks", "fresh"), exist_ok=True)
        old_dir(self)  # a left-over old dir is not touched and not read
        self.assertEqual(ps.names(), [])  # `fresh` has no plan.md — nothing is a playbook
        self.assertTrue(os.path.isdir(os.path.join(DATA(self), "plans")))


if __name__ == "__main__":
    unittest.main()
