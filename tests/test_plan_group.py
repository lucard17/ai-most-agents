"""playbook spec (change playbook-group-actor) — a step may name several performers; a started step can be taken over."""

import os
import unittest

from helpers import Isolated  # noqa: F401

from aia import plan as cli
from aia import plan_format as pf
from aia import plan_store as ps
from test_plan import EXAMPLE, KNOWN, PEOPLE, WORDS, PlanWorld, aia

GROUP = EXAMPLE.replace("| 1 | Mattermost plugin for ai-plan: code and regression | ai-plan |",
                        "| 1 | Mattermost plugin for ai-plan: code and regression | ai-plan, ai-most |")


class Parse(unittest.TestCase):
    def check(self, text):
        plan, errors = pf.parse(text)
        return errors + (pf.check(plan, KNOWN, PEOPLE, WORDS) if plan else [])

    def test_a_list_keeps_the_text_and_has_performers(self):
        plan, errors = pf.parse(GROUP)
        self.assertEqual(errors, [])
        self.assertEqual(plan["steps"][0]["who"], "ai-plan, ai-most")
        self.assertEqual(pf.performers(plan["steps"][0]["who"]), ["ai-plan", "ai-most"])
        self.assertEqual(pf.performers("devops"), ["devops"])
        self.assertEqual(self.check(GROUP), [])

    def test_check_refuses_a_bad_list(self):
        self.assertTrue(any("unknown actor" in p for p in self.check(GROUP.replace("ai-plan, ai-most", "ai-plan, nobody"))))
        self.assertTrue(any("twice" in p for p in self.check(GROUP.replace("ai-plan, ai-most", "ai-plan, ai-plan"))))
        self.assertTrue(any("empty" in p for p in self.check(GROUP.replace("ai-plan, ai-most", "ai-plan,"))))
        self.assertTrue(any("person" in p for p in self.check(GROUP.replace("ai-plan, ai-most", "alice, ai-most"))))
        self.assertTrue(any("person" in p for p in self.check(GROUP.replace("ai-plan, ai-most", "alice, alice2"))))

    def test_actors_line_accepts_a_listed_performer(self):
        text = GROUP.replace("Goal:", "Actors: ai-most=cli\nGoal:", 1)
        plan, errors = pf.parse(text)
        self.assertEqual([p for p in pf.check(plan, KNOWN, PEOPLE, WORDS) if "Actors" in p], [])

    def test_a_one_name_step_fingerprint_is_unchanged(self):
        plan, _ = pf.parse(EXAMPLE)
        self.assertEqual(sorted(plan["steps"][0]), sorted(pf.parse(EXAMPLE)[0]["steps"][0]))
        self.assertNotIn("performers", plan["steps"][0])


class Group(PlanWorld):
    def setUp(self):
        super().setUp()
        ps.write("delivery", GROUP)
        self.agree()

    def start(self, who, n="1"):
        self.as_(who)
        return aia("start", "delivery", n)

    def test_either_listed_performer_starts_and_the_second_start_is_refused(self):
        rc, _, err = self.start("ai-most")
        self.assertEqual(rc, 0, err)
        rc, _, err = self.start("ai-plan")
        self.assertEqual(rc, 1)
        self.assertIn("ai-most", err)  # names the holder
        self.assertEqual(cli.load("delivery")[3]["holder"][1]["as"], "ai-most")

    def test_a_non_listed_actor_is_refused(self):
        self.as_("worker-7")
        self.assertEqual(aia("start", "delivery", "1")[0], 1)

    def test_only_the_holder_marks_done(self):
        self.start("ai-most")
        self.as_("ai-plan")
        rc, _, err = aia("done", "delivery", "1", "--proof", "CI green on the PR, PR merged")
        self.assertEqual(rc, 1)
        self.assertIn("ai-most", err)
        self.as_("ai-most")
        self.assertEqual(aia("done", "delivery", "1", "--proof", "CI green on the PR, PR merged")[0], 0)

    def test_two_starts_in_the_journal_first_wins(self):
        # the lock did not exist (or another tool wrote): the fold keeps the first start as the holder
        text, plan, sha, st = cli.load("delivery")
        for who in ("ai-most", "ai-plan"):
            ps.append("delivery", {"ev": "start", "step": 1, "by": who, "as": who, "sha": sha, "sfp": ps.step_fp(plan["steps"][0])})
        ps.append("delivery", {"ev": "done", "step": 1, "by": "ai-plan", "as": "ai-plan", "sha": sha,
                               "sfp": ps.step_fp(plan["steps"][0]), "proof": "x"})
        st = cli.load("delivery")[3]
        self.assertEqual(st["holder"][1]["as"], "ai-most")
        self.assertEqual(st["marks"][1], "run")  # the non-holder's done is ignored

    def test_take_hands_a_started_step_over(self):
        self.start("ai-most")
        self.as_("ai-plan")
        rc, _, err = aia("take", "delivery", "1", "--why", "session died")
        self.assertEqual(rc, 0, err)
        rec = [r for r in ps.journal("delivery") if r.get("ev") == "take"][0]
        self.assertEqual((rec["from"], rec["as"], rec["why"]), ("ai-most", "ai-plan", "session died"))
        self.assertTrue(rec["sha"] and rec["sfp"])
        self.as_("ai-most")
        rc, _, err = aia("done", "delivery", "1", "--proof", "CI green on the PR, PR merged")
        self.assertEqual(rc, 1)
        self.assertIn("ai-plan", err)
        self.as_("ai-plan")
        self.assertEqual(aia("done", "delivery", "1", "--proof", "CI green on the PR, PR merged")[0], 0)
        self.assertTrue(cli.load("delivery")[3]["current"])  # the agreement is untouched

    def test_take_is_refused_where_it_makes_no_sense(self):
        self.as_("ai-plan")
        self.assertEqual(aia("take", "delivery", "1", "--why", "x")[0], 1)  # waiting: just start it
        self.start("ai-most")
        self.as_("ai-most")
        rc, _, err = aia("take", "delivery", "1", "--why", "x")  # the holder itself
        self.assertEqual(rc, 1)
        self.as_("worker-7")
        self.assertEqual(aia("take", "delivery", "1", "--why", "x")[0], 1)  # not listed
        self.as_("ai-plan")
        self.assertEqual(aia("take", "delivery", "1")[0], 2)  # no reason
        self.as_("ai-most")
        aia("done", "delivery", "1", "--proof", "CI green on the PR, PR merged")
        self.as_("ai-plan")
        self.assertEqual(aia("take", "delivery", "1", "--why", "x")[0], 1)  # done

    def test_take_on_a_one_name_step_is_refused(self):
        self.assertEqual(self.start("ai-most", "2")[0], 0)
        rc, _, err = aia("take", "delivery", "2", "--why", "x")  # its own actor, a step with one performer
        self.assertEqual(rc, 1)
        self.assertIn("one performer", err)

    def test_a_take_record_on_a_done_step_changes_nothing(self):
        self.start("ai-most")
        text, plan, sha, st = cli.load("delivery")
        self.as_("ai-most")
        aia("done", "delivery", "1", "--proof", "CI green on the PR, PR merged")
        ps.append("delivery", {"ev": "take", "step": 1, "by": "ai-plan", "as": "ai-plan", "from": "ai-most", "sha": sha,
                               "sfp": ps.step_fp(plan["steps"][0])})
        self.assertEqual(cli.load("delivery")[3]["holder"][1]["as"], "ai-most")

    def test_start_waits_for_the_lock(self):
        import threading
        import time
        self.as_("ai-most")
        done = []
        with ps.locked("delivery"):
            t = threading.Thread(target=lambda: done.append(aia("start", "delivery", "1")[0]))
            t.start()
            time.sleep(0.4)
            self.assertEqual(done, [])  # the start is waiting for the writer that holds the lock
        t.join(5)
        self.assertEqual(done, [0])

    def test_take_after_a_reagreement_still_counts(self):
        self.start("ai-most")
        self.as_("ai-plan")
        aia("take", "delivery", "1", "--why", "x")
        ps.write("delivery", GROUP.replace("look at the page", "look at the new page"))  # an edit of another step
        self.agree()
        st = cli.load("delivery")[3]
        self.assertEqual((st["marks"][1], st["holder"][1]["as"]), ("run", "ai-plan"))

    def test_a_one_name_step_is_marked_by_any_session_of_the_role(self):
        self.as_("ai-most")
        self.assertEqual(aia("start", "delivery", "2")[0], 0)
        self.assertEqual(aia("done", "delivery", "2", "--proof", "CI green on the PR, PR merged")[0], 0)


if __name__ == "__main__":
    unittest.main()
