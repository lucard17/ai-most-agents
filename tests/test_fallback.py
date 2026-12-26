"""Provider fallback: failures are recorded by the StopFailure hook, the pass's `fallback` step moves a session along its
chain and back (docs/fallback.md). No real restart, limits poll or API call: the world seams of `aia.fallback` are faked."""

import io
import json
import os
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import agent, agent_write, config, dispatch, fallback, hooks, idle, limits, locks, recipe, sleep

NOW = 100000.0
LONG = 7 * 3600     # a pass this long after a block note: the note is repeated


def row(alias, pct=10, status="ok", **kw):
    r = {"alias": alias, "status": status, "windows": [{"key": "5h", "used_percent": pct, "resets_at": None}] if pct is not None else [],
         "balances": [], "error": ""}
    r.update(kw)
    return r


def money(alias, usd=None):
    return {"alias": alias, "status": "ok", "windows": [], "balances": [{"currency": "USD", "amount": 40}],
            "spend": {"today": {"amount": usd}} if usd is not None else None, "error": ""}


class Base(Isolated):
    def setUp(self):
        super().setUp()
        os.environ["HOME"] = os.path.join(self.tmp, "home")
        os.makedirs(os.environ["HOME"])
        self.agents = os.path.join(self.tmp, "agents")
        self.moves, self.notes = [], []
        self.rc = 0
        self.idle = (True, "")
        self.limit_rows = {"sub-c": row("sub-c"), "sub-a": row("sub-a"), "sub-b": row("sub-b"), "api": money("api")}
        self.spent = {}
        self.current = {}                  # name -> alias
        self.sessions = ["dev-1"]
        self.setcfg()

    def setcfg(self, **fb):
        d = {"fallback": dict({"chain": ["sub-a", "sub-b", "api"]}, **fb), "agent": {"dirs": [self.agents]},
             "providers": {"claude": "claude", "sub-c": "claude-sub-c", "sub-a": "claude-sub-a", "sub-b": "claude-sub-b",
                           "api": "claude-api"}}
        self.config(d, user=True)
        self.cfg = config.load(self.project)
        return self.cfg

    def fail(self, name="dev-1", n=2, cls="rate_limit", at=NOW - 60, launcher="claude-sub-c"):
        for i in range(n):
            fallback.record_failure(name, launcher, cls, at - i)

    def seams(self):
        def mv(cfg, name, to, then):
            self.moves.append((name, to, then))
            return self.rc

        def cur(cfg, name):
            a = self.current.get(name, "sub-c")
            return a, "claude-" + a

        return [unittest.mock.patch.object(fallback, "_live_rows", side_effect=lambda cfg: [{"name": n, "sessionId": "s-" + n} for n in self.sessions]),
                unittest.mock.patch.object(fallback, "_current", side_effect=cur),
                unittest.mock.patch.object(fallback, "_limits", side_effect=lambda cfg: self.limit_rows),
                unittest.mock.patch.object(fallback, "_spend", side_effect=lambda cfg, a, now: self.spent.get(a, 0.0)),
                unittest.mock.patch.object(fallback, "_is_idle", side_effect=lambda cfg, name: self.idle),
                unittest.mock.patch.object(fallback, "_move", side_effect=mv),
                unittest.mock.patch.object(fallback, "_notify", side_effect=lambda cfg, text: self.notes.append(text))]

    def go(self, dry=False, now=NOW):
        ps = self.seams()
        for p in ps:
            p.start()
        try:
            o = io.StringIO()
            with redirect_stdout(o):
                res = fallback.once(self.cfg, dry, now)
            return res, o.getvalue()
        finally:
            for p in ps:
                p.stop()


class Classifier(unittest.TestCase):
    def test_the_sample_errors_get_their_class(self):
        c = hooks.classify_failure
        self.assertEqual(c("rate_limit", "429 usage limit reached for this week"), "rate_limit")
        self.assertEqual(c("unknown", "usage limit reached for this week"), "rate_limit")
        self.assertEqual(c("server_error", "API Error: Connection closed mid-response (500)"), "server_error")
        self.assertEqual(c("unknown", "API Error: 503 upstream connect error or disconnect/reset before headers"), "server_error")
        self.assertEqual(c("unknown", "API Error: 529 overloaded_error: Overloaded"), "overloaded")
        self.assertEqual(c("overloaded", "server busy"), "overloaded")
        self.assertEqual(c("unknown", "request failed: read ECONNRESET"), "connection")
        self.assertEqual(c("unknown", "fetch failed: ETIMEDOUT"), "connection")
        self.assertEqual(c("billing_error", ""), "billing")
        self.assertEqual(c("unknown", "Your credit balance is too low to access the API"), "billing")
        self.assertEqual(c("account_on_hold", ""), "billing")

    def test_rejected_keys_and_invalid_requests_are_not_provider_failures(self):
        c = hooks.classify_failure
        self.assertEqual(c("authentication_failed", "key rejected"), "")
        self.assertEqual(c("invalid_request", "prompt is too long"), "")
        self.assertEqual(c("max_output_tokens", ""), "")
        self.assertEqual(c("unknown", "something odd"), "")


class Hook(Base):
    def test_the_stop_failure_hook_appends_the_failure_and_restarts_nothing(self):
        sid = "11111111-2222-3333-4444-555555555555"
        p = recipe.path("dev-1")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            json.dump({"version": 1, "name": "dev-1", "session_id": sid, "cwd": self.project, "launcher": "claude-sub-c",
                       "kind": "interactive"}, f)
        with unittest.mock.patch.object(fallback, "_move", side_effect=AssertionError("the hook never moves")):
            hooks.stop_failure({"hook_event_name": "StopFailure", "session_id": sid, "cwd": self.project,
                                "error": "server_error", "error_details": "API Error: 502 bad gateway"})
            hooks.stop_failure({"session_id": sid, "cwd": self.project, "error": "authentication_failed"})
        rows = fallback.read_failures("dev-1")
        self.assertEqual([(r["class"], r["launcher"]) for r in rows], [("server_error", "claude-sub-c")])


class Decide(Base):
    def test_n_failures_in_the_window_move_to_the_first_chain_provider_with_headroom(self):
        self.fail()
        res, out = self.go()
        self.assertEqual(res["count"], 1)
        self.assertEqual([(m[0], m[1]) for m in self.moves], [("dev-1", "sub-a")])
        self.assertIn("sub-c", self.moves[0][2])
        self.assertIn("repeated API errors", self.moves[0][2])
        self.assertEqual(fallback.read_move("dev-1")["from"], "sub-c")
        self.assertEqual(fallback.read_move("dev-1")["to"], "sub-a")
        self.assertEqual(len(self.notes), 1)
        self.assertIn("move sub-c -> sub-a", self.notes[0])
        self.assertIn("move sub-c -> sub-a", self.log("fallback"))

    def test_fewer_failures_old_failures_and_other_classes_do_not_move(self):
        self.fail(n=1)
        fallback.record_failure("dev-1", "claude-sub-c", "rate_limit", NOW - 3000)     # outside the window
        fallback.record_failure("dev-1", "claude-sub-c", "other", NOW - 10)             # not a class
        fallback.record_failure("dev-1", "claude-other", "rate_limit", NOW - 10)        # another provider
        self.go()
        self.assertEqual(self.moves, [])

    def test_a_provider_over_headroom_is_skipped(self):
        self.fail()
        self.limit_rows["sub-a"] = row("sub-a", 93)
        self.go()
        self.assertEqual([m[1] for m in self.moves], ["sub-b"])

    def test_an_unknown_limits_row_is_skipped_too(self):
        self.fail()
        self.limit_rows["sub-a"] = row("sub-a", None, status="error")
        self.go()
        self.assertEqual([m[1] for m in self.moves], ["sub-b"])

    def test_an_api_provider_over_its_daily_money_is_skipped_and_the_owner_is_told(self):
        self.setcfg(chain=["api"])
        self.fail()
        self.spent["api"] = 5.5
        res, out = self.go()
        self.assertEqual(self.moves, [])
        self.assertEqual(res["count"], 0)
        self.assertIn("blocked", out)
        self.assertEqual(len(self.notes), 1)
        self.assertIn("api spent $5.50 of $5", self.notes[0])
        self.go(now=NOW + 60)                                    # the same reason: not told again
        self.assertEqual(len(self.notes), 1)
        self.fail(at=NOW + LONG - 60)
        self.go(now=NOW + LONG)                                  # a long time later, still failing: told again
        self.assertEqual(len(self.notes), 2)

    def test_an_api_provider_under_its_daily_money_takes_the_session(self):
        self.setcfg(chain=["api"])
        self.fail()
        self.spent["api"] = 2.0
        self.go()
        self.assertEqual([m[1] for m in self.moves], ["api"])

    def test_the_own_subscription_over_move_pct_moves_before_any_failure(self):
        self.limit_rows["sub-c"] = row("sub-c", 96)
        self.go()
        self.assertEqual([m[1] for m in self.moves], ["sub-a"])
        self.assertEqual(fallback.read_move("dev-1")["why"], "limit")
        self.assertIn("nearly full", self.moves[0][2])

    def test_below_move_pct_nothing_moves(self):
        self.limit_rows["sub-c"] = row("sub-c", 94)
        self.go()
        self.assertEqual(self.moves, [])

    def test_no_provider_with_headroom_is_blocked_not_moved(self):
        self.fail()
        for a in ("sub-a", "sub-b"):
            self.limit_rows[a] = row(a, 99)
        self.spent["api"] = 9
        res, out = self.go()
        self.assertEqual((res["count"], self.moves), (0, []))
        self.assertIn("sub-a 99% full", self.notes[0])


class Back(Base):
    def moved(self, at=NOW - 4000, **kw):
        self.current["dev-1"] = "sub-a"
        fallback._write_move("dev-1", dict({"from": "sub-c", "to": "sub-a", "why": "errors", "at": at}, **kw))

    def test_it_goes_back_when_the_own_subscription_is_below_back_pct_and_it_was_quiet(self):
        self.moved()
        self.limit_rows["sub-c"] = row("sub-c", 70)
        self.go()
        self.assertEqual([(m[0], m[1]) for m in self.moves], [("dev-1", "sub-c")])
        self.assertIsNone(fallback.read_move("dev-1"))
        self.assertIn("back sub-a -> sub-c", self.notes[0])

    def test_not_back_while_the_own_subscription_is_over_back_pct_or_not_quiet_yet(self):
        self.moved()
        self.limit_rows["sub-c"] = row("sub-c", 85)
        self.go()
        self.assertEqual(self.moves, [])
        self.limit_rows["sub-c"] = row("sub-c", 70)
        fallback.record_failure("dev-1", "claude-sub-a", "server_error", NOW - 600)     # one failure 10 minutes ago
        self.go()
        self.assertEqual(self.moves, [])
        self.go(now=NOW + 1300)                                                          # 30 minutes quiet now
        self.assertEqual([m[1] for m in self.moves], ["sub-c"])

    def test_failures_before_the_move_do_not_count_after_it(self):
        self.moved(at=NOW - 30)
        self.fail(launcher="claude-sub-a", at=NOW - 40)      # on the old provider's turn, before the move
        self.go()
        self.assertEqual(self.moves, [])

    def test_failing_again_on_the_fallback_goes_on_along_the_chain_not_back(self):
        self.moved(at=NOW - 500)
        self.fail(launcher="claude-sub-a", at=NOW - 10)
        self.go()
        self.assertEqual([m[1] for m in self.moves], ["sub-b"])
        self.assertEqual(fallback.read_move("dev-1")["from"], "sub-c")       # the original stays the original
        self.assertEqual(fallback.read_move("dev-1")["to"], "sub-b")

    def test_a_session_moved_by_hand_forgets_the_record(self):
        self.current["dev-1"] = "sub-b"
        fallback._write_move("dev-1", {"from": "sub-c", "to": "sub-a", "why": "errors", "at": NOW - 4000})
        self.go()
        self.assertEqual(self.moves, [])


class Pass(Base):
    def test_a_busy_session_waits_for_the_next_pass(self):
        self.fail()
        self.idle = (False, "running a tool")
        res, out = self.go()
        self.assertEqual((res["count"], self.moves), (0, []))
        self.assertIn("busy", out)
        self.idle = (True, "")
        self.go()
        self.assertEqual(len(self.moves), 1)

    def test_a_locked_session_is_skipped(self):
        self.fail()
        with unittest.mock.patch.object(locks, "session", side_effect=locks.Busy("restart", {"what": "x"})):
            res, out = self.go()
        self.assertEqual(res["count"], 0)
        self.assertIn("busy this pass", out)
        self.assertIsNone(fallback.read_move("dev-1"))

    def test_at_most_two_moves_per_pass(self):
        self.sessions = ["dev-1", "dev-2", "dev-3"]
        for n in self.sessions:
            self.fail(n)
        res, out = self.go()
        self.assertEqual(res["count"], 2)
        self.assertEqual(len(self.moves), 2)
        self.assertIn("over fallback.max_moves", out)

    def test_a_failed_move_backs_off_for_half_an_hour_and_says_so(self):
        self.fail()
        self.rc = 1
        res, out = self.go()
        self.assertEqual(len(self.moves), 1)
        self.assertIsNone(fallback.read_move("dev-1"))
        self.assertIn("FAILED", self.notes[0])
        self.go(now=NOW + 600)
        self.assertEqual(len(self.moves), 1)             # not tried again
        self.rc = 0
        self.fail(at=NOW + 1850)
        self.go(now=NOW + 1900)
        self.assertEqual(len(self.moves), 2)

    def test_report_mode_never_restarts_and_never_writes_a_record(self):
        self.setcfg(mode="report")
        self.fail()
        res, out = self.go()
        self.assertEqual((res["count"], self.moves, self.notes), (1, [], []))
        self.assertIn("would move sub-c -> sub-a", out)
        self.assertIn("would move", self.log("fallback"))
        self.assertIsNone(fallback.read_move("dev-1"))

    def test_dry_run_never_restarts(self):
        self.fail()
        res, out = self.go(dry=True)
        self.assertEqual((res["count"], self.moves, self.notes), (1, [], []))
        self.assertIn("would move", out)

    def test_a_session_without_a_chain_is_untouched(self):
        self.setcfg(chain=[])
        self.fail()
        self.limit_rows["sub-c"] = row("sub-c", 99)
        with unittest.mock.patch.object(fallback, "_limits", side_effect=AssertionError("no chain, no limits poll")):
            res, out = self.go()
        self.assertEqual((res["count"], self.moves, self.notes, out), (0, [], [], ""))

    def test_the_manifest_chain_beats_the_config_chain(self):
        self.write(os.path.join(self.agents, "dev-1", "agent.json"), json.dumps({"version": 1, "fallback": ["sub-b"]}))
        self.fail()
        self.go()
        self.assertEqual([m[1] for m in self.moves], ["sub-b"])
        self.assertEqual(fallback.chain_of(self.cfg, "dev-1"), (["sub-b"], "manifest"))
        self.assertEqual(fallback.chain_of(self.cfg, "dev-2"), (["sub-a", "sub-b", "api"], "config"))

    def test_the_dispatcher_pass_runs_the_fallback_step_before_desired_and_obeys_dry_run(self):
        self.fail()
        with unittest.mock.patch.object(limits, "collect", return_value=[]), \
             unittest.mock.patch.object(idle, "_pass", return_value=0), \
             unittest.mock.patch.object(sleep, "_pass", return_value=0):
            for p in self.seams():
                p.start()
            try:
                res = dispatch.once(self.cfg, dry=True, now=NOW)
                self.assertEqual(res["steps"]["fallback"]["count"], 1)
                self.assertEqual(self.moves, [])
                res = dispatch.once(self.cfg, now=NOW)
            finally:
                unittest.mock.patch.stopall()
        self.assertEqual(res["steps"]["fallback"], {"count": 1})
        self.assertEqual(len(self.moves), 1)
        self.assertLess(dispatch.STEPS.index("fallback"), dispatch.STEPS.index("desired"))
        self.assertIn("fallback 1, desired", self.log("dispatch"))


class Surface(Base):
    def test_the_manifest_takes_a_fallback_list_and_aia_agent_set_writes_it(self):
        self.write(os.path.join(self.agents, "dev-1", "agent.json"), json.dumps({"version": 1, "name": "dev-1"}))
        o = io.StringIO()
        with redirect_stdout(o), redirect_stderr(io.StringIO()):
            rc = agent_write.apply_set(self.cfg, "dev-1", ["fallback=sub-a,api"])
        self.assertEqual(rc, 0, o.getvalue())
        man, problems = agent.load_manifest(self.cfg, "dev-1")
        self.assertEqual(man["fallback"], ["sub-a", "api"])
        self.assertEqual([p for p in problems if p.startswith("error")], [])
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            agent_write.apply_set(self.cfg, "dev-1", ["fallback=-"])
        self.assertNotIn("fallback", agent.load_manifest(self.cfg, "dev-1")[0])
        self.assertIn("error: manifest `fallback` must list provider names (strings)",
                      agent.manifest_problems({"version": 1, "fallback": [1]}))
        self.assertIn("error: manifest key 'fallback' must be a list", agent.manifest_problems({"version": 1, "fallback": "a"}))

    def test_the_agent_view_shows_the_chain_and_the_move(self):
        fallback._write_move("dev-1", {"from": "sub-c", "to": "sub-a", "why": "errors", "at": 5})
        v = fallback.view(self.cfg, "dev-1")
        self.assertEqual(v["chain"], ["sub-a", "sub-b", "api"])
        self.assertEqual(v["source"], "config")
        self.assertEqual(v["moved"], {"from": "sub-c", "to": "sub-a", "why": "errors", "at": 5})
        self.assertEqual(agent.view(self.cfg, "dev-1").get("known"), False)

    def test_ls_json_lists_the_live_sessions_with_their_decision(self):
        self.fail()
        ps = self.seams()
        for p in ps:
            p.start()
        try:
            o = io.StringIO()
            with redirect_stdout(o):
                self.assertEqual(fallback.ls(self.cfg, True), 0)
        finally:
            for p in ps:
                p.stop()
        d = json.loads(o.getvalue())
        s = d["sessions"][0]
        self.assertEqual((d["mode"], s["name"], s["action"], s["to"], s["errors"]), ("apply", "dev-1", "move", "sub-a", 2))
        self.assertEqual(s["headroom"]["sub-a"], 10.0)
        self.assertEqual(self.moves, [])                                 # ls only reads

    def test_the_config_schema_knows_the_section(self):
        self.assertEqual(config.DEFAULTS["fallback"]["mode"], "apply")
        self.assertEqual(config.DEFAULTS["fallback"]["chain"], [])
        self.assertEqual(fallback.conf({"fallback": {"errors": "x", "daily_usd": 3}})["errors"], 2)
        self.assertEqual(fallback.conf({"fallback": {"errors": "x", "daily_usd": 3}})["daily_usd"], 3)


if __name__ == "__main__":
    unittest.main()
