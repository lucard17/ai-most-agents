"""usage spec — per-subscription detail (`provider_view`), priced models compared by subscription (`compare_view`), the
model-name provider pin (`usage.model_providers`) and the CLI of both. Synthetic transcripts only; no real data."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import sqlite3
from contextlib import redirect_stderr, redirect_stdout

from test_usage import NOW, T0
from test_usage_provider import ProviderCase
from test_usage_role import title, turn

from aia import cli, usage

UTC = dt.timezone.utc
DAY = 86400
M = 1_000_000


def _hour(t):
    return int(t) - int(t) % 3600


def peak_ts(near=NOW, pr=None):
    """The nearest hour at or before `near` inside the peak rule (a weekday UTC [6, 10))."""
    pr = pr or usage.Pricing()
    t = _hour(near)
    for _ in range(24 * 14):
        if t <= near and pr.peak(t):
            return t
        t -= 3600
    raise AssertionError("no peak hour found")


def off_ts(same_day_as, pr=None):
    """An off-peak hour of the UTC day of `same_day_as`."""
    pr = pr or usage.Pricing()
    day0 = int(same_day_as) // DAY * DAY
    for t in range(day0, day0 + DAY, 3600):
        if not pr.peak(t) and t <= NOW:
            return t
    raise AssertionError("no off-peak hour on that day")


MP = {"deepseek-v4.1-flash": "go", "DeepSeek-Flash": "minimax", "deepseek-flash": "deepseek"}


class Views(ProviderCase):
    def views_cfg(self, model_providers=None, extra=None):
        data = {"providers": {"claude": "claude", "minimax": "claude-minimax", "go": "claude-go",
                              "deepseek": "claude-deepseek"},
                "usage": {"model_providers": MP if model_providers is None else model_providers}}
        data.update(extra or {})
        self.providers_cfg(data)

    def view(self, alias, days=14, **kw):
        now = kw.pop("now", NOW)
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.provider_view(con, alias, days, now=now, **kw)
        finally:
            con.close()

    def compare(self, days=14, **kw):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.compare_view(con, days, now=NOW, **kw)
        finally:
            con.close()

    def event(self, sid, ts, mid, model="m-1", **kw):
        self.put(sid, [turn(ts, mid, model=model, **kw)])


class Attribution(Views):
    def test_model_providers_pin_the_subscription_over_the_recipe(self):
        self.views_cfg()
        self.recipe("devops", "s1", "claude-minimax")             # the recipe says minimax
        self.put("s1", [title("devops"), turn(T0, "m1", model="deepseek-v4.1-flash", inp=10, out=2)])
        self.recipe("other", "s2", "claude-minimax")
        self.put("s2", [title("other"), turn(T0, "m2", model="DeepSeek-Flash", inp=10, out=2)])
        self.recipe("official", "s3", "claude-minimax")
        self.put("s3", [title("official"), turn(T0, "m3", model="deepseek-flash", inp=10, out=2)])
        self.recipe("unmapped", "s4", "claude-minimax")
        self.put("s4", [title("unmapped"), turn(T0, "m4", model="claude-x", inp=10, out=2)])
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events ORDER BY mid"),
                         [("m1", "go", "go"), ("m2", "minimax", "minimax"), ("m3", "deepseek", "deepseek"),
                          ("m4", "minimax", "minimax")])

    def test_the_pin_outlives_a_later_recipe_change_and_update(self):
        self.views_cfg()
        self.recipe("devops", "s1", "claude-go")
        self.put("s1", [title("devops"), turn(T0, "m1", model="deepseek-v4.1-flash", out=2)])
        self.update()
        self.recipe("devops", "s1", "claude-deepseek")             # rewritten: the recipe now names another launcher
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("go", "go")])

    def test_without_the_map_the_recipe_decides_as_before(self):
        self.views_cfg(model_providers={})
        self.recipe("devops", "s1", "claude-minimax")
        self.put("s1", [title("devops"), turn(T0, "m1", model="deepseek-v4.1-flash", out=2)])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax", "minimax")])

    def test_mcode_journal_events_follow_the_model_provider_map(self):
        journal = os.path.join(os.environ["AIA_DATA_DIR"], "mcode.jsonl")
        self.views_cfg(MP, {"usage": {"model_providers": MP, "mcode_journal": journal}})
        recs = [{"at": T0, "role": "r1", "model": "DeepSeek-Flash", "session": "mvs_1", "message": "j1",
                 "fresh": 10, "cached": 100, "cache_write": 0, "out": 5},
                {"at": T0 + 10, "role": "r1", "model": "deepseek-flash", "session": "mvs_1", "message": "j2",
                 "fresh": 10, "cached": 100, "cache_write": 0, "out": 5}]
        os.makedirs(os.path.dirname(journal), exist_ok=True)
        with open(journal, "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events ORDER BY mid"),
                         [("mcode:j1", "minimax", "minimax"), ("mcode:j2", "deepseek", "deepseek")])


class ProviderView(Views):
    def setUp(self):
        super().setUp()
        self.views_cfg()
        self.P = peak_ts()
        self.O = off_ts(self.P)
        self.recipe("a", "s1", "claude-go")
        # price of deepseek-flash (peak): hit 0.006, miss 0.30, out 1.20 per 1M; off-peak x0.5
        self.put("s1", [title("a"),
                        turn(self.P, "m1", model="deepseek-v4.1-flash", inp=M, out=100_000),
                        turn(self.O, "m2", model="deepseek-v4.1-flash", inp=M, out=100_000),
                        turn(self.O + 20, "m4", model="claude-x", out=10)])
        self.put("s1", [turn(self.O + 5, "x1", model="deepseek-v4.1-flash", inp=M, out=100_000)], sub="ag")
        self.put("s1", [turn(self.O - DAY, "m5", model="deepseek-v4.1-flash", out=1_000)])
        self.update()

    def test_totals_models_days_and_the_peak_split(self):
        v = self.view("go")
        self.assertEqual((v["provider"], v["family"], v["days"]), ("go", "go", 14))
        self.assertEqual((v["requests"], v["subagent_requests"], v["sessions"]), (4, 1, 1))
        self.assertEqual(v["tokens"]["input"], 2 * M)
        self.assertEqual(v["subagent_tokens"]["input"], M)
        self.assertEqual((v["peak_requests"], v["offpeak_requests"]), (1, 3))
        self.assertEqual((v["peak_subagent_requests"], v["offpeak_subagent_requests"]), (0, 1))
        # m1 peak: 1M*0.30 + 100k*1.20 = 0.42; m2 & x1 & m5 off-peak at half price
        self.assertAlmostEqual(v["peak_cost_usd"], 0.42, places=9)
        self.assertAlmostEqual(v["offpeak_cost_usd"], (0.30 + 0.12) / 2 + (0.30 + 0.12) / 2 + 1000 * 1.20 / 1e6 / 2, places=9)
        self.assertAlmostEqual(v["cost_usd"], v["peak_cost_usd"] + v["offpeak_cost_usd"], places=9)
        self.assertTrue(0 < v["share_pct"] <= 100)
        models = {m["model"]: m for m in v["models"]}
        self.assertEqual(set(models), {"deepseek-v4.1-flash", "claude-x"})
        self.assertEqual((models["deepseek-v4.1-flash"]["requests"], models["deepseek-v4.1-flash"]["subagent_requests"]),
                         (3, 1))
        self.assertNotIn("cost_usd", models["claude-x"])
        days = v["by_day"]
        self.assertEqual(len(days), 2)
        self.assertLess(days[0]["day"], days[1]["day"])
        self.assertEqual(days[0]["day"] % DAY, 0)
        self.assertEqual([d["requests"] for d in days], [1, 3])     # m5 on the earlier day; the rest on the same day
        self.assertEqual([d["subagent_requests"] for d in days], [0, 1])

    def test_the_output_part_of_each_money_row_is_the_price_of_output_tokens_only(self):
        v = self.view("go")
        peak_out = 100_000 * 1.20 / 1e6
        off_out = 100_000 * 1.20 / 1e6 / 2
        expected = peak_out + off_out + off_out + 1000 * 1.20 / 1e6 / 2     # m1 peak; m2, x1 sub, m5 off-peak
        self.assertAlmostEqual(v["output_cost_usd"], expected, places=9)
        models = {m["model"]: m for m in v["models"]}
        self.assertAlmostEqual(models["deepseek-v4.1-flash"]["output_cost_usd"], expected, places=9)
        self.assertNotIn("output_cost_usd", models["claude-x"])
        self.assertAlmostEqual(sum(d["output_cost_usd"] for d in v["by_day"]), expected, places=9)
        provs = {p["provider"]: p for p in self.providers(now=NOW)["providers"]}
        self.assertAlmostEqual(provs["go"]["output_cost_usd"], expected, places=9)

    def test_only_the_period_is_counted(self):
        # a moment one day after the last event: the 1-day period holds nothing (independent of the wall clock, whose
        # peak/off-peak placement would otherwise decide whether the fixtures land inside the last 24 hours)
        late = max(self.P, self.O + 20) + DAY + 60
        v = self.view("go", days=1, now=late)
        self.assertEqual(v["requests"], 0)
        self.assertNotIn("cost_usd", v)
        self.assertEqual((v["models"], v["by_day"]), ([], []))

    def test_an_unknown_provider_is_an_empty_view(self):
        v = self.view("nope")
        self.assertEqual((v["provider"], v["family"], v["requests"], v["sessions"]), ("nope", "(unknown)", 0, 0))
        self.assertEqual((v["models"], v["by_day"]), ([], []))
        self.assertNotIn("cost_usd", v)


class CompareView(Views):
    def setUp(self):
        super().setUp()
        self.views_cfg()
        self.P = peak_ts()
        self.O = off_ts(self.P)
        self.recipe("a", "s1", "claude-go")
        self.put("s1", [title("a"), turn(self.P, "m1", model="deepseek-v4.1-flash", inp=M, out=100_000),
                        turn(self.O, "m2", model="deepseek-v4.1-flash", inp=M, out=100_000)])
        self.put("s1", [turn(self.O + 5, "x1", model="deepseek-v4.1-flash", inp=M, out=50_000)], sub="ag")
        self.recipe("b", "s2", "claude-minimax")
        self.put("s2", [title("b"), turn(self.O + 10, "m3", model="DeepSeek-Flash", inp=2 * M, out=200_000)])
        self.recipe("c", "s3", "claude-deepseek")
        self.put("s3", [title("c"), turn(self.O + 20, "m4", model="deepseek-flash", inp=M, out=100_000),
                        turn(self.O + 30, "m5", model="claude-x", out=10)])     # unpriced: not in the comparison
        self.update()

    def test_rows_per_provider_and_model_with_peak_and_off_peak(self):
        rep = self.compare()
        provs = {p["provider"]: p for p in rep["providers"]}
        self.assertEqual(set(provs), {"go", "minimax", "deepseek"})
        go = provs["go"]
        self.assertEqual((go["family"], go["requests"], go["subagent_requests"]), ("go", 2, 1))
        self.assertEqual([m["model"] for m in go["models"]], ["deepseek-v4.1-flash"])
        self.assertEqual((go["peak"]["requests"], go["offpeak"]["requests"]), (1, 1))
        self.assertEqual((go["peak"]["subagent_requests"], go["offpeak"]["subagent_requests"]), (0, 1))
        # peak: (1M*0.30 + 0.1M*1.20) = 0.42; off: same model m2 half + sub x1 half
        self.assertAlmostEqual(go["peak"]["cost_usd"], 0.42, places=9)
        self.assertAlmostEqual(go["offpeak"]["cost_usd"], 0.21 + (0.30 + 0.06) / 2, places=9)
        self.assertAlmostEqual(go["cost_usd"], go["peak"]["cost_usd"] + go["offpeak"]["cost_usd"], places=9)
        self.assertAlmostEqual(go["cost_per_request"], go["cost_usd"] / 3)
        toks = sum(go["tokens"].values())
        self.assertEqual(toks, 3 * M + 250_000)
        self.assertAlmostEqual(go["cost_per_1k_tokens"], go["cost_usd"] / toks * 1000)
        self.assertAlmostEqual(go["output_per_request"], 250_000 / 3)
        self.assertEqual(go["models"][0]["tokens"]["output"], 250_000)
        self.assertEqual(set(provs["minimax"]["models"][0]["tokens"]), {"input", "output", "cache_write_1h",
                                                                         "cache_write_5m", "cache_read"})
        self.assertEqual(provs["deepseek"]["models"][0]["model"], "deepseek-flash")
        self.assertAlmostEqual(rep["total"]["cost_usd"], sum(p["cost_usd"] for p in rep["providers"]), places=9)
        self.assertEqual(rep["total"]["requests"], 4)
        self.assertEqual(rep["total"]["subagent_requests"], 1)

    def test_providers_are_ordered_by_money_and_the_period_is_respected(self):
        rep = self.compare()
        costs = [p["cost_usd"] for p in rep["providers"]]
        self.assertEqual(costs, sorted(costs, reverse=True))
        empty = self.compare(days=1) if self.P < NOW - DAY and self.O < NOW - DAY else None
        if empty is not None:
            self.assertEqual((empty["providers"], empty["total"]["requests"]), ([], 0))

    def test_an_empty_database_gives_an_empty_comparison(self):
        con = sqlite3.connect(usage.db_path())
        try:
            con.execute("DELETE FROM events")
            con.commit()
            rep = usage.compare_view(con, 14, now=NOW)
        finally:
            con.close()
        self.assertEqual((rep["providers"], rep["total"]["requests"], rep["total"]["cost_usd"]), ([], 0, 0.0))


class Cli(Views):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_provider_and_compare_json_and_text(self):
        self.views_cfg()
        self.recipe("a", "s1", "claude-go")
        self.put("s1", [title("a"), turn(T0, "m1", model="deepseek-v4.1-flash", inp=M, out=100_000)])
        self.assertEqual(self.run_cli("usage", "update")[0], 0)
        code, out, _ = self.run_cli("usage", "provider", "go", "--json", "--days", "7")
        self.assertEqual(code, 0)
        rep = json.loads(out)
        self.assertEqual((rep["provider"], rep["days"], rep["requests"]), ("go", 7, 1))
        self.assertIn("cost_usd", rep)
        code, out, _ = self.run_cli("usage", "provider", "go")
        self.assertEqual(code, 0)
        self.assertIn("provider go", out)
        self.assertIn("deepseek-v4.1-flash", out)
        self.assertIn("day (UTC)", out)
        code, out, _ = self.run_cli("usage", "compare", "--json")
        self.assertEqual(code, 0)
        rep = json.loads(out)
        self.assertEqual(rep["providers"][0]["provider"], "go")
        self.assertEqual(rep["providers"][0]["models"][0]["model"], "deepseek-v4.1-flash")
        code, out, _ = self.run_cli("usage", "compare")
        self.assertEqual(code, 0)
        self.assertIn("priced models by subscription", out)
        self.assertIn("total:", out)

    def test_anchor_cuts_by_default_and_all_shows_everything(self):
        self.views_cfg()
        self.recipe("a", "s1", "claude-go")
        self.put("s1", [title("a"), turn(T0, "m1", model="deepseek-v4.1-flash", inp=M, out=100_000)])
        self.assertEqual(self.run_cli("usage", "update")[0], 0)
        self.config({"limits": {"providers": {"go": {"source": "go", "anchor": "2030-01-01T00:00:00Z"}}}}, user=True)
        code, out, _ = self.run_cli("usage", "compare", "--json")
        self.assertEqual((code, json.loads(out)["providers"]), (0, []))
        code, out, _ = self.run_cli("usage", "compare", "--json", "--all")
        self.assertEqual((code, json.loads(out)["providers"][0]["provider"]), (0, "go"))
        code, out, _ = self.run_cli("usage", "provider", "go", "--json")
        self.assertEqual((code, json.loads(out)["requests"]), (0, 0))
        code, out, _ = self.run_cli("usage", "provider", "go", "--json", "--all")
        self.assertEqual((code, json.loads(out)["requests"]), (0, 1))

    def test_bad_arguments_exit_2_and_no_database_exits_1(self):
        self.assertEqual(self.run_cli("usage", "provider")[0], 2)
        self.assertEqual(self.run_cli("usage", "provider", "go", "--days", "x")[0], 2)
        self.assertEqual(self.run_cli("usage", "compare", "--nope")[0], 2)
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(usage.db_path() + suffix)
            except OSError:
                pass
        self.assertEqual(self.run_cli("usage", "provider", "go")[0], 1)
        self.assertEqual(self.run_cli("usage", "compare")[0], 1)


if __name__ == "__main__":
    import unittest
    unittest.main()


class AnchorView(Views):
    """The subscription anchor date cuts the events before it from a provider's view and from the comparison."""

    def setUp(self):
        super().setUp()
        self.views_cfg()
        self.t_a = _hour(NOW) - 2 * DAY
        self.anchor = self.t_a + 3600
        self.t_b = self.anchor + 300
        self.recipe("a", "s1", "claude-go")
        self.put("s1", [title("a"), turn(self.t_a, "m1", model="deepseek-v4.1-flash", inp=M, out=10_000),
                        turn(self.t_b, "m2", model="deepseek-v4.1-flash", inp=M, out=20_000)])
        self.update()

    def test_provider_view_cuts_before_the_anchor(self):
        both = self.view("go")
        self.assertEqual(both["requests"], 2)
        cut = self.view("go", anchor=self.anchor)
        self.assertEqual(cut["requests"], 1)
        self.assertEqual(cut["anchor"], int(self.anchor))
        self.assertEqual(cut["since"], int(self.anchor))
        self.assertEqual(cut["tokens"]["output"], 20_000)

    def test_compare_cuts_before_the_anchor(self):
        full = self.compare()
        self.assertEqual(full["providers"][0]["requests"], 2)
        cut = self.compare(anchors={"go": self.anchor})
        self.assertEqual(cut["providers"][0]["requests"], 1)
        self.assertEqual(cut["anchors"], {"go": int(self.anchor)})
        self.assertEqual(cut["providers"][0]["tokens"]["output"], 20_000)
