"""plan spec — the tool hands the work over: the next actor once, the person on their steps, a stop and the end."""

import os
import unittest

from helpers import SID  # noqa: F401

from aia import plan_store as ps
from test_plan import EXAMPLE, FAKE_BRIDGE, SIDS, PlanWorld, aia


class Handover(PlanWorld):
    def setUp(self):
        super().setUp()
        self.log = os.path.join(self.tmp, "bridge.log")
        path = os.path.join(self.tmp, "aimost")
        with open(path, "w") as f:
            f.write(FAKE_BRIDGE % {"log": self.log, "rc": 0})
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        from aia import recipe
        recipe._write({"name": "worker-7", "session_id": SIDS["worker-7"], "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})

    def sent(self):
        return self.read(self.log) if os.path.exists(self.log) else ""

    def agree_now(self):
        from aia import plan as cli
        cli.handle_prompt({"session_id": "human", "prompt": "/playbook agree delivery", "cwd": self.project})

    def step(self, who, n, proof="ok"):
        self.as_(who)
        aia("start", "delivery", n)
        return aia("done", "delivery", n, "--proof", proof)

    def notices(self):
        return [(r["what"], r["step"]) for r in ps.journal("delivery") if r.get("ev") == "notified"]

    def test_agreement_announces_the_first_steps(self):
        self.agree_now()
        self.assertIn("inbox put ai-plan playbook delivery, step 1", self.sent())
        self.assertIn("inbox put ai-most playbook delivery, step 2", self.sent())
        self.assertNotIn("step 3", self.sent())
        self.assertEqual(sorted(self.notices()), [("actor", 1), ("actor", 2)])

    def test_parallel_steps_meet_once(self):
        self.agree_now()
        self.step("ai-plan", "1")
        self.assertNotIn("step 3", self.sent())
        self.step("ai-most", "2")
        self.assertEqual(self.sent().count("inbox put devops playbook delivery, step 3"), 1)
        self.as_("ai-most")
        aia("show", "delivery")
        from aia import plan_handover
        plan_handover.notify(__import__("aia.config", fromlist=["load"]).load(), "delivery")
        self.assertEqual(self.sent().count("step 3"), 1)

    def test_a_live_actor_by_role_gets_it_directly(self):
        self.world["agents"] = [{"name": "worker-7", "sessionId": SIDS["worker-7"], "kind": "background",
                                 "status": "busy", "state": "working", "pid": 4242, "cwd": self.project}]
        self.save_world()
        self.agree_now()
        self.step("ai-plan", "1")
        self.step("ai-most", "2")
        self.assertIn("inbox put worker-7 playbook delivery, step 3", self.sent())

    def test_person_step_stop_and_end_go_to_the_person(self):
        self.agree_now()
        self.step("ai-plan", "1")
        self.step("ai-most", "2")
        self.step("worker-7", "3", "200")
        self.assertIn("post --thread abcdefghijklmnopqrstuvwxyz playbook delivery, step 4", self.sent())
        self.assertIn("/playbook agree delivery 4", self.sent())
        from aia import plan as cli
        cli.handle_prompt({"session_id": "human", "prompt": "/playbook agree delivery 4", "cwd": self.project})
        self.assertIn("playbook delivery is done", self.sent())
        self.assertEqual(self.sent().count("is done"), 1)

    def test_a_stop_asks_the_person_once(self):
        self.agree_now()
        self.as_("ai-plan")
        aia("stop", "delivery", "1", "--why", "the repo is archived")
        self.assertEqual(self.sent().count("stopped at step 1"), 1)
        self.as_("ai-most")
        aia("start", "delivery", "2")
        aia("done", "delivery", "2", "--proof", "ok")
        self.assertEqual(self.sent().count("stopped at step 1"), 1)

    def test_no_bridge_and_not_running_starts_the_role(self):
        os.environ["AIA_AIMOST"] = "-"
        agents = os.path.join(self.project, ".claude", "agents")
        os.makedirs(agents)
        for r in ("ai-plan", "ai-most", "devops"):
            self.write(os.path.join(agents, r + ".md"), "---\nname: %s\n---\nx\n" % r)
        self.agree_now()
        bg = [c for c in self.calls("claude") if "--bg" in c]
        self.assertTrue(any("ai-plan" in c for c in bg), bg)

    def test_bridge_off_keeps_the_plan_off_the_chat(self):
        self.config({"playbook": {"bridge": False}}, user=True)
        self.world["agents"] = [{"name": "ai-plan", "sessionId": SIDS["ai-plan"], "id": SIDS["ai-plan"][:8], "kind": "background",
                                 "status": "idle", "state": "done", "pid": 4343, "cwd": self.project}]
        self.save_world()
        self.agree_now()
        self.assertEqual(self.sent(), "")  # no thread, no inbox, no post
        how = {r["step"]: r["how"] for r in ps.journal("delivery") if r.get("ev") == "notified"}
        self.assertNotEqual(how.get(1), "aimost")

    def test_an_edited_plan_announces_nothing(self):
        self.agree_now()
        before = self.sent()
        ps.write("delivery", ps.read("delivery")[0] + "\n")
        from aia import plan_handover, config
        self.assertEqual(plan_handover.notify(config.load(), "delivery"), [])
        self.assertEqual(self.sent(), before)


CURATED = EXAMPLE.replace("Notes are free text.", "Curator: plan-cur\nActors: devops=chat, ai-plan=cli\n\nNotes.").replace(
    "| # | Step | Who | After | Done when | If not |\n|---|------|-----|-------|-----------|--------|",
    "| # | Step | Who | After | Done when | If not | Within | Confirm |\n|---|---|---|---|---|---|---|---|").replace(
    "| fix 2 |\n| 2 |", "| fix 2 | 1h | |\n| 2 |").replace(
    "| fix 2: then ask |", "| fix 2: then ask | | |").replace("| rollback |", "| rollback | 2h | yes |").replace(
    "| stop |\n", "| stop | | |\n")


class Curated(Handover):
    def setUp(self):
        super().setUp()
        self.config({"playbook": {"actors": ["ai-plan", "ai-most", "devops", "plan-cur"]}}, user=True)
        ps.write("delivery", CURATED)

    def test_curated_plan_parses_and_checks(self):
        from aia import plan as cli, config
        self.assertEqual(cli.problems(config.load(), "delivery"), [])
        _, p, _ = ps.read("delivery")
        self.assertEqual((p["curator"], p["modes"]["devops"], p["steps"][2]["confirm"], p["steps"][0]["within"]),
                         ("plan-cur", "chat", "yes", "1h"))

    def test_thread_and_followers_at_the_agreement(self):
        self.agree_now()
        sent = self.sent()
        self.assertIn("post --new-thread playbook delivery", sent)
        for who in ("ai-plan", "ai-most", "devops", "plan-cur"):
            self.assertIn("inbox follow %s abcdefghijklmnopqrstuvwxyz" % who, sent)
        self.assertNotIn("inbox follow alice", sent)

    def test_mode_of_the_actor_is_set_at_start(self):
        self.agree_now()
        self.step("ai-plan", "1")
        self.assertIn("inbox mode ai-plan cli", self.sent())

    def test_curator_gets_the_marks_and_the_stop(self):
        self.agree_now()
        self.step("ai-plan", "1", "ci/7")
        self.assertIn("inbox put plan-cur [curator] playbook delivery: step 1 done by ai-plan: ci/7", self.sent())
        self.as_("ai-most")
        aia("stop", "delivery", "2", "--why", "bridge repo locked")
        self.assertIn("inbox put plan-cur [curator] playbook delivery stopped at step 2", self.sent())
        self.assertNotIn("post --thread abcdefghijklmnopqrstuvwxyz playbook delivery stopped", self.sent())

    def test_confirm_step_needs_the_go(self):
        self.agree_now()
        self.step("ai-plan", "1")
        self.step("ai-most", "2")
        os.environ["AIA_AIMOST"] = "-"
        self.as_("worker-7")
        rc, _, err = aia("start", "delivery", "3")
        self.assertEqual(rc, 1)
        self.assertIn("needs the person's go", err)
        from aia import plan as cli
        out = cli.handle_prompt({"session_id": "human", "prompt": "/playbook agree delivery 3", "cwd": self.project})
        self.assertIn("go for step 3", out)
        # live 2026-11-28: after the go nobody woke the actor
        # nobody to tell (no bridge, the actor is not live): not recorded as notified, so a later round tries again
        self.assertEqual([r["what"] for r in ps.journal("delivery") if r.get("ev") == "notified"].count("go"), 0)
        self.assertIn(" go: not delivered", self.read(os.path.join(self.tmp, "state", "plan.log")))
        self.assertEqual(aia("start", "delivery", "3")[0], 0)
        aia("fail", "delivery", "3", "--why", "500")
        aia("fail", "delivery", "3", "--why", "undone", "--rolled-back")

    def test_go_is_for_one_run(self):
        from aia import plan as cli
        self.agree_now()
        os.environ["AIA_AIMOST"] = "-"
        _, p, _ = ps.read("delivery")
        sha = __import__("aia.plan_format", fromlist=["sha"]).sha(ps.read("delivery")[0])
        ps.append("delivery", {"ev": "go", "step": 3, "sha": sha})
        self.assertTrue(cli.go_given("delivery", 3, sha))
        ps.append("delivery", {"ev": "start", "step": 3, "sha": sha})
        self.assertFalse(cli.go_given("delivery", 3, sha))

    def test_confirm_step_asks_through_the_bridge(self):
        self.agree_now()
        self.step("ai-plan", "1")
        self.step("ai-most", "2")
        self.as_("worker-7")
        rc, _, err = aia("start", "delivery", "3")
        self.assertEqual(rc, 0, err)
        self.assertIn("confirm --spec -", self.sent())
        self.assertIn('"do": "step 3 of playbook delivery', self.sent())

    def test_the_go_wakes_the_actor(self):
        from aia import plan as cli
        self.agree_now()
        self.step("ai-plan", "1")
        self.step("ai-most", "2")
        cli.handle_prompt({"session_id": "human", "prompt": "/playbook agree delivery 3", "cwd": self.project})
        self.assertEqual(self.sent().count("the person gave the go — aia playbook start delivery 3"), 1)

    def test_a_declined_go_stops_the_start(self):
        self.agree_now()
        self.step("ai-plan", "1")
        self.step("ai-most", "2")
        with open(os.environ["AIA_AIMOST"], "w") as f:
            f.write(FAKE_BRIDGE % {"log": self.log, "rc": 1})
        self.as_("worker-7")
        rc, _, err = aia("start", "delivery", "3")
        self.assertEqual(rc, 1)
        self.assertIn("needs the person's go", err)
        self.assertEqual([r for r in ps.journal("delivery") if r.get("ev") == "go"], [])

    def test_watch_tells_the_curator_once(self):
        from aia import plan as cli, config
        os.environ["AIA_NOW"] = "1000000"
        self.agree_now()
        self.as_("ai-plan")
        aia("start", "delivery", "1")
        from aia import plan_handover
        overdue = lambda: [g for g in plan_handover.watch(config.load()) if g[1] == "overdue"]
        self.assertEqual(overdue(), [])
        os.environ["AIA_NOW"] = str(1000000 + 3601)
        got = overdue()
        self.assertEqual([(g[0], g[1], g[2]) for g in got], [("delivery", "overdue", 1)])
        self.assertIn("[curator] playbook delivery: step 1", self.sent())
        self.assertEqual(plan_handover.watch(config.load()), [])  # nothing redelivered either

    def test_watch_hands_over_what_an_earlier_round_could_not(self):
        from aia import config, plan_handover
        real = os.environ["AIA_AIMOST"]
        os.environ["AIA_AIMOST"] = "-"
        self.agree_now()
        self.assertEqual(self.notices(), [])  # nowhere to say it: not recorded
        os.environ["AIA_AIMOST"] = real  # the bridge is back; no mark will ever come from the undelivered actor
        plan_handover.watch(config.load())
        self.assertIn("inbox put ai-plan playbook delivery, step 1", self.sent())
        self.assertEqual(sorted(w for w in self.notices() if w[0] == "actor"), [("actor", 1), ("actor", 2)])
        before = self.sent()
        plan_handover.watch(config.load())
        self.assertEqual(self.sent(), before, "once delivered, not again")

    def test_watch_does_not_record_an_overdue_notice_nobody_got(self):
        from aia import config, plan_handover
        os.environ["AIA_NOW"] = "1000000"
        self.agree_now()
        self.as_("ai-plan")
        aia("start", "delivery", "1")
        real = os.environ["AIA_AIMOST"]
        os.environ["AIA_AIMOST"] = "-"
        os.environ["AIA_NOW"] = str(1000000 + 3601)
        self.assertEqual(plan_handover.watch(config.load()), [])
        self.assertNotIn("overdue", [w for w, _ in self.notices()])
        os.environ["AIA_AIMOST"] = real
        got = plan_handover.watch(config.load())
        self.assertEqual([(g[1], g[2]) for g in got if g[1] == "overdue"], [("overdue", 1)])
        self.assertIn(("mark", "start:1:1000000.0"), [(g[1], g[2]) for g in got])  # redelivered ones are reported too

    def test_an_undelivered_notice_is_logged_once_not_at_every_pass(self):
        from aia import config, plan_handover
        os.environ["AIA_AIMOST"] = "-"
        self.agree_now()
        for _ in range(3):
            plan_handover.watch(config.load())
        log = self.read(os.path.join(self.tmp, "state", "plan.log"))
        self.assertEqual(log.count("delivery step 1 actor: not delivered"), 1)

    def test_watch_default_limit(self):
        from aia import config, plan_handover
        os.environ["AIA_NOW"] = "1000000"
        self.agree_now()
        self.as_("ai-most")
        aia("start", "delivery", "2")
        overdue = lambda: [g for g in plan_handover.watch(config.load()) if g[1] == "overdue"]
        os.environ["AIA_NOW"] = str(1000000 + 3 * 3600)
        self.assertEqual(overdue(), [])
        os.environ["AIA_NOW"] = str(1000000 + 4 * 3600 + 1)
        self.assertEqual(len(overdue()), 1)


if __name__ == "__main__":
    unittest.main()
