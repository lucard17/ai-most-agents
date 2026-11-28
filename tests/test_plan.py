"""plan spec — agreed plans: format and check (task 1), store (task 2), CLI (task 3), the person's commands (task 4)."""

import hashlib
import unittest

from helpers import Isolated  # noqa: F401  (later tasks)

import os

from aia import plan_format as pf
from aia import plan_store as ps

EXAMPLE = """# Plan: ai-plan inside ai-most
Goal: the ai-plan page opens in the personal chat, the CLI writes to the shared service.

Notes are free text.

| # | Step | Who | After | Done when | If not |
|---|------|-----|-------|-----------|--------|
| 1 | Mattermost plugin for ai-plan: code and regression | ai-plan | | CI green on the PR, PR merged | fix 2 |
| 2 | /plan command in the bridge | ai-most | | CI green on the PR, PR merged | fix 2: then ask |
| 3 | roll out to the personal server | devops | 1, 2 | `curl -s https://x/healthz` returns 200 | rollback |
| 4 | look at the page | alice | 3 | "ok" from alice | stop |
"""
KNOWN = {"ai-plan", "ai-most", "devops"}
PEOPLE = {"alice"}
WORDS = ["green", "merged", "deployed", "enabled", "passes", "returns", "exists", '"ok" from']


def problems(text, known=KNOWN, people=PEOPLE):
    plan, errors = pf.parse(text)
    return errors + (pf.check(plan, known, people, WORDS) if plan else [])


class Parse(unittest.TestCase):
    def test_example(self):
        plan, errors = pf.parse(EXAMPLE)
        self.assertEqual(errors, [])
        self.assertEqual(plan["title"], "ai-plan inside ai-most")
        self.assertTrue(plan["goal"].startswith("the ai-plan page"))
        self.assertEqual([s["num"] for s in plan["steps"]], [1, 2, 3, 4])
        s3 = plan["steps"][2]
        self.assertEqual((s3["who"], s3["after"], s3["if_not"]["kind"]), ("devops", [1, 2], "rollback"))
        self.assertEqual(plan["steps"][0]["if_not"], {"kind": "fix", "n": 2, "text": ""})
        self.assertEqual(plan["steps"][1]["if_not"], {"kind": "fix", "n": 2, "text": "then ask"})
        self.assertEqual(problems(EXAMPLE), [])

    def test_escaped_pipe(self):
        text = EXAMPLE.replace("look at the page", "look at a \\| b")
        plan, _ = pf.parse(text)
        self.assertEqual(plan["steps"][3]["what"], "look at a | b")

    def test_missing_parts(self):
        self.assertTrue(any("title" in p for p in problems(EXAMPLE.replace("# Plan: ai-plan inside ai-most\n", ""))))
        self.assertTrue(any("Goal" in p for p in problems(EXAMPLE.replace("Goal:", "Aim:"))))
        no_table = EXAMPLE.split("| # |")[0]
        self.assertTrue(any("table" in p for p in problems(no_table)))

    def test_sha_is_of_the_exact_bytes(self):
        self.assertEqual(pf.sha(EXAMPLE), hashlib.sha256(EXAMPLE.encode("utf-8")).hexdigest())
        self.assertNotEqual(pf.sha(EXAMPLE), pf.sha(EXAMPLE + " "))


class Check(unittest.TestCase):
    def row(self, n, who="devops", after="", done="CI green", if_not="stop"):
        return "| %s | step %s | %s | %s | %s | %s |\n" % (n, n, who, after, done, if_not)

    def plan(self, *rows):
        return "# Plan: t\nGoal: g\n\n| # | Step | Who | After | Done when | If not |\n|---|---|---|---|---|---|\n" + "".join(rows)

    def test_duplicate_number(self):
        self.assertTrue(any("step 1" in p and "repeat" in p for p in problems(self.plan(self.row(1), self.row(1)))))

    def test_unknown_actor(self):
        out = problems(self.plan(self.row(1, who="ghost")))
        self.assertTrue(any("ghost" in p for p in out), out)

    def test_after_missing_step(self):
        out = problems(self.plan(self.row(1, after="7")))
        self.assertTrue(any("7" in p and "no such step" in p for p in out), out)

    def test_cycle(self):
        out = problems(self.plan(self.row(1, after="2"), self.row(2, after="1")))
        self.assertTrue(any("cycle" in p for p in out), out)

    def test_bad_if_not(self):
        out = problems(self.plan(self.row(1, if_not="retry")))
        self.assertTrue(any("If not" in p for p in out), out)
        self.assertTrue(problems(self.plan(self.row(1, if_not="fix x"))))

    def test_done_when_must_be_checkable(self):
        out = problems(self.plan(self.row(3, done="works well")))
        self.assertIn("step 3: 'Done when' cannot be checked — give a number, a link, a command or a state", out)
        for ok in ["returns 200", "see https://ci.example/run/1", "`make test` passes", "CI green",
                   '"ok" from alice', "3 hosts", "PR merged"]:
            self.assertEqual(problems(self.plan(self.row(1, done=ok))), [], ok)

    def test_empty_actor(self):
        out = problems(self.plan(self.row(1, who="")))
        self.assertTrue(any("no actor" in p for p in out), out)


class Store(Isolated):
    def setUp(self):
        super().setUp()
        ps.write("delivery", EXAMPLE)
        self.text, self.plan, _ = ps.read("delivery")
        self.sha = pf.sha(self.text)

    def state(self):
        return ps.fold(self.plan, ps.journal("delivery"), pf.sha(ps.read("delivery")[0]))

    def ev(self, ev, step=None, sha=None, **kw):
        return ps.append("delivery", dict({"ev": ev, "step": step, "sha": sha or self.sha, "by": "x"}, **kw))

    def test_read_back_exact_bytes(self):
        self.assertEqual(self.text, EXAMPLE)
        self.assertEqual(ps.names(), ["delivery"])

    def test_append_only(self):
        self.ev("start", 1)
        first = self.read(ps.path("delivery", "journal.jsonl"))
        self.ev("done", 1, proof="x")
        self.assertTrue(self.read(ps.path("delivery", "journal.jsonl")).startswith(first))

    def test_draft_agreed_changed(self):
        self.assertEqual(self.state()["status"], "draft")
        self.ev("approve", via="terminal")
        self.assertEqual((self.state()["status"], self.state()["current"]), ("agreed", True))
        ps.write("delivery", EXAMPLE + "| 5 | extra | devops | | CI green | stop |\n")
        st = self.state()
        self.assertEqual((st["status"], st["current"]), ("changed", False))

    def test_marks_and_done(self):
        self.ev("approve")
        for n in (1, 2, 3, 4):
            self.ev("start", n)
            self.ev("done", n, proof="p%d" % n)
        st = self.state()
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["why"][3], "p3")

    def test_running_and_stopped(self):
        self.ev("approve")
        self.ev("start", 1)
        self.assertEqual(self.state()["status"], "running")
        self.ev("stop", 1, why="host gone")
        st = self.state()
        self.assertEqual((st["status"], st["marks"][1], st["why"][1]), ("stopped", "stop", "host gone"))

    def test_fix_rounds(self):
        self.ev("approve")
        for i in range(2):
            self.ev("start", 1)
            self.ev("fail", 1, why="red %d" % i)
            self.assertEqual(self.state()["marks"][1], "wait")
        self.ev("start", 1)
        self.ev("fail", 1, why="red again")
        st = self.state()
        self.assertEqual(st["marks"][1], "stop")
        self.assertEqual(st["why"][1], "3 rounds, limit 2: red again")

    def test_rollback_then_stop(self):
        self.ev("approve")
        self.ev("start", 3)
        self.ev("fail", 3, why="500")
        self.assertEqual(self.state()["marks"][3], "rollback")
        self.ev("rolled-back", 3)
        st = self.state()
        self.assertEqual((st["marks"][3], st["why"][3]), ("stop", "rolled back: 500"))

    def test_marks_of_other_content_do_not_count(self):
        self.ev("approve")
        self.ev("done", 1, sha="0" * 64, proof="x")
        self.assertEqual(self.state()["marks"][1], "wait")

    def test_names_are_not_paths(self):
        self.assertFalse(ps.valid("../x"))
        self.assertFalse(ps.valid("Big"))
        self.assertTrue(ps.valid("ai-plan-delivery"))


if __name__ == "__main__":
    unittest.main()
