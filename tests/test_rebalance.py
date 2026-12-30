"""aia rebalance: the process moves idle sessions between interchangeable subscriptions when a window is hot and one
is cold (docs/rebalance.md). No real limits poll, usage database, restart or notification: the seams of `aia.rebalance`
are faked."""

import io
import os
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import config, fallback, rebalance

NOW = 1000000.0


def win(key, used, elapsed=None):
    """A limits window; `elapsed` — the share (0..1) of its period already gone (resets_at follows from it)."""
    period = rebalance.PERIOD[key]
    resets = NOW + period * (1.0 - elapsed) if elapsed is not None else None
    return {"key": key, "used_percent": used, "resets_at": resets}


def row(alias, *windows, status="ok"):
    return {"alias": alias, "status": status, "windows": list(windows), "balances": [], "error": ""}


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.limits_rows = {}
        self.sessions = ["dev-1"]
        self.current = {"dev-1": "go-a"}
        self.ctx = {"dev-1": 1000}
        self.windows = {"go-a": 1000000, "go-b": 1000000, "go-c": 1000000, "go-tess": 1000000, "minimax": 400000}
        self.usage = {}
        self.moves = []
        self.notes = []
        self.rc = 0
        self.idle = (True, "")
        self.setcfg()

    def setcfg(self, **rb):
        base = {"mode": "apply", "pools": {"go": ["go-a", "go-b", "go-c"]},
                "spill": {"go": ["minimax"]}, "skip": ["workbench"]}
        base.update(rb)
        d = {"rebalance": base,
             "providers": {a: "claude-" + a for a in ("go-a", "go-b", "go-c", "go-tess", "minimax")}}
        self.config(d, user=True)
        self.cfg = config.load(self.project)
        return self.cfg

    def hot_cold(self):
        """go-a hot (month 90%), go-b cold (month 20%), go-c warm (month 30%); dev-1 burns 500 on go-a."""
        self.limits_rows = {"go-a": row("go-a", win("month", 90, 0.5)),
                            "go-b": row("go-b", win("month", 20, 0.5)),
                            "go-c": row("go-c", win("month", 30, 0.5)),
                            "minimax": row("minimax", win("week", 5, 0.5))}
        self.usage = {"dev-1": {"go-a": 500.0}}

    def seams(self):
        def mv(cfg, name, to, then):
            self.moves.append((name, to, then))
            return self.rc

        def cur(cfg, name):
            a = self.current.get(name, "go-a")
            return a, "claude-" + a

        return [unittest.mock.patch.object(rebalance, "_live_rows",
                                           side_effect=lambda cfg: [{"name": n, "sessionId": "s-" + n} for n in self.sessions]),
                unittest.mock.patch.object(rebalance, "_current", side_effect=cur),
                unittest.mock.patch.object(rebalance, "_limits", side_effect=lambda cfg: self.limits_rows),
                unittest.mock.patch.object(rebalance, "_usage", side_effect=lambda cfg, now: self.usage),
                unittest.mock.patch.object(rebalance, "_ctx_tokens", side_effect=lambda r: self.ctx.get(r["name"], 0)),
                unittest.mock.patch.object(rebalance, "_window_of", side_effect=lambda cfg, a: self.windows.get(a, 0)),
                unittest.mock.patch.object(rebalance, "_is_idle", side_effect=lambda cfg, name: self.idle),
                unittest.mock.patch.object(rebalance, "_move", side_effect=mv),
                unittest.mock.patch.object(rebalance, "_notify", side_effect=lambda cfg, text: self.notes.append(text))]

    def plan(self, now=NOW):
        ps = self.seams()
        for p in ps:
            p.start()
        try:
            return rebalance.plan_pass(self.cfg, now)
        finally:
            for p in ps:
                p.stop()

    def once(self, dry=False, now=NOW):
        ps = self.seams()
        for p in ps:
            p.start()
        try:
            o, e = io.StringIO(), io.StringIO()
            with redirect_stdout(o), redirect_stderr(e):
                res = rebalance.once(self.cfg, dry=dry, now=now)
            return res, o.getvalue()
        finally:
            for p in ps:
                p.stop()


class Plan(Base):
    def test_hot_window_moves_the_biggest_burner_to_the_coldest_provider(self):
        self.hot_cold()
        p = self.plan()
        self.assertEqual(len(p["moves"]), 1)
        mv = p["moves"][0]
        self.assertEqual((mv["name"], mv["from"], mv["to"], mv["burn"], mv["ctx"]), ("dev-1", "go-a", "minimax", 500.0, 1000))
        st = p["pools"]["go"]
        self.assertEqual((st["go-a"]["hot"], st["go-b"]["cold"], st["go-c"]["hot"]), (True, True, False))
        self.assertEqual(st["go-a"]["projected"], 180.0)                    # 90 x 1.0 / 0.5

    def test_the_biggest_burner_of_two_sessions_goes_first(self):
        self.hot_cold()
        self.sessions = ["dev-1", "dev-2"]
        self.current = {"dev-1": "go-a", "dev-2": "go-a"}
        self.usage = {"dev-1": {"go-a": 100.0}, "dev-2": {"go-a": 900.0}}
        p = self.plan()
        self.assertEqual(p["moves"][0]["name"], "dev-2")

    def test_projection_marks_a_subscription_hot_below_the_used_threshold(self):
        self.limits_rows = {"go-a": row("go-a", win("month", 50, 0.25)),       # projected 200%
                            "go-b": row("go-b", win("month", 10, 0.5)),
                            "go-c": row("go-c", win("month", 80, 0.9))}        # 80 < 85 used, projected 89 → warm, not cold
        self.usage = {"dev-1": {"go-a": 10.0}}
        p = self.plan()
        self.assertTrue(p["pools"]["go"]["go-a"]["hot"])
        self.assertFalse(p["pools"]["go"]["go-c"]["cold"])
        self.assertEqual(p["moves"][0]["to"], "go-b")

    def test_a_stale_month_projection_does_not_block_a_cold_target(self):
        # go-b: month 53% at 30% of the period (projected 177%, hot) but its week is 1% — it is a cold target all the same
        self.limits_rows = {"go-a": row("go-a", win("month", 90, 0.5)),
                            "go-b": row("go-b", win("month", 53, 0.3), win("week", 1, 0.4), win("5h", 0, 0.5)),
                            "go-c": row("go-c", win("month", 90, 0.5))}
        self.usage = {"dev-1": {"go-a": 100.0}}
        p = self.plan()
        st = p["pools"]["go"]["go-b"]
        self.assertTrue(st["cold"])
        self.assertTrue(st["hot"])                                           # the old burn still shows in the projection
        self.assertEqual(p["moves"][0]["to"], "go-b")

    def test_cold_needs_every_window_below_the_target(self):
        self.limits_rows = {"go-a": row("go-a", win("month", 93, 0.5)),
                            "go-b": row("go-b", win("week", 30, 0.5), win("month", 75, 0.5)),   # month 75 ≥ 70 → not cold
                            "go-c": row("go-c", win("month", 20, 0.5))}
        self.usage = {"dev-1": {"go-a": 100.0}}
        p = self.plan()
        self.assertFalse(p["pools"]["go"]["go-b"]["cold"])
        self.assertEqual(p["moves"][0]["to"], "go-c")

    def test_spill_stands_equal_with_the_pool_targets_by_coldness(self):
        self.limits_rows = {"go-a": row("go-a", win("month", 93, 0.5)),
                            "go-b": row("go-b", win("month", 40, 0.5)),
                            "go-c": row("go-c", win("month", 35, 0.5)),
                            "minimax": row("minimax", win("week", 5, 0.5))}       # colder than go-c, outside the pool: still first
        self.usage = {"dev-1": {"go-a": 100.0}}
        p = self.plan()
        self.assertEqual(p["moves"][0]["to"], "minimax")

    def test_spill_takes_a_session_when_no_pool_target_fits(self):
        self.limits_rows = {"go-a": row("go-a", win("month", 93, 0.5)),
                            "go-b": row("go-b", win("month", 93, 0.5)),
                            "go-c": row("go-c", win("month", 90, 0.5)),
                            "minimax": row("minimax", win("week", 5, 0.5))}
        self.usage = {"dev-1": {"go-a": 100.0}}
        self.ctx = {"dev-1": 300000}                                          # fits 85% of minimax's 400000 window
        p = self.plan()
        self.assertEqual(p["moves"][0]["to"], "minimax")

    def test_context_must_fit_the_target_window(self):
        self.limits_rows = {"go-a": row("go-a", win("month", 93, 0.5)),
                            "go-b": row("go-b", win("month", 93, 0.5)),
                            "go-c": row("go-c", win("month", 93, 0.5)),
                            "minimax": row("minimax", win("week", 5, 0.5))}
        self.usage = {"dev-1": {"go-a": 100.0}}
        self.ctx = {"dev-1": 380000}                                          # > 85% of 400000
        p = self.plan()
        self.assertEqual(p["moves"], [])
        self.assertTrue(any("no session fits" in n for n in p["notes"]))

    def test_a_pool_target_with_a_smaller_window_is_fit_checked_too(self):
        self.setcfg(pools={"mix": ["go-a", "go-b"]})
        self.limits_rows = {"go-a": row("go-a", win("month", 93, 0.5)),
                            "go-b": row("go-b", win("month", 20, 0.5))}
        self.usage = {"dev-1": {"go-a": 100.0}}
        self.windows["go-b"] = 200000
        self.ctx = {"dev-1": 190000}                                          # > 85% of 200000
        p = self.plan()
        self.assertEqual(p["moves"], [])

    def test_skipped_session_is_left_alone(self):
        self.hot_cold()
        self.sessions = ["workbench", "dev-2"]
        self.current = {"workbench": "go-a", "dev-2": "go-a"}
        self.usage = {"workbench": {"go-a": 900.0}, "dev-2": {"go-a": 100.0}}
        p = self.plan()
        self.assertEqual(p["moves"][0]["name"], "dev-2")

    def test_a_session_in_cooldown_is_not_moved_again(self):
        self.hot_cold()
        self.sessions = ["dev-1", "dev-2"]
        self.current = {"dev-1": "go-a", "dev-2": "go-a"}
        self.usage = {"dev-1": {"go-a": 900.0}, "dev-2": {"go-a": 100.0}}
        rebalance._write_move("dev-1", {"from": "go-a", "to": "go-b", "why": "x", "at": int(NOW - 3600)})
        p = self.plan()
        self.assertEqual(p["moves"][0]["name"], "dev-2")
        rebalance._write_move("dev-1", {"from": "go-a", "to": "go-b", "why": "x", "at": int(NOW - 13 * 3600)})
        p = self.plan()
        self.assertEqual(p["moves"][0]["name"], "dev-1")

    def test_a_session_in_a_fallback_move_is_left_to_fallback(self):
        self.hot_cold()
        self.sessions = ["dev-1", "dev-2"]
        self.current = {"dev-1": "go-a", "dev-2": "go-a"}
        self.usage = {"dev-1": {"go-a": 900.0}, "dev-2": {"go-a": 100.0}}
        fallback._write_move("dev-1", {"from": "go-a", "to": "go-b", "why": "limit", "at": 1})
        p = self.plan()
        self.assertEqual(p["moves"][0]["name"], "dev-2")

    def test_max_moves_limits_one_pass(self):
        self.setcfg(max_moves=1)
        self.limits_rows = {"go-a": row("go-a", win("month", 95, 0.5)),
                            "go-b": row("go-b", win("month", 88, 0.5)),
                            "go-c": row("go-c", win("month", 20, 0.5))}
        self.sessions = ["dev-1", "dev-2"]
        self.current = {"dev-1": "go-a", "dev-2": "go-b"}
        self.usage = {"dev-1": {"go-a": 100.0}, "dev-2": {"go-b": 100.0}}
        p = self.plan()
        self.assertEqual(len(p["moves"]), 1)
        self.assertEqual(p["moves"][0]["from"], "go-a")                      # the hotter source first

    def test_unknown_or_failed_limits_rows_are_never_targets(self):
        self.limits_rows = {"go-a": row("go-a", win("month", 93, 0.5)),
                            "go-b": row("go-b", status="error"),
                            "go-c": row("go-c", win("month", 20, 0.5))}
        self.usage = {"dev-1": {"go-a": 100.0}}
        p = self.plan()
        self.assertIsNone(p["pools"]["go"]["go-b"])
        self.assertEqual(p["moves"][0]["to"], "go-c")


class Pass(Base):
    def test_report_mode_never_moves(self):
        self.hot_cold()
        self.setcfg(mode="report")
        res, out = self.once()
        self.assertEqual(res["count"], 1)
        self.assertEqual(self.moves, [])
        self.assertIn("would move", out)
        self.assertIn("rebalance.mode = report", out)
        self.assertEqual(self.notes, [])

    def test_off_mode_does_nothing(self):
        self.hot_cold()
        self.setcfg(mode="off")
        res, out = self.once()
        self.assertEqual(res["count"], 0)
        self.assertEqual(self.moves, [])

    def test_dry_run_never_moves(self):
        self.hot_cold()
        res, out = self.once(dry=True)
        self.assertEqual(res["count"], 1)
        self.assertEqual(self.moves, [])

    def test_apply_moves_records_notifies_and_asks_for_a_wake_up(self):
        self.hot_cold()
        res, out = self.once()
        self.assertEqual(res, {"count": 1, "mode": "apply"})
        self.assertEqual(len(self.moves), 1)
        name, to, then = self.moves[0]
        self.assertEqual((name, to), ("dev-1", "minimax"))
        self.assertIn("/wake-up aia rebalance moved this session from provider go-a to minimax", then)
        rec = rebalance.read_move("dev-1")
        self.assertEqual((rec["from"], rec["to"], rec["at"]), ("go-a", "minimax", int(NOW)))
        self.assertEqual(len(self.notes), 1)
        self.assertIn("dev-1: move go-a -> minimax", self.notes[0])
        self.assertIn("move go-a -> minimax", self.log("rebalance"))

    def test_a_busy_session_waits_for_the_next_pass(self):
        self.hot_cold()
        self.idle = (False, "работает")
        res, out = self.once()
        self.assertEqual(res["count"], 0)
        self.assertEqual(self.moves, [])
        self.assertIn("the session is busy", out)
        self.assertIsNone(rebalance.read_move("dev-1"))

    def test_a_failed_move_leaves_no_record_and_notifies(self):
        self.hot_cold()
        self.rc = 1
        res, out = self.once()
        self.assertEqual(res["count"], 0)
        self.assertIsNone(rebalance.read_move("dev-1"))
        self.assertEqual(len(self.notes), 1)
        self.assertIn("FAILED", self.notes[0])

    def test_a_moved_session_is_in_cooldown_for_the_next_pass(self):
        self.hot_cold()
        res, _ = self.once()
        self.assertEqual(res["count"], 1)
        self.moves = []
        res, _ = self.once(now=NOW + 3600)                                   # 1 h later: still in the 12 h cooldown
        self.assertEqual(res["count"], 0)
        self.assertEqual(self.moves, [])
        res, _ = self.once(now=NOW + 13 * 3600)
        self.assertEqual(res["count"], 1)
        self.assertEqual(len(self.moves), 1)


class Surface(Base):
    def test_plan_prints_the_pools_and_the_plan(self):
        self.hot_cold()
        ps = self.seams()
        for p in ps:
            p.start()
        try:
            o = io.StringIO()
            with redirect_stdout(o):
                rc = rebalance.ls(self.cfg, False, now=NOW)
        finally:
            for p in ps:
                p.stop()
        self.assertEqual(rc, 0)
        text = o.getvalue()
        self.assertIn("pool go:", text)
        self.assertIn("HOT", text)
        self.assertIn("would move dev-1: go-a -> minimax", text)
        self.assertEqual(self.moves, [])                                    # plan only reads

    def test_the_config_schema_knows_the_section(self):
        self.assertEqual(config.DEFAULTS["rebalance"]["mode"], "report")
        self.assertEqual(config.DEFAULTS["rebalance"]["pools"], {})
        self.assertEqual(config.DEFAULTS["rebalance"]["max_moves"], 1)
        c = rebalance.conf({"rebalance": {"used_max": "x", "cooldown_h": 3, "skip": "no"}})
        self.assertEqual((c["used_max"], c["cooldown_h"], c["skip"]), (85, 3, []))
        self.assertEqual(set(config.DEFAULTS["rebalance"]),
                         {k.split(".", 1)[1] for k in config.SCHEMA if k.startswith("rebalance.")})
        for k, v in config.DEFAULTS["rebalance"].items():
            self.assertIn(k.split(".")[-1], rebalance.DEFAULTS, k)
            self.assertEqual(v, config.DEFAULTS["rebalance"][k])


if __name__ == "__main__":
    unittest.main()
