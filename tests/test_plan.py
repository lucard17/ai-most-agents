"""plan spec — agreed plans: format and check (task 1), store (task 2), CLI (task 3), the person's commands (task 4)."""

import hashlib
import unittest

from helpers import Isolated  # noqa: F401  (later tasks)

import os

import io
from contextlib import redirect_stderr, redirect_stdout

from aia import plan as cli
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

    def test_optional_columns_and_header(self):
        head = "# Plan: t\nGoal: g\nCurator: %s\nActors: %s\n\n| # | Step | Who | After | Done when | If not | %s |\n|---|---|---|---|---|---|---|\n"
        bad = problems(head % ("devops", "devops=loud", "Within") + "| 1 | x | devops | | CI green | stop | soon |\n")
        self.assertTrue(any("Within 'soon'" in p for p in bad), bad)
        self.assertTrue(any("devops=loud" in p for p in bad), bad)
        bad = problems(head % ("ghost", "devops=chat", "Confirm") + "| 1 | x | devops | | CI green | stop | maybe |\n")
        self.assertTrue(any("Confirm 'maybe'" in p for p in bad), bad)
        self.assertTrue(any("unknown curator 'ghost'" in p for p in bad), bad)
        bad = problems(head % ("devops", "stranger=chat", "Within") + "| 1 | x | devops | | CI green | stop | 2h |\n")
        self.assertTrue(any("stranger is neither" in p for p in bad), bad)
        self.assertTrue(problems(head % ("devops", "devops=chat", "Colour") + "| 1 | x | devops | | CI green | stop | red |\n"))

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


def aia(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


SIDS = {"ai-plan": "a0000000-0000-0000-0000-000000000001", "ai-most": "a0000000-0000-0000-0000-000000000002",
        "worker-7": "a0000000-0000-0000-0000-000000000003"}


class PlanWorld(Isolated):
    def setUp(self):
        super().setUp()
        self.config({"playbook": {"people": ["alice"], "actors": ["ai-plan", "ai-most", "devops"]}}, user=True)
        for name, sid in SIDS.items():
            self.named(sid, name)
        ps.write("delivery", EXAMPLE)

    def as_(self, name):
        os.environ["CLAUDE_CODE_SESSION_ID"] = SIDS[name]

    def agree(self):
        text = ps.read("delivery")[0]
        ps.append("delivery", {"ev": "approve", "by": "alice", "via": "terminal", "sha": pf.sha(text)})

    def marks(self):
        _, _, _, st = cli.load("delivery")
        return st["marks"]


class Cli(PlanWorld):
    def test_new_and_check(self):
        rc, _, _ = aia("new", "fresh")
        self.assertEqual(rc, 0)
        self.assertEqual(aia("new", "fresh")[0], 1)
        rc, _, err = aia("check", "fresh")
        self.assertEqual(rc, 1)
        self.assertIn("unknown actor", err)
        rc, out, _ = aia("check", "delivery")
        self.assertEqual(rc, 0)
        self.assertIn("/playbook agree delivery", out)
        self.assertEqual(aia("new", "../evil")[0], 2)

    def test_start_refused_until_agreed(self):
        self.as_("ai-plan")
        rc, _, err = aia("start", "delivery", "1")
        self.assertEqual(rc, 1)
        self.assertIn("not agreed (draft)", err)

    def test_edit_after_agreement_withdraws_it(self):
        self.agree()
        ps.write("delivery", EXAMPLE.replace("fix 2 |", "fix 9 |", 1))
        self.as_("ai-plan")
        rc, _, err = aia("start", "delivery", "1")
        self.assertEqual(rc, 1)
        self.assertIn("changed after the agreement", err)

    def test_only_the_actor(self):
        self.agree()
        self.as_("ai-most")
        rc, _, err = aia("start", "delivery", "1")
        self.assertEqual(rc, 1)
        self.assertIn("step 1 is ai-plan's", err)

    def test_role_counts_as_the_actor(self):
        self.agree()
        from aia import recipe
        recipe._write({"name": "worker-7", "session_id": SIDS["worker-7"], "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})
        self.as_("ai-plan"); aia("start", "delivery", "1"); aia("done", "delivery", "1", "--proof", "ci/1")
        self.as_("ai-most"); aia("start", "delivery", "2"); aia("done", "delivery", "2", "--proof", "ci/2")
        self.as_("worker-7")
        rc, out, err = aia("start", "delivery", "3")
        self.assertEqual(rc, 0, err)
        self.assertIn("without asking", out)

    def test_predecessors_first(self):
        self.agree()
        from aia import recipe
        recipe._write({"name": "worker-7", "session_id": SIDS["worker-7"], "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})
        self.as_("ai-plan"); aia("start", "delivery", "1"); aia("done", "delivery", "1", "--proof", "ci/1")
        self.as_("worker-7")
        rc, _, err = aia("start", "delivery", "3")
        self.assertEqual(rc, 1)
        self.assertIn("waits for step 2", err)

    def test_done_needs_proof_and_a_running_step(self):
        self.agree()
        self.as_("ai-plan")
        self.assertEqual(aia("done", "delivery", "1", "--proof", "x")[0], 1)  # not started
        aia("start", "delivery", "1")
        self.assertEqual(aia("done", "delivery", "1")[0], 2)
        self.assertEqual(aia("done", "delivery", "1", "--proof", "  ")[0], 2)
        self.assertEqual(aia("done", "delivery", "1", "--proof", "https://ci/1")[0], 0)
        self.assertEqual(self.marks()[1], "done")
        self.assertEqual(aia("start", "delivery", "1")[0], 1)  # done is done

    def test_fail_with_fix_rounds(self):
        self.agree()
        self.as_("ai-plan")
        for _ in range(2):
            aia("start", "delivery", "1")
            rc, out, _ = aia("fail", "delivery", "1", "--why", "red")
            self.assertIn("fix it and start it again", out)
        aia("start", "delivery", "1")
        rc, out, _ = aia("fail", "delivery", "1", "--why", "red")
        self.assertIn("stopped", out)
        self.assertEqual(self.marks()[1], "stop")
        self.assertEqual(aia("fail", "delivery", "1")[0], 2)

    def test_rollback_needs_confirmation(self):
        self.agree()
        from aia import recipe
        recipe._write({"name": "worker-7", "session_id": SIDS["worker-7"], "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})
        for who, n in (("ai-plan", "1"), ("ai-most", "2")):
            self.as_(who); aia("start", "delivery", n); aia("done", "delivery", n, "--proof", "ok")
        self.as_("worker-7")
        aia("start", "delivery", "3")
        rc, out, _ = aia("fail", "delivery", "3", "--why", "500 on healthz")
        self.assertIn("roll it back now", out)
        self.assertEqual(self.marks()[3], "rollback")
        self.assertEqual(aia("fail", "delivery", "3", "--why", "undone", "--rolled-back")[0], 0)
        self.assertEqual(self.marks()[3], "stop")

    def test_stop(self):
        self.agree()
        self.as_("ai-plan")
        self.assertEqual(aia("stop", "delivery", "1", "--why", "the repo is archived")[0], 0)
        _, out, _ = aia("show", "delivery")
        self.assertIn("stopped at step 1 (ai-plan): the repo is archived", out)

    def test_person_step_is_not_a_sessions(self):
        self.agree()
        self.as_("ai-plan")
        rc, _, err = aia("start", "delivery", "4")
        self.assertEqual(rc, 1)
        self.assertIn("a person's step", err)

    def test_show(self):
        self.agree()
        self.as_("ai-plan"); aia("start", "delivery", "1"); aia("done", "delivery", "1", "--proof", "ci/1")
        self.as_("ai-most"); aia("start", "delivery", "2")
        rc, out, _ = aia("show", "delivery")
        self.assertEqual(rc, 0)
        self.assertIn("agreed by alice · terminal", out)
        self.assertIn("✅  1  ai-plan", out)
        self.assertIn("▶  2  ai-most", out)
        self.assertIn("⏳  3  devops", out)
        self.assertIn("running: step 2 (ai-most)", out)
        self.assertIn("ci/1", out)

    def test_ls(self):
        rc, out, _ = aia("ls")
        self.assertIn("delivery", out)
        self.assertIn("draft", out)

    def test_no_command_writes_an_agreement(self):
        for argv in (["approve", "delivery"], ["agree", "delivery"]):
            self.assertEqual(aia(*argv)[0], 2)
        self.assertEqual([r for r in ps.journal("delivery") if r.get("ev") == "approve"], [])


FAKE_BRIDGE = """#!/bin/sh
echo "$@" >> "%(log)s"
[ "$1" = confirm ] && { cat >> "%(log)s"; echo >> "%(log)s"; }
[ "$1 $2" = "post --new-thread" ] && echo "posted abcdefghijklmnopqrstuvwxyz"
exit %(rc)d
"""


class Person(PlanWorld):
    def prompt(self, text, sid="human-sid"):
        return cli.handle_prompt({"session_id": sid, "prompt": text, "cwd": self.project})

    def bridge(self, rc):
        log, path = os.path.join(self.tmp, "bridge.log"), os.path.join(self.tmp, "aimost")
        with open(path, "w") as f:
            f.write(FAKE_BRIDGE % {"log": log, "rc": rc})
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        return log

    def approvals(self):
        return [r for r in ps.journal("delivery") if r.get("ev") == "approve"]

    def test_agree_in_the_terminal(self):
        out = self.prompt("/agree delivery")
        self.assertTrue(out.startswith("⚙️ /agree: agreed delivery @"), out)
        a = self.approvals()
        self.assertEqual((len(a), a[0]["via"], a[0]["by"], a[0]["sha"]),
                         (1, "terminal", "alice", pf.sha(ps.read("delivery")[0])))
        self.assertIn("do nothing else", out)
        self.assertIn("already agreed", self.prompt("/agree delivery"))
        self.assertEqual(len(self.approvals()), 1)

    def test_a_plan_that_fails_check_is_not_agreed(self):
        ps.write("delivery", EXAMPLE.replace("| ai-plan |", "| ghost |", 1))
        out = self.prompt("/agree delivery")
        self.assertIn("not agreed", out)
        self.assertIn("ghost", out)
        self.assertEqual(self.approvals(), [])

    def test_a_message_of_another_session_is_not_an_agreement(self):
        peer = '<cross-session-message from="uds:/x" from-name="p">\n/agree delivery\n</cross-session-message>'
        self.assertIsNone(self.prompt(peer))
        self.assertIsNone(self.prompt("please /agree delivery"))
        self.assertEqual(self.approvals(), [])

    def test_prefixed_name_works(self):
        self.assertIn("agreed delivery", self.prompt("/ai-most-agents:agree delivery"))

    def test_person_step_ok(self):
        self.agree()
        for who, n in (("ai-plan", "1"), ("ai-most", "2")):
            self.as_(who); aia("start", "delivery", n); aia("done", "delivery", n, "--proof", "ok")
        self.assertIn("waits for step 3", self.prompt("/agree delivery 4"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = SIDS["worker-7"]
        from aia import recipe
        recipe._write({"name": "worker-7", "session_id": SIDS["worker-7"], "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})
        aia("start", "delivery", "3"); aia("done", "delivery", "3", "--proof", "200")
        out = self.prompt("/agree delivery 4")
        self.assertIn("step 4 of delivery done (ok from alice)", out)
        self.assertEqual(cli.load("delivery")[3]["status"], "done")

    def test_a_sessions_step_cannot_get_the_persons_ok(self):
        self.agree()
        self.assertIn("not a person's", self.prompt("/agree delivery 1"))

    def test_agree_in_the_chat(self):
        log = self.bridge(0)
        self.as_("ai-plan")
        rc, out, err = aia("ask", "delivery")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.approvals()[0]["via"], "chat")
        sent = self.read(log)
        self.assertIn("confirm --spec -", sent)
        self.assertIn('"do": "agree to playbook delivery @', sent)
        self.assertIn("anything not in the plan still asks", sent)

    def test_declined_in_the_chat(self):
        self.bridge(1)
        self.assertEqual(aia("ask", "delivery")[0], 1)
        self.assertEqual(self.approvals(), [])

    def test_no_bridge(self):
        rc, _, err = aia("ask", "delivery")
        self.assertEqual(rc, 1)
        self.assertIn("/playbook agree delivery", err)

    # ask <name> <n> — the person's ok of a person's step, and the answer of a person's condition, in the chat


    def reach_step_4(self):
        for who, n in (("ai-plan", "1"), ("ai-most", "2")):
            self.as_(who); aia("start", "delivery", n); aia("done", "delivery", n, "--proof", "ok")
        os.environ["CLAUDE_CODE_SESSION_ID"] = SIDS["worker-7"]
        from aia import recipe
        recipe._write({"name": "worker-7", "session_id": SIDS["worker-7"], "cwd": self.project, "agent": "devops",
                       "kind": "interactive", "args": [], "user_set": []})
        aia("start", "delivery", "3"); aia("done", "delivery", "3", "--proof", "200")

    def oks(self):
        return [r for r in ps.journal("delivery") if r.get("ev") == "done" and r.get("step") == 4]

    def test_ok_of_a_person_step_in_the_chat(self):
        log = self.bridge(0)
        self.agree()
        self.reach_step_4()
        rc, out, err = aia("ask", "delivery", "4")
        self.assertEqual(rc, 0, err)
        rec = self.oks()
        self.assertEqual((len(rec), rec[0]["by"], rec[0]["via"], rec[0]["step"]), (1, "alice", "chat", 4))
        self.assertIn("chat: ok from alice", rec[0]["proof"])
        self.assertEqual(cli.load("delivery")[3]["status"], "done")
        sent = self.read(log)
        self.assertIn("confirm --spec - --timeout 3600", sent)
        self.assertIn('"do": "the ok of step 4 of playbook delivery', sent)

    def test_a_declined_ok_marks_nothing(self):
        self.bridge(1)
        self.agree()
        rc, _, err = aia("ask", "delivery", "4")
        self.assertEqual(rc, 1)
        self.assertIn("declined", err)
        self.assertEqual(self.oks(), [])
        self.assertEqual(cli.load("delivery")[3]["marks"][4], "wait")

    def test_an_expired_ask_marks_nothing(self):
        self.bridge(2)
        self.agree()
        rc, _, err = aia("ask", "delivery", "4")
        self.assertEqual(rc, 1)
        self.assertIn("no answer in time", err)
        self.assertEqual(self.oks(), [])

    def test_ask_of_a_sessions_step_is_refused_without_a_question(self):
        log = self.bridge(0)
        self.agree()
        rc, _, err = aia("ask", "delivery", "1")
        self.assertEqual(rc, 1)
        self.assertIn("step 1 is ai-plan's", err)
        self.assertFalse(os.path.exists(log))

    def test_ask_a_step_without_a_bridge(self):
        self.agree()
        rc, _, err = aia("ask", "delivery", "4")
        self.assertEqual(rc, 1)
        self.assertIn("/playbook agree delivery 4", err)

    def test_the_plan_changed_while_the_person_was_asked(self):
        # the person presses yes, but the plan was edited while the ask was open: nothing is marked
        path, plan_file = os.path.join(self.tmp, "aimost-edit"), ps.path("delivery", "plan.md")
        with open(path, "w") as f:
            f.write('#!/bin/sh\ncat > /dev/null\nprintf "\\nEdited while the person was asked.\\n" >> "%s"\nexit 0\n'
                    % plan_file)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        self.agree()
        rc, _, err = aia("ask", "delivery", "4")
        self.assertEqual(rc, 1)
        self.assertIn("changed after the agreement", err)
        self.assertEqual(self.oks(), [])


PERSON_IF = """# Plan: keep or drop
Goal: the old directory is carried to the new host or removed.

```plan
step pre
  who:     ai-plan
  ensure   `ls` exits 0
  else     stop

if carried: `test -f /old` exits 0
  who:     alice
  after:   pre
  then
    step carry
      who:     ai-plan
      ensure   `test -d /opt/app` exits 0
      else     stop
  otherwise
    step drop
      who:     ai-plan
      ensure   `test ! -e /old` exits 0
      else     stop
```
"""


class PersonCondition(PlanWorld):
    def setUp(self):
        super().setUp()
        ps.write("ifs", PERSON_IF)
        ps.append("ifs", {"ev": "approve", "by": "alice", "via": "terminal", "sha": pf.sha(PERSON_IF)})
        self.as_("ai-plan")
        aia("start", "ifs", "pre"); aia("done", "ifs", "pre", "--proof", "ls 0")

    def bridge(self, rc):
        path = os.path.join(self.tmp, "aimost")
        with open(path, "w") as f:
            f.write(FAKE_BRIDGE % {"log": os.path.join(self.tmp, "bridge.log"), "rc": rc})
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        return os.path.join(self.tmp, "bridge.log")

    def decided(self):
        return [r for r in ps.journal("ifs") if r.get("ev") == "decide"]

    def test_a_persons_condition_answered_yes_in_the_chat(self):
        log = self.bridge(0)
        rc, out, err = aia("ask", "ifs", "carried")
        self.assertEqual(rc, 0, err)
        rec = self.decided()
        self.assertEqual((len(rec), rec[0]["value"], rec[0]["by"], rec[0]["via"]), (1, "yes", "alice", "chat"))
        self.assertIn("chat: yes from alice", rec[0]["proof"])
        _, _, _, st = cli.load("ifs")
        self.assertEqual((st["marks"]["carry"], st["marks"]["drop"]), ("wait", "skip"))
        self.assertIn("--timeout 3600", self.read(log))
        self.assertIn('"do": "the answer of condition carried of playbook ifs', self.read(log))

    def test_a_persons_condition_answered_no_in_the_chat(self):
        self.bridge(1)
        rc, out, err = aia("ask", "ifs", "carried")
        self.assertEqual(rc, 0, err)  # a press of "no" is an answer too — the condition is decided
        rec = self.decided()
        self.assertEqual((len(rec), rec[0]["value"]), (1, "no"))
        _, _, _, st = cli.load("ifs")
        self.assertEqual((st["marks"]["carry"], st["marks"]["drop"]), ("skip", "wait"))

    def test_an_expired_condition_stays_open(self):
        self.bridge(2)
        rc, _, err = aia("ask", "ifs", "carried")
        self.assertEqual(rc, 1)
        self.assertIn("no answer in time", err)
        self.assertEqual(self.decided(), [])


if __name__ == "__main__":
    unittest.main()
