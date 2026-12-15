"""usage spec — the spend of a role by model: by_model and series_by_model next to the existing keys. Synthetic transcripts only."""

from __future__ import annotations

import sqlite3

from test_usage_price import M, NOW, UTC, T, at
from test_usage_role import RoleCase, title, turn

from aia import usage


class ByModel(RoleCase):
    def view_at(self, name="r", days=14, **kw):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.role_view(con, name, days, tz=UTC, tz_spec="UTC", now=NOW, **kw)
        finally:
            con.close()

    def mixed(self):
        self.put("s", [title("r"), turn(T(0), "a", model="deepseek-flash", inp=1000, out=1000, cr=10000),
                       turn(T(1), "b", model="claude-x", inp=1000, out=1000, cr=10000),
                       turn(at(14, 9), "c", model="claude-x", out=500),
                       turn(at(14, 4, 30), "d", model="deepseek-flash", out=200)])
        self.put("s", [turn(T(2), "x", model="deepseek-flash", out=999)], sub="ag")     # a sub-agent: not in the parent's figures
        self.update()

    def test_the_sums_equal_the_summary(self):
        self.mixed()
        v = self.view_at(days=3)
        bm = {m["model"]: m for m in v["by_model"]}
        self.assertEqual(sum(m["requests"] for m in bm.values()), v["summary"]["requests"])
        for k in v["summary"]["tokens"]:
            self.assertEqual(sum(m["tokens"][k] for m in bm.values()), v["summary"]["tokens"][k])
        self.assertAlmostEqual(sum(m["eq"] for m in bm.values()), v["summary"]["eq"])
        self.assertAlmostEqual(sum(m["cost_usd"] for m in bm.values() if "cost_usd" in m), v["summary"]["cost_usd"])
        self.assertEqual([m["eq"] for m in v["by_model"]], sorted((m["eq"] for m in v["by_model"]), reverse=True))

    def test_the_buckets_agree_with_the_series(self):
        self.mixed()
        for days in (3, 14):
            v = self.view_at(days=days)
            self.assertEqual([x["t"] for x in v["series_by_model"]], [x["t"] for x in v["series"]])
            self.assertAlmostEqual(sum(c["eq"] for x in v["series_by_model"] for c in x["models"].values()), v["summary"]["eq"])
            for x in v["series_by_model"]:
                self.assertEqual(x["t"] % (3600 if days <= 3 else 21600), 0)
            usd = [c["cost_usd"] for x in v["series_by_model"] for c in x["models"].values() if "cost_usd" in c]
            self.assertAlmostEqual(sum(usd), v["summary"]["cost_usd"])
            ser = {x["t"]: x.get("cost_usd") for x in v["series"]}
            for x in v["series_by_model"]:
                got = sum(c.get("cost_usd", 0) for c in x["models"].values())
                self.assertAlmostEqual(got, ser[x["t"]] or 0)

    def test_the_priced_model_has_money_and_the_others_do_not_and_claude_is_unchanged(self):
        self.mixed()
        v = self.view_at(days=3)
        bm = {m["model"]: m for m in v["by_model"]}
        self.assertNotIn("cost_usd", bm["claude-x"])
        self.assertIn("cost_usd", bm["deepseek-flash"])
        self.assertAlmostEqual(bm["claude-x"]["eq"], 1000 + 5000 + 500 + 5 * 500)      # Claude weights: 6500 + 2500
        self.assertAlmostEqual(bm["deepseek-flash"]["eq"], 5200 + 4 * 200)
        self.assertEqual(bm["deepseek-flash"]["tokens"]["output"], 1200)

    def test_an_unpriced_model_never_gets_money(self):
        self.put("s", [title("r"), turn(T(0), "a", model="deepseek-chat", out=M)])
        self.update()
        v = self.view_at()
        self.assertEqual(len(v["by_model"]), 1)
        self.assertNotIn("cost_usd", v["by_model"][0])
        self.assertNotIn("cost_usd", v["series_by_model"][0]["models"]["deepseek-chat"])

    def test_the_top_eight_stay_and_the_rest_is_other(self):
        self.put("s", [title("r")] + [turn(T(i), "t%d" % i, model="mod-%d" % i, out=100 * (i + 1)) for i in range(11)])
        self.update()
        v = self.view_at(days=3)
        names = [m["model"] for m in v["by_model"]]
        self.assertEqual(len(names), 9)
        self.assertEqual(names[:8], ["mod-%d" % i for i in range(10, 2, -1)])      # by spend, largest first
        self.assertEqual(names[8], "other")
        other = v["by_model"][8]
        self.assertEqual(other["requests"], 3)
        self.assertEqual(other["tokens"]["output"], 100 + 200 + 300)
        self.assertEqual(v["by_model"][0]["tokens"]["output"], 1100)
        keys = {k for x in v["series_by_model"] for k in x["models"]}
        self.assertEqual(keys, set(names))
        self.assertAlmostEqual(sum(m["eq"] for m in v["by_model"]), v["summary"]["eq"])
        self.assertAlmostEqual(sum(c["eq"] for x in v["series_by_model"] for c in x["models"].values()), v["summary"]["eq"])

    def test_all_roles_together(self):
        self.put("s", [title("r"), turn(T(0), "a", model="claude-x", out=100)])
        self.put("t", [title("q"), turn(T(1), "b", model="claude-x", out=300), turn(T(2), "c", model="deepseek-flash", out=10)])
        self.update()
        con = sqlite3.connect(usage.db_path())
        try:
            v = usage.models_view(con, 3, now=NOW)
        finally:
            con.close()
        bm = {m["model"]: m for m in v["by_model"]}
        self.assertEqual(bm["claude-x"]["tokens"]["output"], 400)
        self.assertEqual(bm["claude-x"]["requests"], 2)
        self.assertEqual(bm["deepseek-flash"]["requests"], 1)
        self.assertEqual(v["days"], 3)
