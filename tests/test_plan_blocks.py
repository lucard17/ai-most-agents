"""plan spec (change plan-blocks) — block plans: parsing and check."""

import unittest

from aia import plan_blocks, plan_format

BLOCKS = """# Plan: move the app from host-a to host-b
Goal: the app runs on host-b; nothing points to 203.0.113.1
Curator: ops-curator

## Proposal
**Why.** host-a goes away for maintenance.
**What changes.** The app runs on host-b.
**What does not change.** Code and images.
**Risks.** About a minute of downtime.
**Rollback.** Before switch nothing changed; switch has its own rollback.

```plan
step preflight
  who:     ops
  within:  10m
  require  host-b is up; the app's containers there are stopped
  do       mover verify
           host-verify before
  ensure   `mover verify` exits 0
  else     stop

if carried: `ssh host-a test -f /opt/app/.deployed-after-leave` exits 0
  who:     ops
  after:   preflight
  then
    step carry-opt
      who:     ops
      do       rsync /opt/app from host-a to host-b
      ensure   `diff -r` of the two trees is empty
      else     fix 1

step switch confirm   # the person picks the minute
  who:     ops
  after:   preflight, carry-opt
  do       mover go
  ensure   `mover check` exits 0; 203.0.113.1 in the proxy config — 0
  else     run switch-back

for gw in gw-1, gw-2:
  step gateway
    who:     ops
    after:   switch
    do       on ${gw}: upstreams 203.0.113.1 -> 203.0.113.2, `nginx -t`, reload
    ensure   203.0.113.1 in the file on ${gw} — 0
    else     fix 2

noreturn accept
step accept
  who:     ops
  after:   gateway
  ensure   `verify after` shows 0 red lines
  else     run move-back

step report
  who:     ops-curator
  after:   accept
  ensure   a link to the post https://chat.example/p/1
  else     fix 1

recovery switch-back
  who:     ops
  do       mover rollback
  ensure   the app answers 200 on host-a
  else     stop

recovery move-back
  who:     ops
  do       the same move from host-b to host-a
  ensure   `verify` on host-a exits 0
  else     stop
```
"""

KNOWN = {"ops", "ops-curator"}


def parse(text=BLOCKS):
    return plan_format.parse(text)


def problems(text=BLOCKS, people=("alice",)):
    p, errors = parse(text)
    if errors:
        return errors
    return plan_format.check(p, KNOWN, set(people), ["exits", "returns", "green"])


class Parse(unittest.TestCase):
    def test_example_parses_and_checks(self):
        p, errors = parse()
        self.assertEqual(errors, [])
        self.assertEqual(problems(), [])
        ids = [s["num"] for s in p["steps"]]
        self.assertEqual(ids, ["preflight", "carried", "carry-opt", "switch", "gateway[gw-1]", "gateway[gw-2]",
                               "accept", "report", "switch-back", "move-back"])

    def test_step_fields(self):
        s = {x["num"]: x for x in parse()[0]["steps"]}
        self.assertEqual(s["preflight"]["do"], "mover verify\nhost-verify before")
        self.assertEqual(s["preflight"]["require"], "host-b is up; the app's containers there are stopped")
        self.assertEqual(s["preflight"]["within"], "10m")
        self.assertEqual((s["switch"]["confirm"], s["switch"]["if_not"]["kind"], s["switch"]["if_not"]["run"]),
                         ("yes", "run", "switch-back"))
        self.assertEqual(s["carry-opt"]["if_not"], {"kind": "fix", "n": 1, "text": "", "run": ""})

    def test_if_branch_waits_for_its_decision(self):
        s = {x["num"]: x for x in parse()[0]["steps"]}
        self.assertEqual(s["carried"]["kind"], "if")
        self.assertEqual(s["carried"]["after"], ["preflight"])
        self.assertEqual(s["carry-opt"]["branch"], ("carried", "then"))
        self.assertIn("carried", s["carry-opt"]["after"])

    def test_loop_is_unrolled_and_after_means_all_iterations(self):
        s = {x["num"]: x for x in parse()[0]["steps"]}
        self.assertIn("on gw-2:", s["gateway[gw-2]"]["do"])
        self.assertEqual(s["gateway[gw-1]"]["after"], ["switch"])
        self.assertEqual(s["accept"]["after"], ["gateway[gw-1]", "gateway[gw-2]"])

    def test_after_inside_a_loop_is_the_same_iteration(self):
        text = BLOCKS.replace('''    else     fix 2
''', '''    else     fix 2
  step probe
    who:     ops
    after:   gateway
    ensure   `curl -s ${gw}` returns 307
    else     stop
''')
        s = {x["num"]: x for x in parse(text)[0]["steps"]}
        self.assertEqual(s["probe[gw-2]"]["after"], ["gateway[gw-2]"])

    def test_recovery_and_noreturn(self):
        p = parse()[0]
        s = {x["num"]: x for x in p["steps"]}
        self.assertEqual(s["switch-back"]["kind"], "recovery")
        self.assertEqual(p["noreturn"], ["accept"])

    def test_loop_confirm_is_one_group(self):
        text = BLOCKS.replace("for gw in gw-1, gw-2:", "for gw in gw-1, gw-2 confirm:")
        s = {x["num"]: x for x in parse(text)[0]["steps"]}
        self.assertEqual(s["gateway[gw-1]"]["confirm"], "yes")
        self.assertTrue(s["gateway[gw-1]"]["group"])
        self.assertEqual(s["gateway[gw-1]"]["group"], s["gateway[gw-2]"]["group"])
        self.assertEqual(parse()[0]["steps"][4]["group"], "")

    def test_table_plans_are_untouched(self):
        from test_plan import EXAMPLE
        p, errors = plan_format.parse(EXAMPLE)
        self.assertEqual(errors, [])
        self.assertNotIn("format", p)


class Check(unittest.TestCase):
    def test_a_step_without_a_checkable_ensure(self):
        out = problems(BLOCKS.replace("`mover verify` exits 0", "works well"))
        self.assertIn("step preflight: 'ensure' cannot be checked — give a number, a link, a command or a state "
                      "(line 13): 'works well'", out)

    def test_a_step_without_ensure_or_else(self):
        out = problems(BLOCKS.replace("  ensure   `mover verify` exits 0\n", "").replace("  else     stop\n", "", 1))
        self.assertIn("step preflight: no ensure", out)
        self.assertIn("step preflight: no else (fix <N> | rollback (…) | stop | run <recovery>)", out)

    def test_proposal_label_missing(self):
        out = problems(BLOCKS.replace("**Risks.** About a minute of downtime.\n", ""))
        self.assertEqual(out, ["proposal: no Risks"])

    def test_run_to_no_recovery(self):
        out = problems(BLOCKS.replace("else     run switch-back", "else     run preflight"))
        self.assertIn("step switch: else run preflight — no such recovery", out)
        self.assertIn("recovery switch-back is never run (no step says else run switch-back)", out)

    def test_rollback_after_noreturn(self):
        out = problems(BLOCKS.replace("  ensure   a link to the post https://chat.example/p/1\n  else     fix 1",
                                      "  ensure   a link to the post https://chat.example/p/1\n  else     rollback (delete)"))
        self.assertEqual(out, ["step report: else rollback after noreturn accept — the way back is a recovery "
                               "(else run …)"])

    def test_unexpanded_placeholder(self):
        out = problems(BLOCKS.replace("mover go", "mover go ${NEW_IP}"))
        self.assertIn("step switch: unexpanded ${NEW_IP}", out)

    def test_if_condition_must_be_checkable_unless_a_person_decides(self):
        vague = BLOCKS.replace("`ssh host-a test -f /opt/app/.deployed-after-leave` exits 0", "it seems so")
        self.assertIn("if carried (line 22): the condition cannot be checked — give a number, a link, a command or a "
                      "state: 'it seems so'", problems(vague))
        by_person = vague.replace("if carried: it seems so\n  who:     ops", "if carried: it seems so\n  who:     alice")
        self.assertEqual(problems(by_person), [])

    def test_bad_statement_and_field(self):
        out = problems(BLOCKS.replace("step report\n", "stepp report\n"))
        self.assertTrue(any("not a statement" in e for e in out), out)
        out = problems(BLOCKS.replace("  within:  10m\n", "  whithin: 10m\n"))
        self.assertTrue(any("unknown field: whithin: 10m" in e for e in out), out)

    def test_else_forms(self):
        self.assertEqual(plan_blocks._else("rollback (mover rollback)")["text"], "mover rollback")
        self.assertEqual(plan_blocks._else("fix 3")["n"], 3)
        self.assertEqual(plan_blocks._else("jump x")["kind"], "")


if __name__ == "__main__":
    unittest.main()
