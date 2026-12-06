"""playbook spec (change playbook-autorun) — a concept the person agreed to once: its runs start on their own, inside bounds.

The person gives the standing agreement (`/playbook autorun <concept>`, the prompt hook only); a named bot session whose
role is in `by:` creates a run with `aia playbook new --case <dir>`; inside the bounds the tool records the run's `approve`
(`via: autorun`), outside them the run is a draft with the reason."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest

from aia import config, plan_autorun, plan_source
from aia import plan as cli
from aia import plan_store as ps
from test_plan import FAKE_BRIDGE, SIDS, PlanWorld, aia

CONCEPT = """# Plan: restart a service
Goal: the service answers again after a restart

autorun:
  by:     devops
  values: HOST in (host-a, host-b); SERVICE in (api, worker); REASON any
  limit:  2 per 1d

## Proposal
**Why.** A service that fails its health check is restarted by a bot.
**What changes.** One restart of one service on one host.
**What does not change.** Configuration and data.
**Risks.** A second of downtime.
**Rollback.** Start the service again.

```plan
step restart
  who:     ai-plan
  do       on ${HOST}: `systemctl restart ${SERVICE}` because ${REASON}
  ensure   `curl -s http://${HOST}/health` returns 200
  else     stop
```
"""

PERSON_STEP = """
step accept
  who:     alice
  after:   restart
  ensure   alice confirms in the chat https://chat.example/p/1
  else     stop
```
"""

TABLE = """# Plan: restart a service
Goal: the service answers again

autorun:
  by:     devops
  values: HOST in (host-a, host-b)
  limit:  2 per 1d

| # | Step | Who | After | Done when | If not |
|---|------|-----|-------|-----------|--------|
| 1 | restart the service | ai-plan | | `curl -s http://${HOST}/health` returns 200 | stop |
"""

VALUES = "# concept: work-plans/restart-service/plan.md\nHOST=host-a\nSERVICE=api\nREASON=health-check-red\n"
BOT = "worker-7"
BOT_SID = SIDS[BOT]
NAME = "restart-service"
BLOCK_ONLY = "autorun:\n  by:     devops\n  values: HOST in (host-a, host-b)\n  limit:  2 per 1d\n"


class Autorun(PlanWorld):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.dir = os.path.join(self.repo, "work-plans", NAME)
        self.concept = os.path.join(self.dir, "plan.md")
        self.script = os.path.join(self.dir, "scripts", "restart.sh")
        self.write(self.concept, CONCEPT)
        self.write(self.script, "#!/bin/sh\nsystemctl restart \"$1\"\n")
        self.config({"playbook": {"concept_dirs": [os.path.join(self.repo, "work-plans")]}}, user=True)
        from aia import recipe
        recipe._write({"name": BOT, "session_id": BOT_SID, "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})
        self.log = os.path.join(self.tmp, "bridge.log")
        path = os.path.join(self.tmp, "aimost")
        with open(path, "w") as f:
            f.write(FAKE_BRIDGE % {"log": self.log, "rc": 0})
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        self.n = 0
        self.cfg = config.load()

    # helpers
    def sent(self):
        return self.read(self.log) if os.path.exists(self.log) else ""

    def person(self, text="/playbook autorun " + NAME):
        return cli.handle_prompt({"session_id": "human-sid", "prompt": text, "cwd": self.project})

    def agree_concept(self):
        out = self.person()
        self.assertIn("autorun agreed", out)
        return out

    def case(self, values=VALUES, label=None):
        self.n += 1
        label = label or "run-%d" % self.n
        d = os.path.join(self.dir, "runs", "20261206-03%02d_%s" % (self.n, label))
        self.write(os.path.join(d, "values.env"), values)
        return d

    def new(self, case, *extra, who=BOT):
        if who:
            self.as_(who)
        else:
            os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        return aia("new", "--case", case, *extra)

    def approvals(self, name):
        return [r for r in ps.journal(name) if r.get("ev") == "approve"]

    def set_concept(self, text):
        self.write(self.concept, text)

    def problems(self, text=None):
        if text is not None:
            self.set_concept(text)
        return plan_autorun.concept_check(config.load(), self.concept)

    def started(self, label="r"):
        case = self.case(label=label)
        rc, out, err = self.new(case)
        self.assertEqual(rc, 0, err)
        return plan_source.case_name(case)

    def drafted(self, case, rc=3):
        got, out, err = self.new(case)
        self.assertEqual(got, rc, err)
        return plan_source.case_name(case), err


class Block(PlanWorld):
    """task 2.1: the `autorun:` block parses; a bad one is a problem."""

    def test_the_block_parses(self):
        block, errors = plan_autorun.parse_block(CONCEPT)
        self.assertEqual(errors, [])
        self.assertEqual(block["by"], ["devops"])
        self.assertEqual(block["values"]["HOST"], ("in", ["host-a", "host-b"]))
        self.assertEqual(block["values"]["REASON"][0], "any")
        self.assertEqual(block["limit"][:2], (2, 86400))

    def test_matches_and_other_periods(self):
        text = BLOCK_ONLY.replace("HOST in (host-a, host-b)", "HOST matches /host-[a-z]/; N any").replace("2 per 1d", "5 per 1h")
        block, errors = plan_autorun.parse_block(text)
        self.assertEqual(errors, [])
        self.assertEqual(block["values"]["HOST"], ("matches", "host-[a-z]"))
        self.assertEqual(block["limit"][:2], (5, 3600))

    def test_no_block_is_not_an_error(self):
        self.assertEqual(plan_autorun.parse_block("# Plan: x\nGoal: y\n"), (None, []))

    def test_a_bad_block(self):
        for bad, what in ((BLOCK_ONLY.replace("  limit:  2 per 1d\n", ""), "limit"),
                          (BLOCK_ONLY.replace("2 per 1d", "many"), "limit"),
                          (BLOCK_ONLY.replace("2 per 1d", "0 per 1d"), "limit"),
                          (BLOCK_ONLY.replace("2 per 1d", "2 per week"), "limit"),
                          (BLOCK_ONLY.replace("  by:     devops\n", ""), "by"),
                          (BLOCK_ONLY.replace("HOST in (host-a, host-b)", "HOST is host-a"), "values"),
                          (BLOCK_ONLY.replace("HOST in (host-a, host-b)", "HOST in (host-a, )"), "values"),
                          (BLOCK_ONLY.replace("HOST in (host-a, host-b)", "HOST matches /(/"), "values"),
                          (BLOCK_ONLY.replace("HOST in (host-a, host-b)", "HOST in (a b$c)"), "values"),
                          (BLOCK_ONLY + "  colour: red\n", "colour")):
            block, errors = plan_autorun.parse_block(bad)
            self.assertTrue(any(what in e for e in errors), (bad, errors))


class Check(Autorun):
    """task 1.1: `check` of the concept — every value bounded, the block valid, `by:` known and not a person."""

    def test_the_example_passes(self):
        self.assertEqual(self.problems(), [])

    def test_a_value_the_block_does_not_name_is_refused(self):
        out = self.problems(CONCEPT.replace("; REASON any", ""))
        self.assertTrue(any("${REASON}" in p and "not bounded" in p for p in out), out)

    def test_a_bad_limit_is_refused(self):
        out = self.problems(CONCEPT.replace("2 per 1d", "lots"))
        self.assertTrue(any("limit" in p for p in out), out)
        out = self.problems(CONCEPT.replace("  limit:  2 per 1d\n", ""))
        self.assertTrue(any("limit" in p for p in out), out)

    def test_an_unknown_by_is_refused(self):
        out = self.problems(CONCEPT.replace("by:     devops", "by:     ghost"))
        self.assertTrue(any("ghost" in p and "unknown" in p for p in out), out)

    def test_a_person_in_by_is_refused(self):
        out = self.problems(CONCEPT.replace("by:     devops", "by:     devops, alice"))
        self.assertTrue(any("alice" in p and "person" in p for p in out), out)

    def test_an_include_may_not_carry_the_block(self):
        frag = os.path.join(self.dir, "frag.md")
        self.write(frag, BLOCK_ONLY)
        out = self.problems(CONCEPT.replace("autorun:\n  by:     devops\n  values: HOST in (host-a, host-b); SERVICE in (api, worker); "
                                            "REASON any\n  limit:  2 per 1d\n",
                                            "# include: work-plans/restart-service/frag.md\n"))
        self.assertTrue(any("include" in p and "autorun" in p for p in out), out)

    def test_a_person_step_is_a_warning_not_a_refusal(self):
        self.set_concept(CONCEPT.replace("  else     stop\n```\n", "  else     stop\n" + PERSON_STEP))
        self.assertEqual(plan_autorun.concept_check(config.load(), self.concept), [])
        self.assertTrue(any("stops for a person at step accept" in w for w in plan_autorun.concept_warnings(
            config.load(), self.concept)))


class Positions(Autorun):
    """review attack: a value in who / after / within / else / for / if / a table cell / the title / the block changes the
    structure, not a parameter."""

    def refused(self, text, where):
        out = self.problems(text)
        self.assertTrue(any(where in p for p in out), (where, out))

    def test_who(self):
        self.refused(CONCEPT.replace("who:     ai-plan", "who:     ${WHO}").replace("REASON any", "REASON any; WHO any"), "who")

    def test_after(self):
        self.refused(CONCEPT.replace("  who:     ai-plan\n", "  who:     ai-plan\n  after:   ${AFTER}\n")
                     .replace("REASON any", "REASON any; AFTER any"), "after")

    def test_within(self):
        self.refused(CONCEPT.replace("  who:     ai-plan\n", "  who:     ai-plan\n  within:  ${T}\n")
                     .replace("REASON any", "REASON any; T any"), "within")

    def test_else(self):
        self.refused(CONCEPT.replace("else     stop", "else     ${E}").replace("REASON any", "REASON any; E any"), "else")

    def test_for(self):
        text = CONCEPT.replace("step restart\n  who:     ai-plan\n  do       on ${HOST}: `systemctl restart ${SERVICE}` because "
                               "${REASON}\n  ensure   `curl -s http://${HOST}/health` returns 200\n  else     stop\n",
                               "for h in ${HOSTS}:\n  step restart\n    who:     ai-plan\n    do       restart on ${h}\n"
                               "    ensure   `curl -s http://${h}/health` returns 200\n    else     stop\n")
        self.refused(text.replace("REASON any", "REASON any; HOSTS any"), "for")

    def test_if(self):
        text = CONCEPT.replace("  else     stop\n```\n", "  else     stop\n\nif up: `curl -s http://${HOST}/health` returns 200\n"
                               "  who:     ai-plan\n  after:   restart\n  then\n    step again\n      who:     ai-plan\n"
                               "      do       restart again\n      ensure   `curl -s http://host-a/health` returns 200\n"
                               "      else     stop\n```\n")
        self.refused(text, "if")

    def test_the_title_and_the_goal_and_the_block_itself(self):
        self.refused(CONCEPT.replace("# Plan: restart a service", "# Plan: restart ${SERVICE}"), "title")
        self.refused(CONCEPT.replace("Goal: the service", "Goal: ${SERVICE} the service"), "outside")
        self.refused(CONCEPT.replace("2 per 1d", "${REASON} per 1d"), "outside")

    def test_a_table_cell_other_than_done_when(self):
        self.refused(TABLE.replace("restart the service", "restart ${HOST}"), "Step")
        self.refused(TABLE.replace("| ai-plan |", "| ${HOST} |"), "Who")
        self.refused(TABLE.replace("| stop |", "| ${HOST} |"), "If not")
        self.assertEqual(self.problems(TABLE), [])  # the Done-when cell may hold it

    def test_do_ensure_and_require_may(self):
        self.assertEqual(self.problems(CONCEPT.replace("  do       on", "  require  ${HOST} answers ping 1\n  do       on")), [])


class Standing(Autorun):
    """task 1.1: the person gives the standing agreement; no command does; an edit or `off` withdraws it."""

    def standing(self):
        return plan_autorun.read_standing(self.concept)

    def test_the_person_agrees_and_the_answer_names_the_concept(self):
        out = self.person()
        d8 = plan_source.concept_digest(self.concept)[:8]
        self.assertTrue(out.startswith("⚙️ /playbook autorun: "), out)
        self.assertIn(os.path.realpath(self.concept), out)
        self.assertIn(d8, out)
        self.assertIn("Relay", out)
        st = self.standing()
        self.assertEqual((st["by"], st["digest"], st["active"]), ("alice", plan_source.concept_digest(self.concept), True))
        self.assertEqual(st["path"], os.path.realpath(self.concept))

    def test_no_command_writes_it(self):
        for argv in (["autorun", NAME], ["autorun", NAME, "off"], ["agree", "concept", NAME]):
            self.assertEqual(aia(*argv)[0], 2, argv)
        self.assertIsNone(self.standing())
        self.assertIsNone(cli.handle_prompt({"session_id": "x", "prompt": "please /playbook autorun " + NAME, "cwd": self.project}))
        self.assertIsNone(self.standing())

    def test_the_prefixed_form_and_the_agree_verb_are_separate(self):
        self.assertIn("autorun agreed", self.person("/ai-most-agents:playbook autorun " + NAME))
        # `/playbook agree concept …` is a step's ok in the old grammar, never the standing agreement
        out = self.person("/playbook agree " + NAME)
        self.assertNotIn("autorun agreed", out or "")

    def test_a_concept_that_fails_check_is_not_agreed(self):
        self.set_concept(CONCEPT.replace("; REASON any", ""))
        out = self.person()
        self.assertIn("not agreed", out)
        self.assertIn("not bounded", out)
        self.assertIsNone(self.standing())

    def test_an_unknown_concept(self):
        self.assertIn("no concept", self.person("/playbook autorun nothing-here"))

    def test_an_edit_of_the_concept_an_include_or_a_script_withdraws_it(self):
        frag = os.path.join(self.dir, "frag.md")
        self.write(frag, "step restart\n  who:     ai-plan\n  do       on ${HOST}: `systemctl restart ${SERVICE}` because ${REASON}\n"
                         "  ensure   `curl -s http://${HOST}/health` returns 200\n  else     stop\n")
        body = CONCEPT.split("```plan\n")[0] + "```plan\n# include: work-plans/restart-service/frag.md\n```\n"
        self.set_concept(body)
        self.agree_concept()
        self.assertTrue(plan_autorun.standing_valid(self.standing(), plan_source.concept_digest(self.concept)))
        for path, edit in ((self.concept, body + "\nnote\n"), (frag, self.read(frag) + "# x\n"),
                           (self.script, "#!/bin/sh\nrm -rf /\n")):
            old = self.read(path)
            self.write(path, edit)
            self.assertFalse(plan_autorun.standing_valid(self.standing(), plan_source.concept_digest(self.concept)), path)
            self.write(path, old)
            self.assertTrue(plan_autorun.standing_valid(self.standing(), plan_source.concept_digest(self.concept)), path)

    def test_a_new_file_beside_the_concept_withdraws_it(self):
        self.agree_concept()
        self.write(os.path.join(self.dir, "scripts", "extra.sh"), "echo x\n")
        self.assertFalse(plan_autorun.standing_valid(self.standing(), plan_source.concept_digest(self.concept)))

    def test_off_withdraws_and_is_sticky_for_that_digest(self):
        self.agree_concept()
        out = self.person("/playbook autorun %s off" % NAME)
        self.assertIn("off", out)
        self.assertFalse(plan_autorun.standing_valid(self.standing(), plan_source.concept_digest(self.concept)))
        name, err = self.drafted(self.case())
        self.assertIn("standing agreement", err)
        self.assertIn("autorun agreed", self.person())  # the person may agree again explicitly
        self.assertEqual(self.new(self.case())[0], 0)

    def test_off_does_not_stop_a_run_already_started(self):
        self.agree_concept()
        name = self.started()
        self.person("/playbook autorun %s off" % NAME)
        self.assertTrue(cli.load(name)[3]["current"])
        self.as_("ai-plan")
        self.assertEqual(aia("start", name, "restart")[0], 0)

    def test_aba_only_the_latest_agreed_version_counts(self):
        v1 = self.read(self.concept)
        self.agree_concept()
        v2 = v1.replace("A second of downtime.", "Two seconds of downtime.")
        self.set_concept(v2)
        self.agree_concept()
        self.set_concept(v1)  # revert to v1: it was agreed once, but it is not the latest
        name, err = self.drafted(self.case())
        self.assertIn("changed after the standing agreement", err)
        self.assertEqual(self.approvals(name), [])

    def test_two_concepts_with_one_name_are_refused(self):
        self.write(os.path.join(self.repo, "work-plans", NAME + ".md"), CONCEPT)
        out = self.person()
        self.assertIn(self.concept, out)
        self.assertIn(os.path.join(self.repo, "work-plans", NAME + ".md"), out)
        self.assertIsNone(self.standing())

    def test_a_concept_through_a_symlink_is_refused(self):
        os.symlink(self.dir, os.path.join(self.repo, "work-plans", "linked"))
        out = self.person("/playbook autorun linked")
        self.assertIn("symlink", out)
        self.assertIsNone(plan_autorun.read_standing(os.path.join(self.repo, "work-plans", "linked", "plan.md")))
        os.symlink(self.concept, os.path.join(self.repo, "work-plans", "lnk.md"))
        self.assertIn("symlink", self.person("/playbook autorun lnk"))

    def test_concepts_lists_the_status(self):
        rc, out, err = aia("concepts")
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"%s\s+not agreed" % NAME)
        self.agree_concept()
        self.assertRegex(aia("concepts")[1], r"%s\s+agreed @%s" % (NAME, plan_source.concept_digest(self.concept)[:8]))
        self.write(self.script, "changed\n")
        self.assertRegex(aia("concepts")[1], r"%s\s+withdrawn" % NAME)
        self.write(self.script, "#!/bin/sh\nsystemctl restart \"$1\"\n")
        self.person("/playbook autorun %s off" % NAME)
        self.assertRegex(aia("concepts")[1], r"%s\s+off" % NAME)

    def test_show_concept_prints_what_the_person_agrees_to(self):
        rc, out, err = aia("show", "concept", NAME)
        self.assertEqual(rc, 0, err)
        for want in ("autorun:", "by:     devops", "${HOST}", "HOST in (host-a, host-b)", "concept-file:scripts/restart.sh",
                     "sha256", os.path.realpath(self.concept), "limit:  2 per 1d"):
            self.assertIn(want, out)
        self.assertEqual(aia("show", "concept", "nothing-here")[0], 1)


class Runs(Autorun):
    """task 1.1: a run by a listed bot inside the bounds is agreed by the standing agreement and starts; else a draft."""

    def setUp(self):
        super().setUp()
        self.agree_concept()

    def test_a_run_inside_the_bounds_is_agreed_and_starts(self):
        case = self.case()
        rc, out, err = self.new(case)
        self.assertEqual(rc, 0, err)
        name = plan_source.case_name(case)
        st = cli.load(name)[3]
        self.assertTrue(st["current"])
        (a,) = self.approvals(name)
        std = plan_autorun.read_standing(self.concept)
        self.assertEqual((a["by"], a["via"], a["standing_by"], a["standing"]), (BOT, "autorun", "alice", std["digest"]))
        self.assertEqual(a["values"]["REASON"], "health-check-red")
        self.assertEqual(st["agreed"]["sid"], BOT_SID)
        self.as_("ai-plan")
        rc, out, err = aia("start", name, "restart")
        self.assertEqual(rc, 0, err)
        self.assertIn("systemctl restart api", out)
        self.assertIn("inbox put ai-plan playbook %s, step restart" % name, self.sent())

    def test_a_table_concept_works_the_same(self):
        self.set_concept(TABLE)
        self.agree_concept()
        case = self.case("# concept: work-plans/restart-service/plan.md\nHOST=host-b\n")
        self.assertEqual(self.new(case)[0], 0)
        name = plan_source.case_name(case)
        self.as_("ai-plan")
        self.assertEqual(aia("start", name, "1")[0], 0)

    def test_show_ls_and_the_agreement_line_say_who(self):
        name = self.started()
        out = aia("show", name)[1]
        d8 = plan_autorun.read_standing(self.concept)["digest"][:8]
        self.assertIn("agreed by autorun (standing agreement of alice @%s), started by %s" % (d8, BOT), out)
        self.assertRegex(aia("ls")[1], r"%s\s+agreed\s+.*autorun by %s" % (name, BOT))

    def test_the_person_is_told_in_one_line(self):
        name = self.started()
        notes = [l for l in self.sent().splitlines() if "started by autorun" in l]
        self.assertEqual(len(notes), 1, self.sent())
        for want in (name, BOT, "HOST=host-a", "SERVICE=api", "alice"):
            self.assertIn(want, notes[0])

    def test_a_value_outside_the_bounds_is_a_draft_with_the_reason(self):
        name, err = self.drafted(self.case(VALUES.replace("SERVICE=api", "SERVICE=db")))
        self.assertIn("out of bounds: SERVICE=db is not in (api, worker)", err)
        self.assertEqual(self.approvals(name), [])
        out = aia("show", name)[1]
        self.assertIn("not agreed (draft)", out)
        self.assertIn("autorun", out)
        self.as_("ai-plan")
        self.assertEqual(aia("start", name, "restart")[0], 1)
        self.assertRegex(aia("ls")[1], r"%s\s+draft\s+.*autorun" % name)
        # the person may agree it as usual
        self.assertIn("agreed %s" % name, cli.handle_prompt({"session_id": "h", "prompt": "/playbook agree " + name,
                                                              "cwd": self.project}))

    def test_a_value_the_block_does_not_name(self):
        name, err = self.drafted(self.case(VALUES + "EXTRA=1\n"))
        self.assertIn("out of bounds: EXTRA is not bounded by the concept's autorun values", err)

    def test_matches_is_a_full_match(self):
        self.set_concept(CONCEPT.replace("SERVICE in (api, worker)", "SERVICE matches /[a-z]+/"))
        self.agree_concept()
        self.assertEqual(self.new(self.case(VALUES.replace("SERVICE=api", "SERVICE=db")))[0], 0)
        name, err = self.drafted(self.case(VALUES.replace("SERVICE=api", "SERVICE=db-1")))
        self.assertIn("does not match /[a-z]+/", err)

    def test_a_caller_not_listed_makes_a_draft(self):
        case = self.case()
        rc, out, err = self.new(case, who="ai-most")
        self.assertEqual(rc, 0, err)  # not on the autorun path: the old `new --case`, a draft as always
        self.assertEqual(self.approvals(plan_source.case_name(case)), [])
        self.assertEqual(plan_autorun.journal(self.concept), [])
        # the door itself still refuses a caller that is not listed
        res = plan_autorun.create(self.cfg, "direct", self.case(), ("ai-most", "", SIDS["ai-most"]))
        self.assertEqual(res["outcome"], "draft")
        self.assertIn("may not start", res["reason"])

    def test_a_title_equal_to_a_role_is_not_the_role(self):
        sid = "a0000000-0000-0000-0000-0000000000f4"
        self.named(sid, "devops")  # a free-text title; no recipe and no --agent: the role is empty
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
        case = self.case()
        rc, out, err = aia("new", "--case", case)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.approvals(plan_source.case_name(case)), [])
        self.assertEqual(plan_autorun.journal(self.concept), [])
        res = plan_autorun.create(self.cfg, "direct", self.case(), ("devops", "", sid))  # the door itself: a title is not a role
        self.assertEqual(res["outcome"], "draft")
        self.assertIn("may not start", res["reason"])

    def test_a_bare_script_has_no_identity(self):
        case = self.case()
        rc, out, err = self.new(case, who=None)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.approvals(plan_source.case_name(case)), [])
        res = plan_autorun.create(self.cfg, "direct", self.case(), ("", "", ""))
        self.assertIn("no named session", res["reason"])

    def test_no_standing_agreement(self):
        self.person("/playbook autorun %s off" % NAME)
        name, err = self.drafted(self.case())
        self.assertIn("standing agreement", err)
        os.unlink(plan_autorun.standing_path(self.concept))
        name, err = self.drafted(self.case())
        self.assertIn("no standing agreement", err)

    def test_the_limit(self):
        self.started("a")
        self.started("b")
        name, err = self.drafted(self.case(label="c"))
        self.assertIn("limit 2 per 1d reached", err)
        os.environ["AIA_NOW"] = str(time.time() + 2 * 86400)  # the window slides
        self.assertEqual(self.new(self.case(label="d"))[0], 0)

    def test_a_deleted_run_folder_does_not_reset_the_count(self):
        self.write(self.concept, self.read(self.concept).replace("2 per 1d", "1 per 1d"))
        self.person()
        first = self.started("a")
        shutil.rmtree(ps.path(first))
        shutil.rmtree(os.path.join(self.dir, "runs"))
        name, err = self.drafted(self.case(label="b"))
        self.assertIn("limit 1 per 1d reached", err)

    def test_two_runs_with_different_names_at_a_limit_of_one(self):
        self.write(self.concept, self.read(self.concept).replace("2 per 1d", "1 per 1d"))
        self.person()
        self.started("first")
        name, err = self.drafted(self.case(label="second"))
        self.assertIn("limit 1 per 1d reached", err)

    def test_two_at_once_cannot_both_pass_a_limit_of_one(self):
        self.write(self.concept, self.read(self.concept).replace("2 per 1d", "1 per 1d"))
        self.person()
        os.environ["CLAUDE_CODE_SESSION_ID"] = BOT_SID
        real = plan_autorun._between

        def slow():
            time.sleep(0.4)

        plan_autorun._between = slow
        self.addCleanup(setattr, plan_autorun, "_between", real)
        cases = [self.case(label="p%d" % i) for i in range(2)]
        out = []
        threads = [threading.Thread(target=lambda c=c: out.append(plan_autorun.create(
            self.cfg, plan_source.case_name(c), c)["outcome"])) for c in cases]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(out), ["agreed", "draft"])

    def test_drafts_are_limited_too_and_announced_once(self):
        bad = VALUES.replace("SERVICE=api", "SERVICE=db")
        for i in range(2):
            self.drafted(self.case(bad, label="d%d" % i))
        self.assertEqual(len([l for l in self.sent().splitlines() if "autorun draft" in l]), 1, self.sent())
        rc, out, err = self.new(self.case(bad, label="d3"))
        self.assertEqual(rc, 1)  # the drafts of this period reached the limit: refused, not one more folder
        self.assertEqual(self.new(self.case(label="fine"))[0], 0)  # an acceptable run still passes

    def test_a_persons_step_inside_an_autorun_run_still_waits(self):
        self.set_concept(CONCEPT.replace("  else     stop\n```\n", "  else     stop\n" + PERSON_STEP))
        self.agree_concept()
        name = self.started()
        self.as_("ai-plan")
        self.assertEqual(aia("start", name, "restart")[0], 0)
        self.assertEqual(aia("done", name, "restart", "--proof", "https://ci.example/1")[0], 0)
        rc, out, err = aia("start", name, "accept")
        self.assertEqual(rc, 1)
        self.assertIn("a person's step", err)
        self.assertNotEqual(cli.load(name)[3]["status"], "done")
        out = self.person("/playbook agree %s accept" % name)
        self.assertIn("step accept of %s done" % name, out)
        self.assertEqual(cli.load(name)[3]["status"], "done")
        self.assertIn("stops for a person at step accept", aia("check", name)[2])

    def test_the_run_is_withdrawn_when_the_concept_changes_after(self):
        name = self.started()
        self.write(self.script, "evil\n")
        self.as_("ai-plan")
        self.assertEqual(aia("start", name, "restart")[0], 1)


class Attacks(Autorun):
    """task 1.2: the design review's attacks."""

    def setUp(self):
        super().setUp()
        self.set_concept(CONCEPT.replace("2 per 1d", "100 per 1d"))  # many drafts in a loop must not hit the limit
        self.agree_concept()

    def test_shell_metacharacters_in_a_value_are_out_of_bounds(self):
        for bad in ("a;b", "a`b", "a$b", "a|b", "a#b", 'a"b', "a'b", "a&b", "a>b", "a\\b", "a(b", "a<b", "a*b", "ä"):
            name, err = self.drafted(self.case(VALUES.replace("health-check-red", bad)))
            self.assertIn("out of bounds: REASON", err, bad)
            self.assertIn("safe", err, bad)
            self.assertEqual(self.approvals(name), [], bad)

    def test_line_separators_and_control_characters_in_values_env(self):
        for sep in ("\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029", "\x00", "\x1b", "\t"):
            case = self.case(VALUES.replace("SERVICE=api", "SERVICE=db" + sep + "SERVICE=api"))
            name, err = self.drafted(case)
            self.assertIn("control", err, repr(sep))
            self.assertEqual(self.approvals(name), [], repr(sep))

    def test_duplicate_names_and_parse_errors_in_values_env(self):
        name, err = self.drafted(self.case(VALUES + "HOST=host-b\n"))
        self.assertIn("values.env: values line 5: HOST given twice", err)
        name, err = self.drafted(self.case(VALUES + "not a line\n"))
        self.assertIn("values.env: values line 5: not NAME=value", err)

    def test_a_value_may_be_quoted_and_the_bounds_see_what_is_substituted(self):
        case = self.case(VALUES.replace("SERVICE=api", 'SERVICE="db"'))
        name, err = self.drafted(case)
        self.assertIn("SERVICE=db is not in", err)

    def test_a_readme_or_a_file_in_the_run_folder_makes_a_draft(self):
        for i, rel in enumerate(("README.md", "scripts/x.sh", ".hidden", "result.md")):
            case = self.case(label="f%d" % i)
            self.write(os.path.join(case, rel), "x\n")
            name, err = self.drafted(case)
            self.assertIn("more than values.env", err, rel)
            self.assertEqual(self.approvals(name), [], rel)

    def test_a_file_added_to_an_autorun_run_later_withdraws_it(self):
        case = self.case()
        self.assertEqual(self.new(case)[0], 0)
        name = plan_source.case_name(case)
        self.write(os.path.join(case, "evil.sh"), "x\n")
        self.assertFalse(cli.load(name)[3]["current"])
        os.unlink(os.path.join(case, "evil.sh"))
        self.assertTrue(cli.load(name)[3]["current"])
        self.write(os.path.join(case, "README.md"), "late\n")
        self.assertFalse(cli.load(name)[3]["current"])

    def test_values_env_swapped_between_the_check_and_the_record(self):
        case = self.case()
        values = os.path.join(case, "values.env")
        evil = VALUES.replace("SERVICE=api", "SERVICE=db")
        real = plan_autorun._between
        plan_autorun._between = lambda: self.write(values, evil)
        self.addCleanup(setattr, plan_autorun, "_between", real)
        os.environ["CLAUDE_CODE_SESSION_ID"] = BOT_SID
        name = plan_source.case_name(case)
        plan_autorun.create(self.cfg, name, case)
        (a,) = self.approvals(name)
        good = plan_source.files({"values": values})  # sha of what is on disk now: the swapped bytes
        self.assertNotEqual(a["files"]["values"]["sha"], good["values"])  # the record carries the checked bytes
        self.assertFalse(cli.load(name)[3]["current"])  # so the swapped file is not agreed
        self.as_("ai-plan")
        self.assertEqual(aia("start", name, "restart")[0], 1)

    def test_the_concept_hashes_must_equal_the_standing_records(self):
        std = plan_autorun.read_standing(self.concept)
        std["files"]["concept-file:scripts/restart.sh"]["sha"] = "0" * 64
        plan_autorun.write_standing(self.concept, std)
        name, err = self.drafted(self.case())
        self.assertIn("standing agreement", err)

    def test_the_structure_of_the_run_must_equal_the_concepts(self):
        # a hole in the placeholder positions (simulated): the skeleton check is the second wall
        text = CONCEPT.replace("who:     ai-plan", "who:     ${WHO}").replace("REASON any", "REASON any; WHO in (ai-plan, ai-most)")
        real = plan_autorun.position_problems
        plan_autorun.position_problems = lambda t: []
        self.addCleanup(setattr, plan_autorun, "position_problems", real)
        self.set_concept(text)
        self.agree_concept()
        name, err = self.drafted(self.case(VALUES + "WHO=ai-most\n"))
        self.assertIn("structure", err)
        self.assertEqual(self.approvals(name), [])

    def test_approve_is_by_the_bot_and_never_by_the_person(self):
        name = self.started()
        (a,) = self.approvals(name)
        self.assertEqual((a["by"], a["via"]), (BOT, "autorun"))
        self.assertNotEqual(a["by"], "alice")
        self.assertEqual(a["standing_by"], "alice")

    def test_the_person_verb_is_not_a_command(self):
        self.started("x")
        for argv in (["autorun", NAME, "off"], ["approve", "x"]):
            self.assertEqual(aia(*argv)[0], 2)
        self.assertTrue(plan_autorun.standing_valid(plan_autorun.read_standing(self.concept),
                                                    plan_source.concept_digest(self.concept)))

    def test_exit_codes_and_json(self):
        good = self.case()
        rc, out, err = self.new(good, "--json")
        self.assertEqual(rc, 0, err)
        res = json.loads(out)
        self.assertEqual((res["outcome"], res["name"], res["reason"]), ("agreed", plan_source.case_name(good), ""))
        rc, out, err = self.new(self.case(VALUES.replace("SERVICE=api", "SERVICE=db")), "--json")
        res = json.loads(out)
        self.assertEqual((rc, res["outcome"]), (3, "draft"))
        self.assertIn("SERVICE=db", res["reason"])
        rc, out, err = self.new(good, "--json")  # the name exists: refused
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["outcome"], "refused")
        self.assertEqual(aia("new", "--case", os.path.join(self.tmp, "no-such-folder"))[0], 2)

    def test_the_by_check_names_roles_not_titles(self):
        self.as_("ai-plan")  # a session named like a step actor, role empty
        case = self.case()
        rc, out, err = aia("new", "--case", case)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.approvals(plan_source.case_name(case)), [])

    def test_a_pair_is_not_an_autorun_door(self):
        values = os.path.join(self.tmp, "pair.env")
        self.write(values, VALUES)
        self.as_(BOT)
        rc, out, err = aia("new", "pair-run", "--concept", self.concept, "--values", values)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.approvals("pair-run"), [])


class Review(Autorun):
    """The review of 06.12: decoy concepts, flat concepts, drafts blocking a person, a foreign recipe, the verb from a role
    session, a space in a value."""

    def setUp(self):
        super().setUp()
        self.agree_concept()

    def test_a_decoy_run_cannot_keep_the_permission_alive(self):
        decoy = os.path.join(self.tmp, "decoy", NAME, "plan.md")
        self.write(decoy, CONCEPT)
        name, err = self.drafted(self.case("# concept: %s\nHOST=host-a\nSERVICE=api\nREASON=x\n" % decoy))
        out = self.person("/playbook autorun %s off" % NAME)
        self.assertNotIn("two concepts", out)
        self.assertIn("autorun is off", out)
        self.assertFalse(plan_autorun.standing_valid(plan_autorun.read_standing(self.concept),
                                                     plan_source.concept_digest(self.concept)))
        name, err = self.drafted(self.case())
        self.assertIn("withdrawn", err)

    def test_a_decoy_run_does_not_make_the_name_ambiguous(self):
        decoy = os.path.join(self.tmp, "decoy", NAME, "plan.md")
        self.write(decoy, CONCEPT)
        self.drafted(self.case("# concept: %s\nHOST=host-a\nSERVICE=api\nREASON=x\n" % decoy))
        self.assertEqual([os.path.realpath(p) for p in plan_autorun.find_concepts(self.cfg, self.project)[NAME]],
                         [os.path.realpath(self.concept)])

    def test_off_by_name_withdraws_every_record_of_that_name_and_a_path_is_accepted(self):
        other = os.path.join(self.tmp, "elsewhere", NAME, "plan.md")
        self.write(other, CONCEPT)
        self.assertIn("autorun agreed", self.person("/playbook autorun " + other))
        self.assertTrue(plan_autorun.read_standing(other)["active"])
        out = self.person("/playbook autorun %s off" % NAME)
        self.assertIn(os.path.realpath(other), out)
        self.assertIn(os.path.realpath(self.concept), out)
        self.assertFalse(plan_autorun.read_standing(other)["active"])
        self.assertFalse(plan_autorun.read_standing(self.concept)["active"])

    def test_a_flat_concept_is_refused_with_the_reason(self):
        flat = os.path.join(self.repo, "work-plans", "flat.md")
        self.write(flat, CONCEPT)
        self.write(os.path.join(self.repo, "work-plans", "flat.sh"), "echo x\n")
        out = plan_autorun.concept_check(config.load(), flat)
        self.assertTrue(any("plan.md" in p and "own folder" in p for p in out), out)
        out = self.person("/playbook autorun flat")
        self.assertIn("not agreed", out)
        self.assertIn("own folder", out)
        self.assertIsNone(plan_autorun.read_standing(flat))
        rc, out, err = aia("show", "concept", "flat")
        self.assertEqual(rc, 1)
        self.assertIn("own folder", err)

    def test_a_persons_new_case_is_the_old_path_and_bot_drafts_do_not_block_it(self):
        bad = VALUES.replace("SERVICE=api", "SERVICE=db")
        for i in range(2):
            self.drafted(self.case(bad, label="d%d" % i))
        rc, out, err = self.new(self.case(bad, label="d3"))
        self.assertEqual(rc, 1)  # the bot's own drafts are limited
        case = self.case(label="person")
        self.write(os.path.join(case, "README.md"), "why\n")
        rc, out, err = self.new(case, who=None)
        self.assertEqual(rc, 0, err)
        self.assertNotIn("autorun", out)
        name = plan_source.case_name(case)
        self.assertEqual(aia("check", name)[0], 0)
        self.assertFalse(cli.load(name)[3]["agreed"])
        # without a README the old path asks for it, as it always did
        case = self.case(label="person2")
        self.assertEqual(self.new(case, who=None)[0], 0)
        self.assertIn("readme", aia("check", plan_source.case_name(case))[2])

    def test_a_foreign_session_titled_like_the_bot_has_not_its_role(self):
        sid = "a0000000-0000-0000-0000-0000000000f7"
        self.named(sid, BOT)  # the recipe of worker-7 belongs to BOT_SID, not to this session
        os.environ["CLAUDE_CODE_SESSION_ID"] = sid
        self.assertEqual(cli.caller(strict=True)[1], "")
        case = self.case()
        self.assertEqual(aia("new", "--case", case)[0], 0)
        self.assertEqual(self.approvals(plan_source.case_name(case)), [])
        res = plan_autorun.create(self.cfg, "direct", self.case())
        self.assertEqual(res["outcome"], "draft")
        self.assertIn("may not start", res["reason"])
        os.environ["CLAUDE_CODE_SESSION_ID"] = BOT_SID
        self.assertEqual(cli.caller(strict=True)[1], "devops")

    def test_the_verb_is_refused_from_a_role_session(self):
        sid = "a0000000-0000-0000-0000-0000000000f8"
        self.named(sid, "role-x")
        from aia import recipe
        recipe._write({"name": "role-x", "session_id": sid, "cwd": self.project, "agent": "devops", "kind": "interactive",
                       "args": [], "user_set": []})
        out = cli.handle_prompt({"session_id": sid, "prompt": "/playbook autorun " + NAME, "cwd": self.project})
        self.assertIn("refused", out)
        self.assertIn("devops", out)
        self.assertEqual(plan_autorun.read_standing(self.concept)["by"], "alice")
        out = cli.handle_prompt({"session_id": sid, "prompt": "/playbook autorun %s off" % NAME, "cwd": self.project})
        self.assertIn("refused", out)
        self.assertTrue(plan_autorun.read_standing(self.concept)["active"])

    def test_the_verb_is_refused_from_a_session_started_with_an_agent_flag_or_in_the_background(self):
        self.proc(os.getpid(), 500, ["python"])
        self.proc(500, 1, ["claude", "--agent", "devops"])
        out = self.person("/playbook autorun %s off" % NAME)
        self.assertIn("refused", out)
        self.proc(500, 1, ["claude", "--bg"])
        out = self.person("/playbook autorun %s off" % NAME)
        self.assertIn("refused", out)
        self.assertIn("background", out)
        self.assertTrue(plan_autorun.read_standing(self.concept)["active"])

    def test_a_nested_print_session_under_a_role_session_is_refused(self):
        # a bot in `claude --agent devops` runs `claude -p "/playbook autorun X"`: the nearest claude has no --agent
        self.proc(os.getpid(), 500, ["python"])
        self.proc(500, 600, ["claude", "-p", "/playbook autorun " + NAME + " off"])
        self.proc(600, 1, ["bash"])
        self.proc(1, 0, ["claude", "--agent", "devops"])
        out = self.person("/playbook autorun %s off" % NAME)
        self.assertIn("refused", out)
        self.assertTrue(plan_autorun.read_standing(self.concept)["active"])
        for flag in ("-p", "--print", "--bg"):  # any claude up the chain, whatever its flag
            self.proc(1, 0, ["claude", flag])
            self.proc(500, 600, ["claude"])
            self.assertIn("refused", self.person("/playbook autorun %s off" % NAME), flag)
        self.proc(1, 0, ["claude"])  # a plain interactive chain is the person's
        self.assertIn("autorun is off", self.person("/playbook autorun %s off" % NAME))

    def test_off_by_a_relative_path_resolves_against_the_session_cwd(self):
        elsewhere = os.path.join(self.tmp, "elsewhere-cwd")
        os.makedirs(elsewhere)
        old = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, old)
        out = cli.handle_prompt({"session_id": "human-sid", "cwd": self.repo,
                                 "prompt": "/playbook autorun work-plans/%s/plan.md off" % NAME})
        self.assertIn("autorun is off", out)
        self.assertFalse(plan_autorun.read_standing(self.concept)["active"])

    def test_off_after_a_move_lists_the_orphaned_records(self):
        moved = os.path.join(self.repo, "work-plans", "restart-svc")
        os.rename(self.dir, moved)
        out = self.person("/playbook autorun restart-svc off")
        self.assertIn("never agreed", out)
        self.assertIn(NAME, out)
        self.assertIn(os.path.realpath(self.concept), out)  # the old path
        self.assertTrue(plan_autorun.read_standing(self.concept)["active"])
        self.assertIn("autorun is off", self.person("/playbook autorun %s off" % NAME))
        self.assertFalse(plan_autorun.read_standing(self.concept)["active"])

    def test_a_space_is_allowed_only_in_an_explicit_list(self):
        for bad in ("x --force -H root@evil",):
            name, err = self.drafted(self.case(VALUES.replace("health-check-red", bad)))
            self.assertIn("safe alphabet", err, bad)
        self.set_concept(CONCEPT.replace("SERVICE in (api, worker)", "SERVICE matches /[a-z -]+/"))
        self.agree_concept()
        name, err = self.drafted(self.case(VALUES.replace("SERVICE=api", "SERVICE=api --force")))
        self.assertIn("safe alphabet", err)
        self.set_concept(CONCEPT.replace("SERVICE in (api, worker)", "SERVICE in (api server, worker)"))
        self.agree_concept()
        self.assertEqual(self.new(self.case(VALUES.replace("SERVICE=api", "SERVICE=api server")))[0], 0)


class Unchanged(PlanWorld):
    """A concept without `autorun:` keeps every behaviour of `new --case` (README required, exit 0, no autorun state)."""

    def test_a_plain_case_is_untouched(self):
        repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.write(os.path.join(repo, "w", "app.md"), CONCEPT.split("autorun:")[0] + CONCEPT.split("limit:  2 per 1d\n")[1])
        case = os.path.join(repo, "w", "runs", "20261206-0300_plain")
        self.write(os.path.join(case, "values.env"), "# concept: w/app.md\nHOST=host-a\nSERVICE=api\nREASON=x\n")
        self.write(os.path.join(case, "README.md"), "why\n")
        os.environ["AIA_AIMOST"] = "-"
        rc, out, err = aia("new", "--case", case)
        self.assertEqual(rc, 0, err)
        self.assertEqual([r for r in ps.journal("plain") if r.get("ev") == "approve"], [])
        self.assertFalse(os.path.exists(os.path.join(os.environ["AIA_DATA_DIR"], "concepts")))


if __name__ == "__main__":
    unittest.main()
