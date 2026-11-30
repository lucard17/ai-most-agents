"""plan spec (change plan-blocks) — running a block plan: conditions, loops, recovery; a concept + values pair."""

import os
import unittest

from helpers import SID  # noqa: F401

from aia import plan as cli
from aia import plan_store as ps
from test_plan import PlanWorld, aia
from test_plan_blocks import BLOCKS

# actors of the example as sessions of the test world
RUN = BLOCKS.replace("ops-curator", "ai-most").replace("who:     ops", "who:     ai-plan")


class Run(PlanWorld):
    def setUp(self):
        super().setUp()
        os.environ["AIA_AIMOST"] = "-"
        ps.write("move", RUN)

    def agree(self, name="move"):
        return cli.handle_prompt({"session_id": "human", "prompt": "/agree %s" % name, "cwd": self.project})

    def marks(self, name="move"):
        return cli.load(name)[3]["marks"]

    def do(self, step, proof="ok", who="ai-plan"):
        self.as_(who)
        rc, _, err = aia("start", "move", step)
        self.assertEqual(rc, 0, err)
        rc, _, err = aia("done", "move", step, "--proof", proof)
        self.assertEqual(rc, 0, err)

    def go(self, step):
        return cli.handle_prompt({"session_id": "human", "prompt": "/agree move %s" % step, "cwd": self.project})

    def test_check_and_agree(self):
        self.assertEqual(cli.problems(__import__("aia.config", fromlist=["x"]).load(), "move"), [])
        self.assertIn("agreed move", self.agree())

    def test_condition_no_skips_its_branch(self):
        self.agree()
        self.do("preflight")
        self.as_("ai-plan")
        rc, _, err = aia("start", "move", "carried")
        self.assertEqual(rc, 1)
        self.assertIn("carried is a condition", err)
        rc, out, err = aia("decide", "move", "carried", "no", "--proof", "test -f exits 1")
        self.assertEqual(rc, 0, err)
        m = self.marks()
        self.assertEqual((m["carried"], m["carry-opt"]), ("done", "skip"))
        self.assertIn("switch", [s["num"] for s in cli.ready(cli.load("move")[1], cli.load("move")[3])])

    def test_condition_answered_once_by_its_actor(self):
        self.agree()
        self.do("preflight")
        self.as_("ai-most")
        rc, _, err = aia("decide", "move", "carried", "yes", "--proof", "x")
        self.assertEqual(rc, 1)
        self.assertIn("condition carried is ai-plan's", err)
        self.as_("ai-plan")
        self.assertEqual(aia("decide", "move", "carried", "yes", "--proof", "exits 0")[0], 0)
        rc, _, err = aia("decide", "move", "carried", "no", "--proof", "x")
        self.assertEqual(rc, 1)
        self.assertIn("carried was decided yes", err)
        self.assertEqual(self.marks()["carry-opt"], "wait")

    def test_condition_needs_its_after_and_a_proof(self):
        self.agree()
        self.as_("ai-plan")
        rc, _, err = aia("decide", "move", "carried", "no", "--proof", "x")
        self.assertEqual(rc, 1)
        self.assertIn("waits for step preflight", err)
        self.do("preflight")
        rc, _, err = aia("decide", "move", "carried", "no")
        self.assertEqual(rc, 1)
        self.assertIn("a proof is required", err)

    def test_person_decides_a_persons_condition(self):
        ps.write("move", RUN.replace("if carried: `ssh host-a test -f /opt/app/.deployed-after-leave` exits 0\n"
                                     "  who:     ai-plan", "if carried: is the window now?\n  who:     alice"))
        self.agree()
        self.do("preflight")
        out = cli.handle_prompt({"session_id": "human", "prompt": "/agree move carried no", "cwd": self.project})
        self.assertIn("carried decided no", out)
        self.assertEqual(self.marks()["carry-opt"], "skip")

    def test_confirm_step_then_failure_runs_the_recovery(self):
        self.agree()
        self.do("preflight")
        self.as_("ai-plan")
        aia("decide", "move", "carried", "no", "--proof", "exits 1")
        rc, _, err = aia("start", "move", "switch-back")
        self.assertEqual(rc, 1)
        self.assertIn("switch-back is a recovery", err)
        self.assertEqual(aia("start", "move", "switch")[0], 1)  # Confirm: needs the go
        self.assertIn("go for step switch", self.go("switch"))
        self.assertEqual(aia("start", "move", "switch")[0], 0)
        rc, out, _ = aia("fail", "move", "switch", "--why", "check red")
        self.assertIn("recovery switch-back is handed", out)
        m = self.marks()
        self.assertEqual((m["switch"], m["switch-back"]), ("stop", "wait"))
        self.do("switch-back", "200 on host-a")
        st = cli.load("move")[3]
        self.assertEqual(st["status"], "stopped")
        self.assertEqual(st["why"]["switch"], "failed → recovery switch-back: check red")
        notes = [(r["what"], r["step"]) for r in ps.journal("move") if r.get("ev") == "notified"]
        self.assertIn(("recovered", "switch-back"), notes)

    def test_loop_steps_each_and_after_waits_for_all(self):
        self.agree()
        self.do("preflight")
        self.as_("ai-plan")
        aia("decide", "move", "carried", "no", "--proof", "exits 1")
        self.go("switch")
        self.do("switch")
        self.do("gateway[gw-1]")
        self.assertEqual(aia("start", "move", "accept")[0], 1)
        self.do("gateway[gw-2]")
        self.do("accept")
        self.do("report", "https://chat.example/p/1", who="ai-most")
        st = cli.load("move")[3]
        self.assertEqual(st["status"], "done")  # recoveries stay off, the skipped step counts as done
        self.assertEqual((st["marks"]["switch-back"], st["marks"]["carry-opt"]), ("off", "skip"))

    def test_one_go_for_a_confirm_loop(self):
        ps.write("move", RUN.replace("for gw in gw-1, gw-2:", "for gw in gw-1, gw-2 confirm:"))
        self.agree()
        self.do("preflight")
        self.as_("ai-plan")
        aia("decide", "move", "carried", "no", "--proof", "exits 1")
        self.go("switch")
        self.do("switch")
        self.assertEqual(aia("start", "move", "gateway[gw-1]")[0], 1)
        self.go("gateway[gw-1]")
        self.do("gateway[gw-1]")
        self.assertEqual(aia("start", "move", "gateway[gw-2]")[0], 0)  # the loop's go covers it


CONCEPT = RUN.replace("host-a", "${OLD}").replace("host-b", "${NEW}").replace("gw-1, gw-2", "${GATEWAYS}")
VALUES = """# case: the maintenance of host-a, decided by alice on 30.11
OLD=host-a
NEW=host-b
GATEWAYS=gw-1 gw-2
"""


class Pair(PlanWorld):
    def setUp(self):
        super().setUp()
        os.environ["AIA_AIMOST"] = "-"
        self.concept = os.path.join(self.tmp, "repo", "host-works", "app-move.md")
        self.values = os.path.join(self.tmp, "repo", "environments", "app-to-b.env")
        self.write(self.concept, CONCEPT)
        self.write(self.values, VALUES)

    def new(self, name="app-to-b", values=None):
        return aia("new", name, "--concept", self.concept, "--values", values or self.values)

    def test_pair_checks_shows_expanded_and_is_not_copied(self):
        rc, out, err = self.new()
        self.assertEqual(rc, 0, err)
        self.assertFalse(os.path.exists(ps.path("app-to-b", "plan.md")))
        self.assertEqual(aia("check", "app-to-b")[0], 0)
        rc, out, _ = aia("show", "app-to-b")
        self.assertIn("mover verify", out)
        self.assertIn("rsync /opt/app from host-a to host-b", out)   # the expanded text, before the agreement
        import re
        self.assertEqual(re.findall(r"\$\{[A-Z]", out.split("-" * 40)[0]), [])  # loop vars stay, values are in
        self.assertIn("concept  %s  sha256 " % self.concept, out)
        self.assertIn("gateway[gw-2]", out)

    def test_a_typo_in_the_values(self):
        self.write(self.values, VALUES.replace("NEW=", "NEWW="))
        self.new()
        rc, _, err = aia("check", "app-to-b")
        self.assertEqual(rc, 1)
        self.assertIn("unexpanded ${NEW} — no such value", err)
        self.assertIn("value NEWW is not used by the concept", err)

    def test_an_edit_of_the_concept_withdraws_every_case(self):
        back = os.path.join(self.tmp, "repo", "environments", "app-back.env")
        self.write(back, VALUES.replace("OLD=host-a\nNEW=host-b", "OLD=host-b\nNEW=host-a"))
        self.new()
        self.new("app-back", back)
        for n in ("app-to-b", "app-back"):
            self.assertIn("agreed %s" % n, cli.handle_prompt({"session_id": "h", "prompt": "/agree " + n,
                                                               "cwd": self.project}))
            self.assertTrue(cli.load(n)[3]["current"])
        self.write(self.concept, CONCEPT.replace("mover verify", "mover verify --strict"))
        for n in ("app-to-b", "app-back"):
            rc, out, _ = aia("show", n)
            self.assertIn("not agreed: concept %s changed after the agreement" % self.concept, out)
            self.as_("ai-plan")
            self.assertEqual(aia("start", n, "preflight")[0], 1)

    def test_the_digest_is_of_the_two_files(self):
        self.new()
        sha1 = cli.load("app-to-b")[2]
        self.write(self.values, VALUES + "# a comment the person reads is agreed too\n")
        self.assertNotEqual(cli.load("app-to-b")[2], sha1)

    def test_the_name_of_the_case_is_built_in(self):
        self.write(self.concept, CONCEPT.replace("a link to the post https://chat.example/p/1",
                                                 "a link to the post https://chat.example/p/1 about ${PLAN}"))
        self.new()
        self.assertEqual(aia("check", "app-to-b")[0], 0)
        self.assertIn("about app-to-b", aia("show", "app-to-b", "--full")[1])
        self.write(self.values, VALUES + "PLAN=x\n")
        self.assertIn("values: PLAN is built in", aia("check", "app-to-b")[2])

    def test_show_aligns_ids_and_says_what_counts_as_done(self):
        self.write(self.values, VALUES.replace("gw-1 gw-2", "gw-1 a-much-longer-gateway-name"))
        self.new()
        out = aia("show", "app-to-b")[1].split("-" * 40)[-1]
        rows = [l for l in out.splitlines() if "ai-plan" in l or "ai-most" in l]
        cols = {l.index(" ai-") for l in rows}
        self.assertEqual(len(cols), 1, rows)
        self.assertIn("preflight — ensure: `mover verify` exits 0", out)

    def test_render_needs_no_local_state(self):
        data = os.environ["AIA_DATA_DIR"]
        rc, out, err = aia("render", "--concept", self.concept, "--values", self.values)
        self.assertEqual(rc, 0, err)
        self.assertIn("rsync /opt/app from host-a to host-b", out)
        self.assertIn("digest   ", out)
        self.assertIn("gateway[gw-2]", out)
        self.assertFalse(os.path.exists(os.path.join(data, "plans", "app-to-b")))

    def test_render_finds_the_concept_named_by_the_values(self):
        self.write(self.values, "# concept: host-works/app-move.md\n" + VALUES)
        import subprocess
        subprocess.run(["git", "init", "-q", os.path.join(self.tmp, "repo")], check=True)
        rc, out, err = aia("render", "--values", self.values, "--format", "md")
        self.assertEqual(rc, 0, err)
        self.assertIn("### Agreed plan `app-to-b` — ✅ passes check", out)
        self.assertIn("~~~~markdown", out)
        self.assertIn("| gateway[gw-1] | ai-plan |", out)
        self.assertIn("| values | `environments/app-to-b.env` |", out)  # as the merge request names it
        self.assertEqual(aia("new", "via-line", "--values", self.values)[0], 0)
        self.assertEqual(ps.source("via-line")["concept"], self.concept)

    def test_render_fails_with_the_check_problems(self):
        self.write(self.values, VALUES.replace("NEW=", "NEWW="))
        rc, out, err = aia("render", "--concept", self.concept, "--values", self.values, "--format", "md")
        self.assertEqual(rc, 1)
        self.assertIn("❌ does not pass check", out)
        self.assertIn("- value NEWW is not used by the concept", out)
        self.assertIn("unexpanded ${NEW}", err)

    def test_render_of_a_broken_concept_still_names_the_values_problems(self):
        self.write(self.concept, CONCEPT.replace("step report\n", "stepp report\n"))
        self.write(self.values, VALUES + "EXTRA=1\n")
        rc, out, _ = aia("render", "--concept", self.concept, "--values", self.values, "--format", "md")
        self.assertEqual(rc, 1)
        self.assertIn("not a statement", out)
        self.assertIn("- value EXTRA is not used by the concept", out)

    def test_a_missing_file(self):
        self.new()
        os.unlink(self.values)
        rc, _, err = aia("check", "app-to-b")
        self.assertEqual(rc, 1)
        self.assertIn("values %s is missing" % self.values, err)


if __name__ == "__main__":
    unittest.main()
