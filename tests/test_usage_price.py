"""usage spec — priced models (DeepSeek): the price key of a model, the limit-share weights that follow the price ratio,
the peak / off-peak money. Synthetic transcripts only."""

from __future__ import annotations

import datetime as dt
import sqlite3

from test_usage import ans
from test_usage_role import RoleCase, title, turn

from aia import usage

UTC = dt.timezone.utc


def at(day, hour, minute=0, second=0):
    """Epoch of 2026-12-<day> at hour:minute:second UTC (the 14th is a Monday, the 19th a Saturday)."""
    return dt.datetime(2026, 12, day, hour, minute, second, tzinfo=UTC).timestamp()


NOW = at(15, 12)
M = 1_000_000


class Keys(RoleCase):
    def test_longest_prefix_wins_and_the_legacy_name_is_an_alias(self):
        pr = usage.Pricing()
        self.assertEqual(pr.key("deepseek-flash"), "deepseek-flash")
        self.assertEqual(pr.key("deepseek-v4-flash"), "deepseek-flash")     # legacy name, billed as flash
        self.assertEqual(pr.key("deepseek-v4.1-flash"), "deepseek-flash")   # the go subscription's name of it
        self.assertEqual(pr.key("DeepSeek-Flash"), "deepseek-flash")        # the minimax subscription's name of it
        self.assertEqual(pr.key("deepseek-v4-pro"), "deepseek-v4-pro")
        self.assertEqual(pr.key("DeepSeek-V4-Pro-0528"), "deepseek-v4-pro")  # a dated suffix, any case
        cfg = {"usage": {"prices": {"ds": {"hit": 1, "miss": 2, "out": 3}, "ds-big": {"hit": 4, "miss": 5, "out": 6}},
                         "price_aliases": {"ds-big-old": "ds"}}}
        pr = usage.Pricing(cfg)
        self.assertEqual(pr.key("ds-big-1"), "ds-big")
        self.assertEqual(pr.key("ds-small"), "ds")
        self.assertEqual(pr.key("ds-big-old-2"), "ds")                      # the longer alias beats the shorter price key

    def test_a_model_without_a_price_has_no_key(self):
        pr = usage.Pricing()
        for m in ("claude-opus-4-7", "m-1", "", None, "deepseek-chat"):
            self.assertEqual(pr.key(m), "")

    def test_a_bad_price_entry_is_ignored(self):
        pr = usage.Pricing({"usage": {"prices": {"a": {"hit": 1, "miss": 0, "out": 1}, "b": {"hit": "x", "miss": 1, "out": 1},
                                                 "c": {"hit": 0.1, "miss": 1, "out": 2}}}})
        self.assertEqual(sorted(pr.prices), ["c"])


class Weights(RoleCase):
    def test_priced_weights_follow_the_price_ratio(self):
        base = usage.weights()
        pr = usage.Pricing()
        f = pr.weights("deepseek-flash", base)
        self.assertEqual((f["inp"], f["out"], f["cr"]), (1.0, 4.0, 0.006 / 0.30))
        self.assertAlmostEqual(f["cr"], 0.02)
        p = pr.weights("deepseek-v4-pro", base)
        self.assertEqual((p["inp"], p["out"]), (1.0, 3.0))
        self.assertAlmostEqual(p["cr"], 1 / 30, places=6)
        self.assertIs(pr.weights("", base), base)                            # Claude's are untouched

    def test_the_share_of_a_role_uses_each_models_weights(self):
        self.put("s", [title("r"), turn(T(0), "a", model="deepseek-flash", inp=1000, out=1000, cr=10000),
                       turn(T(1), "b", model="claude-x", inp=1000, out=1000, cr=10000)])
        self.update()
        v = self.view_at()
        # flash: 1000 + 1000*4 + 10000*0.02 = 5200; claude: 1000 + 1000*5 + 10000*0.05 = 6500
        self.assertAlmostEqual(v["summary"]["eq"], 5200 + 6500, places=6)
        self.assertEqual(v["summary"]["tokens"]["output"], 2000)

    def test_sessions_and_subagents_weigh_by_model_too(self):
        self.put("s", [title("r"), turn(T(0), "a", model="deepseek-v4-pro", out=300)])
        self.put("s", [turn(T(1), "x", model="deepseek-flash", out=100)], sub="ag")
        self.update()
        v = self.view_at()
        self.assertAlmostEqual(v["sessions"][0]["eq"], 900.0)               # 300 * 3
        self.assertAlmostEqual(v["sessions"][0]["eq_subagents"], 400.0)     # 100 * 4
        self.assertAlmostEqual(v["subagents"][0]["eq"], 400.0)
        self.assertAlmostEqual(v["summary"]["eq_subagents"], 400.0)

    def test_the_report_weights_by_model(self):
        self.put("s", [title("r"), turn(T(0), "a", model="deepseek-flash", out=1000)])
        self.update()
        rep = self.report()
        self.assertEqual(rep["weights"]["out"], 5.0)                         # the Claude weights are still the shown ones
        self.assertEqual(len(rep["roles"]), 1)


def T(n):
    """The n-th minute of Monday 2026-12-14 02:00 UTC (a peak hour)."""
    return at(14, 2) + 60 * n


class Peak(RoleCase):
    def test_the_window_edges_utc(self):
        pr = usage.Pricing()
        for ts, peak in [(at(14, 0, 59, 59), False), (at(14, 1), True), (at(14, 3, 59, 59), True), (at(14, 4), False),
                         (at(14, 5, 59, 59), False), (at(14, 6), True), (at(14, 9, 59, 59), True), (at(14, 10), False),
                         (at(18, 7), True),                                   # Friday
                         (at(19, 2), False), (at(19, 7), False), (at(20, 7), False)]:  # the weekend is off-peak
            self.assertEqual(pr.peak(ts), peak, dt.datetime.fromtimestamp(ts, UTC).isoformat())

    def test_the_money_of_a_peak_and_an_off_peak_answer(self):
        pr = usage.Pricing()
        self.assertAlmostEqual(pr.cost("deepseek-flash", M, 0, 0, ts=at(14, 2)), 0.30)           # miss, peak
        self.assertAlmostEqual(pr.cost("deepseek-flash", M, 0, 0, ts=at(14, 4)), 0.15)           # miss, off-peak
        self.assertAlmostEqual(pr.cost("deepseek-flash", 0, M, M, ts=at(14, 2)), 1.20 + 0.006)   # out + hit
        self.assertAlmostEqual(pr.cost("deepseek-v4-pro", M, M, M, ts=at(19, 2)), (1.32 + 3.96 + 0.044) / 2)

    def test_role_view_money_per_bucket_in_summary_daily_sessions_series(self):
        self.put("s", [title("r"), turn(at(14, 3, 59), "a", model="deepseek-flash", inp=M),   # peak
                       turn(at(14, 4, 1), "b", model="deepseek-flash", inp=M)])              # off-peak, the next quarter-hour
        self.put("s", [turn(at(14, 5), "x", model="deepseek-v4-pro", out=M)], sub="ag")        # a sub-agent, off-peak
        self.update()
        v = self.view_at(days=3)
        self.assertAlmostEqual(v["summary"]["cost_usd"], 0.30 + 0.15)
        self.assertAlmostEqual(v["summary"]["cost_usd_subagents"], 1.98)
        day = {d["day"]: d for d in v["daily"]}["2026-12-14"]
        self.assertAlmostEqual(day["cost_usd"], 0.45)
        self.assertAlmostEqual(day["cost_usd_subagents"], 1.98)
        self.assertAlmostEqual(v["sessions"][0]["cost_usd"], 0.45)
        self.assertAlmostEqual(v["sessions"][0]["cost_usd_subagents"], 1.98)
        self.assertAlmostEqual(v["subagents"][0]["cost_usd"], 1.98)
        hours = {x["t"]: x for x in v["series"]}
        self.assertAlmostEqual(hours[int(at(14, 3))]["cost_usd"], 0.30)
        self.assertAlmostEqual(hours[int(at(14, 4))]["cost_usd"], 0.15)

    def test_claude_and_unpriced_models_have_no_money_key(self):
        self.put("s", [title("r"), turn(at(14, 3), "a", model="claude-opus", inp=M, out=M), turn(at(14, 3, 5), "b", model="deepseek-chat", out=M)])
        self.update()
        v = self.view_at()
        self.assertNotIn("cost_usd", v["summary"])
        self.assertNotIn("cost_usd_subagents", v["summary"])
        for part in (v["daily"], v["sessions"], v["series"], v["subagents"]):
            for item in part:
                self.assertNotIn("cost_usd", item)
                self.assertNotIn("cost_usd_subagents", item)

    def test_a_mixed_role_prices_only_the_priced_answers(self):
        self.put("s", [title("r"), turn(at(14, 2), "a", model="deepseek-flash", out=M), turn(at(14, 2, 5), "b", model="claude-x", out=M)])
        self.update()
        v = self.view_at()
        self.assertAlmostEqual(v["summary"]["cost_usd"], 1.20)

    def test_cost_between_covers_every_role(self):
        self.put("s1", [title("r1"), turn(at(14, 2), "a", model="deepseek-flash", out=M)])
        self.put("s2", [title("r2"), turn(at(14, 2, 30), "b", model="deepseek-v4-flash", out=M), turn(at(14, 2, 40), "c", model="claude-x", out=M)])
        self.update()
        con = sqlite3.connect(usage.db_path())
        try:
            self.assertAlmostEqual(usage.cost_between(con, at(14, 0), at(14, 12)), 2.40)
            self.assertIsNone(usage.cost_between(con, at(15, 0), at(15, 12)))
        finally:
            con.close()

    def view_at(self, name="r", days=14, **kw):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.role_view(con, name, days, tz=UTC, tz_spec="UTC", now=NOW, **kw)
        finally:
            con.close()


Weights.view_at = Peak.view_at
