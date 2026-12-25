"""usage spec — provider (subscription alias) and family of events, the mcode usage journal, `aia usage providers`.
Synthetic transcripts, recipes and journals only; no real data."""

from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import sqlite3
import unittest
from contextlib import redirect_stderr, redirect_stdout
from test_usage import NOW, T0, Usage, ans, line
from test_usage_role import V1, make_database, title, turn

from aia import cli, limits, usage

HOUR, DAY = 3600, 86400
T1 = T0 + 400

V2 = """
CREATE TABLE files(path TEXT PRIMARY KEY, sid TEXT, side INTEGER, size INTEGER, mtime REAL,
  offset INTEGER, head_len INTEGER, head_hash TEXT, prev_ts REAL, pending TEXT, title TEXT, atitle TEXT);
CREATE TABLE events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL,
  waker TEXT, inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER, model TEXT);
CREATE INDEX ev_file ON events(file);
CREATE INDEX ev_ts ON events(ts);
CREATE TABLE toolcalls(tid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, name TEXT);
CREATE TABLE compacts(cid TEXT PRIMARY KEY, file TEXT, sid TEXT, ts REAL, how TEXT, pre INTEGER, post INTEGER);
"""


class ProviderCase(Usage):
    def providers_cfg(self, config: dict | None = None):
        data = {"providers": {"claude": "claude", "minimax": "claude-minimax", "minimax-b": "claude-minimax-b",
                              "deepseek": "claude-deepseek"},
                "minimax": {"window": 400000}, "minimax-b": {"preset": "minimax"}, "deepseek": {"window": 400000}}
        data.update(config or {})
        self.config(data, user=True)

    def recipe(self, name, sid, launcher=None, **kw):
        d = os.path.join(os.environ["AIA_DATA_DIR"], "recipes")
        os.makedirs(d, exist_ok=True)
        rec = {"version": 1, "name": name, "session_id": sid, **kw}
        if launcher:
            rec["launcher"] = launcher
        with open(os.path.join(d, name + ".json"), "w") as f:
            json.dump(rec, f)

    def providers(self, days=14, **kw):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.providers_view(con, days, **kw)
        finally:
            con.close()

    def rows(self, sql):
        con = sqlite3.connect(usage.db_path())
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()


class Attribution(ProviderCase):
    def test_the_recipe_launcher_names_the_provider_and_family(self):
        self.providers_cfg()
        self.recipe("alpha", "s1", "claude-minimax")
        self.put("s1", [title("alpha"), ans(T0, "m1", inp=10, out=2)])
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events"), [("m1", "minimax", "minimax")])

    def test_a_preset_subscription_is_its_own_provider_of_the_family(self):
        self.providers_cfg()
        self.recipe("beta", "s2", "claude-minimax-b")
        self.put("s2", [title("beta"), ans(T0, "m1")])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax-b", "minimax")])

    def test_a_plain_claude_recipe_is_claude(self):
        self.providers_cfg()
        self.recipe("plain", "s1")
        self.put("s1", [title("plain"), ans(T0, "m1")])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("claude", "claude")])

    def test_no_recipe_and_an_unknown_launcher_stay_unknown(self):
        self.providers_cfg()
        self.put("s1", [title("no-recipe"), ans(T0, "m1")])
        self.recipe("mystery", "s2", launcher_unknown=True, provider_vars=["FOO_API_KEY"])
        self.put("s2", [title("mystery"), ans(T0, "m2")])
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events ORDER BY mid"),
                         [("m1", None, None), ("m2", None, None)])
        rep = self.providers()
        self.assertEqual([(p["provider"], p["family"]) for p in rep["providers"]], [("(unknown)", "(unknown)")])

    def test_an_adhoc_run_in_a_provider_folder_belongs_to_that_provider(self):
        self.providers_cfg()                                              # no recipe: an ad-hoc `claude-minimax -p …` run
        os.environ.pop("AIA_PROJECTS", None)
        pdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "minimax", "claude")
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([self.tmp, pdir])
        p = os.path.join(pdir, "projects", "SECRET-DIR", "s9.jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(line(ans(T0, "m9", inp=10, out=2)))
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events"), [("m9", "minimax", "minimax")])

    def test_the_recipe_is_matched_by_the_session_name_when_the_id_differs(self):
        self.providers_cfg()
        self.recipe("gamma", "another-session", "claude-minimax")
        self.put("s1", [title("gamma"), ans(T0, "m1")])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax", "minimax")])

    def test_subagents_follow_the_parent_session(self):
        self.providers_cfg()
        self.recipe("alpha", "s1", "claude-minimax")
        self.put("s1", [title("alpha"), ans(T0, "m1")])
        self.put("s1", [ans(T0 + 5, "x1", out=99)], sub="ag")
        self.update()
        self.assertEqual(self.rows("SELECT mid,side,provider,family FROM events ORDER BY mid"),
                         [("m1", 0, "minimax", "minimax"), ("x1", 1, "minimax", "minimax")])

    def test_a_recipe_appearing_later_fills_earlier_events_but_never_rewrites_them(self):
        self.providers_cfg()
        self.put("s1", [title("alpha"), ans(T0, "m1")])
        self.update()
        self.assertEqual(self.rows("SELECT provider FROM events"), [(None,)])
        self.recipe("alpha", "s1", "claude-minimax")
        self.update()                                     # the transcript is unchanged: the missing field is filled
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax", "minimax")])
        self.recipe("alpha", "s1", "claude-deepseek")     # a later change of the recipe does not rewrite history
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax", "minimax")])

    def test_a_launcher_no_provider_names_derives_its_family_like_limits(self):
        self.providers_cfg({"providers": {"claude": "claude"}, "custom": {"preset": "minimax"}})
        self.recipe("alpha", "s1", "claude-custom")
        self.put("s1", [title("alpha"), ans(T0, "m1")])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("custom", "minimax")])

    def test_a_second_subscription_of_the_same_family_stays_itself(self):
        self.providers_cfg({"providers": {"go": "claude-go", "go-b": "claude-go-b", "minimax": "claude-minimax"},
                            "go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "deepseek-v4.1-flash"},
                            "go-b": {"preset": "go"},
                            "usage": {"model_providers": {"deepseek-v4.1-flash": "go"}}})
        self.recipe("alpha", "s1", "claude-go-b")
        self.put("s1", [title("alpha"), turn(T0, "m1", model="deepseek-v4.1-flash")])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("go-b", "go")])

    def test_an_old_event_of_another_family_on_the_go_model_moves_to_go(self):
        self.providers_cfg({"providers": {"go": "claude-go", "minimax": "claude-minimax"},
                            "go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "deepseek-v4.1-flash"},
                            "usage": {"model_providers": {"deepseek-v4.1-flash": "go"}}})
        self.recipe("alpha", "s1", "claude-go")
        self.put("s1", [title("alpha"), turn(T0, "m1", model="deepseek-v4.1-flash")])
        self.recipe("beta", "s2", "claude-minimax")
        self.put("s2", [title("beta"), turn(T0, "m2", model="deepseek-v4.1-flash")])
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events ORDER BY mid"),
                         [("m1", "go", "go"), ("m2", "go", "go")])

    GOCFG = {"providers": {"go": "claude-go", "go-a": "claude-go-a", "go-b": "claude-go-b"},
             "go": {"base_url": "https://x.invalid/go"}, "go-a": {"preset": "go"}, "go-b": {"preset": "go"}}

    def go_cfg(self, mp):
        self.providers_cfg({**self.GOCFG, "usage": {"model_providers": mp}})

    def test_an_event_with_a_stored_alias_family_keeps_its_launcher_provider_not_the_model_pin(self):
        self.go_cfg({"deepseek-v4.1-flash": "go-a"})
        self.recipe("alpha", "s1", "claude-go-b")
        self.put("s1", [title("alpha"), turn(T0, "m1", model="deepseek-v4.1-flash")])
        self.update()
        con = sqlite3.connect(usage.db_path())
        con.execute("UPDATE events SET provider='go-b', family='go-b'")     # a historic row: family holds the alias
        con.commit()
        con.close()
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("go-b", "go")])

    def test_a_family_value_of_the_model_map_gives_the_family_and_no_alias(self):
        self.go_cfg({"deepseek-v4.1-flash": "family:go"})
        self.put("s1", [title("alpha"), turn(T0, "m1", model="deepseek-v4.1-flash")])    # no recipe
        self.recipe("beta", "s2", "claude-go-b")
        self.put("s2", [title("beta"), turn(T0, "m2", model="deepseek-v4.1-flash")])
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events ORDER BY mid"),
                         [("m1", None, "go"), ("m2", "go-b", "go")])

    def test_map_family_reads_a_family_value_and_an_alias(self):
        self.go_cfg({"deepseek-v4.1-flash": "family:go"})
        from aia import config
        self.assertEqual(usage.map_family(config.load(), "family:go"), "go")
        self.assertEqual(usage.map_family(config.load(), "go-b"), "go")

    def test_update_repairs_the_family_of_stored_rows_once_with_a_backup(self):
        self.go_cfg({})
        self.recipe("alpha", "s1", "claude-go-b")
        self.put("s1", [title("alpha"), ans(T0, "m1"), ans(T0 + 5, "m2")])
        self.update()
        con = sqlite3.connect(usage.db_path())
        con.execute("UPDATE events SET provider='go-b', family='go-b'")
        con.commit()
        con.close()
        stats = self.update()
        self.assertEqual(stats["repaired"], 2)
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("go-b", "go")] * 2)
        baks = [f for f in os.listdir(os.path.dirname(usage.db_path())) if ".bak-" in f]
        self.assertEqual(len(baks), 1)
        self.assertEqual(self.update()["repaired"], 0)                      # idempotent: nothing left, no new backup
        self.assertEqual(len([f for f in os.listdir(os.path.dirname(usage.db_path())) if ".bak-" in f]), 1)

    def test_update_repairs_any_stored_family_that_disagrees_with_the_rule(self):
        self.go_cfg({})
        self.recipe("alpha", "s1", "claude-go-b")
        self.put("s1", [title("alpha"), ans(T0, "m1"), ans(T0 + 5, "m2")])
        self.update()
        con = sqlite3.connect(usage.db_path())
        con.execute("UPDATE events SET provider='go-b', family='gob-old' WHERE mid='m1'")
        con.execute("UPDATE events SET provider='l17x-ops', family='l17x-ops' WHERE mid='m2'")
        con.commit()
        con.close()
        from aia import config
        cfg = config.load()
        cfg["protected_launcher_prefixes"] = ["claude-l17x-"]
        con = sqlite3.connect(usage.db_path())
        self.assertEqual(usage.repair_families(con, cfg), 2)
        con.commit()
        con.close()
        self.assertEqual(sorted(self.rows("SELECT provider,family FROM events")),
                         [("go-b", "go"), ("l17x-ops", "claude")])

    def test_transcripts_of_every_provider_config_dir_are_scanned(self):
        self.providers_cfg()
        os.environ.pop("AIA_PROJECTS", None)
        main = os.path.join(self.tmp, "main-claude")
        prov = os.path.join(self.tmp, "prov-claude")
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([main, prov])
        self.addCleanup(os.environ.pop, "AIA_CLAUDE_CONFIG_DIRS", None)
        self.recipe("beta", "s2", "claude-minimax-b")
        pdir = os.path.join(prov, "projects", "p")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "s2.jsonl"), "w") as f:
            f.write(line(title("beta")) + line(ans(T0, "m1", inp=10, out=2)) + "\n")
        self.update()
        self.assertEqual(self.rows("SELECT mid,provider,family FROM events"), [("m1", "minimax-b", "minimax")])


class Migration(ProviderCase):
    def make_v2(self, events=()):
        os.makedirs(os.path.dirname(usage.db_path()), exist_ok=True)
        con = sqlite3.connect(usage.db_path())
        con.executescript(V2)
        for mid, sid, ts, out in events:
            con.execute("INSERT INTO files(path,sid,side,size,mtime,offset,head_len,head_hash,title) VALUES(?,?,0,1,1,1,0,'',?)",
                        ("/gone/%s.jsonl" % sid, sid, "old-role"))
            con.execute("INSERT INTO events VALUES(?,?,?,0,?,NULL,'user',0,?,0,0,0,NULL)", (mid, "/gone/%s.jsonl" % sid, sid, ts, out))
        con.execute("PRAGMA user_version = 2")
        con.commit()
        con.close()

    def test_version_2_is_migrated_in_place_and_the_history_stays(self):
        self.providers_cfg()
        self.make_v2(events=[("gone-1", "deleted-session", T0, 7)])
        self.assertEqual(usage.db_state(), "old")
        self.recipe("alpha", "s1", "claude-minimax")
        self.put("s1", [title("alpha"), turn(T0 + 50, "new-1", model="opus-x")])
        self.update()
        self.assertEqual(usage.db_state(), "ok")
        self.assertEqual(self.rows("SELECT mid,out,provider,family FROM events ORDER BY ts"),
                         [("gone-1", 7, None, None), ("new-1", 0, "minimax", "minimax")])
        self.update()                                     # again: nothing breaks, nothing is lost
        self.assertEqual(len(self.rows("SELECT mid FROM events")), 2)

    def test_a_version_1_database_gets_the_provider_columns_too(self):
        self.providers_cfg()
        make_database(1, V1, events=[("gone-1", "d", T0, 7)])
        self.assertEqual(usage.db_state(), "old")
        self.update()
        cols = [r[1] for r in self.rows("PRAGMA table_info(events)")]
        self.assertIn("provider", cols)
        self.assertIn("family", cols)
        self.assertEqual(self.rows("SELECT mid,provider FROM events"), [("gone-1", None)])

    def test_a_migration_that_stopped_half_way_can_be_run_again(self):
        self.make_v2(events=[("gone-1", "d", T0, 7)])
        con = sqlite3.connect(usage.db_path())
        con.execute("ALTER TABLE events ADD COLUMN provider TEXT")        # one column is there, the version is not
        con.commit()
        con.close()
        self.update()
        self.assertEqual((usage.db_state(), len(self.rows("SELECT mid FROM events"))), ("ok", 1))


class Mcodes(ProviderCase):
    def journal(self, recs, raw=None):
        p = os.path.join(self.tmp, "mcode-usage.jsonl")
        with open(p, "w") as f:
            f.write(raw if raw is not None else "".join(line(r) for r in recs))
        return p

    def mrec(self, at, mid, role="r1", sess="mvs_1", fresh=100, cached=10, cw=5, out=20, model="DeepSeek-Flash"):
        return {"at": at, "role": role, "model": model, "session": sess, "turn": "t", "message": mid,
                "fresh": fresh, "cached": cached, "cache_write": cw, "out": out}

    def test_the_journal_becomes_events_of_the_role_with_a_gap_between_them(self):
        self.providers_cfg()
        self.config({"usage": {"mcode_journal": self.journal([self.mrec(T0, "m1"), self.mrec(T1, "m2", out=30)])}},
                    user=True)
        s = self.update()
        self.assertEqual(s["events"], 2)
        self.assertEqual(self.rows("SELECT mid,file,sid,side,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family "
                                   "FROM events ORDER BY ts"),
                         [("mcode:m1", "mcode:mvs_1", "mvs_1", 0, None, "mcode", 100, 20, 0, 5, 10, "DeepSeek-Flash",
                           "minimax", "minimax"),
                          ("mcode:m2", "mcode:mvs_1", "mvs_1", 0, 400.0, "mcode", 100, 30, 0, 5, 10, "DeepSeek-Flash",
                           "minimax", "minimax")])

    def test_the_role_is_seen_by_the_report_and_the_role_page(self):
        self.providers_cfg()
        self.config({"usage": {"mcode_journal": self.journal([self.mrec(T0, "m1"), self.mrec(T1, "m2")])}}, user=True)
        self.update()
        rep = self.report(days=14, tz="UTC")
        self.assertEqual([(r["role"], r["requests"]) for r in rep["roles"]], [("r1", 2)])
        con = sqlite3.connect(usage.db_path())
        try:
            view = usage.role_view(con, "r1", 14, tz=usage.parse_tz("UTC"), tz_spec="UTC")
            pv = usage.providers_view(con, 14)
        finally:
            con.close()
        self.assertEqual(view["summary"]["requests"], 2)
        self.assertEqual(len(view["feed"]["rows"]), 2)
        self.assertEqual([(p["provider"], p["requests"]) for p in pv["providers"]], [("minimax", 2)])
        self.assertEqual(pv["providers"][0]["models"], [{"model": "DeepSeek-Flash", "requests": 2}])

    def test_a_second_update_skips_known_messages_and_an_append_gets_its_gap(self):
        self.providers_cfg()
        self.config({"usage": {"mcode_journal": self.journal([self.mrec(T0, "m1"), self.mrec(T1, "m2")])}}, user=True)
        self.update()
        self.assertEqual(self.update()["events"], 0)
        self.config({"usage": {"mcode_journal": self.journal([self.mrec(T0, "m1"), self.mrec(T1, "m2"),
                                                             self.mrec(T1 + 500, "m3")])}}, user=True)
        self.assertEqual(self.update()["events"], 1)
        self.assertEqual(self.rows("SELECT mid,gap FROM events ORDER BY ts"), [("mcode:m1", None), ("mcode:m2", 400.0),
                                                                               ("mcode:m3", 500.0)])

    def test_without_a_journal_nothing_is_read_and_a_missing_file_is_silent(self):
        self.providers_cfg()
        self.put("s1", [ans(T0, "m1")])
        self.assertEqual(self.update()["events"], 1)
        self.config({"usage": {"mcode_journal": os.path.join(self.tmp, "missing.jsonl")}}, user=True)
        self.assertEqual(self.update()["events"], 0)

    def test_bad_lines_are_skipped(self):
        self.providers_cfg()
        raw = "not json\n" + line({"message": "m"}) + line(42) + line(self.mrec(T0, "m1")) + "{broken"
        self.config({"usage": {"mcode_journal": self.journal([], raw=raw)}}, user=True)
        self.update()
        self.assertEqual(self.rows("SELECT mid FROM events"), [("mcode:m1",)])

    def test_the_configured_subscription_gives_the_provider_and_family(self):
        self.providers_cfg()
        self.config({"usage": {"mcode_journal": self.journal([self.mrec(T0, "m1")]), "mcode_provider": "minimax-b"}},
                    user=True)
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax-b", "minimax")])


class ProvidersView(ProviderCase):
    def setUp(self):
        super().setUp()
        self.providers_cfg()
        self.recipe("a", "s1", "claude-minimax")
        self.put("s1", [title("a"), turn(T0, "m1", model="claude-x", inp=1000, out=100, cr=2000)])
        self.put("s1", [turn(T0 + 5, "x1", model="claude-x", out=500)], sub="ag")
        self.recipe("b", "s2", "claude-deepseek")
        self.put("s2", [title("b"), turn(T0 + 10, "m2", model="deepseek-flash", inp=100000, out=10000, cr=50000)])
        self.put("s3", [title("c"), turn(T0 + 20, "m3", model="claude-x", out=10)])
        self.recipe("d", "s4", "claude-minimax-b")
        self.put("s4", [title("d"), turn(T0 + 30, "m4", model="claude-x", out=5)])
        self.update()

    def test_providers_carry_requests_tokens_models_and_share(self):
        rep = self.providers()
        by = {p["provider"]: p for p in rep["providers"]}
        self.assertEqual(set(by), {"minimax", "minimax-b", "deepseek", "(unknown)"})
        self.assertEqual((by["minimax"]["family"], by["minimax"]["requests"], by["minimax"]["subagent_requests"],
                          by["minimax"]["sessions"]), ("minimax", 1, 1, 1))
        self.assertEqual(by["minimax"]["tokens"], {"input": 1000, "output": 100, "cache_write_1h": 0,
                                                   "cache_write_5m": 0, "cache_read": 2000})
        self.assertEqual(by["minimax"]["models"], [{"model": "claude-x", "requests": 1}])
        self.assertEqual((by["minimax-b"]["family"], by["minimax-b"]["requests"]), ("minimax", 1))
        self.assertEqual((by["deepseek"]["family"], by["deepseek"]["requests"]), ("deepseek", 1))
        self.assertEqual(by["(unknown)"]["family"], "(unknown)")
        self.assertAlmostEqual(sum(p["share_pct"] for p in rep["providers"]), 100.0)
        self.assertAlmostEqual(by["minimax"]["eq_subagents"], usage.weighted(out=500, w=usage.WEIGHTS))
        self.assertEqual([p["provider"] for p in rep["providers"]],
                         sorted(by, key=lambda k: (-by[k]["share_pct"], k)))

    def test_families_group_the_subscriptions_and_total_sums_them(self):
        rep = self.providers(days=14)
        fam = {f["family"]: f for f in rep["families"]}
        self.assertEqual(fam["minimax"]["providers"], ["minimax", "minimax-b"])
        self.assertEqual(fam["minimax"]["requests"], 2)
        self.assertEqual(fam["minimax"]["sessions"], 2)
        self.assertAlmostEqual(fam["minimax"]["share_pct"],
                               sum(p["share_pct"] for p in rep["providers"] if p["family"] == "minimax"))
        t = rep["total"]
        self.assertEqual(t["requests"], 4)
        self.assertEqual(t["subagent_requests"], 1)
        self.assertEqual(t["sessions"], 4)
        self.assertAlmostEqual(t["share_pct"], 100.0)
        self.assertEqual(t["tokens"]["input"], sum(p["tokens"]["input"] for p in rep["providers"]))

    def test_money_only_where_a_priced_model_took_part(self):
        rep = self.providers()
        by = {p["provider"]: p for p in rep["providers"]}
        self.assertIn("cost_usd", by["deepseek"])
        self.assertNotIn("cost_usd", by["minimax"])
        con = sqlite3.connect(usage.db_path())
        try:
            pr = usage.Pricing()
            self.assertAlmostEqual(rep["total"]["cost_usd"], usage.cost_between(con, NOW - 14 * DAY, NOW, pr))
        finally:
            con.close()
        unpriced = self.providers(pr=usage.Pricing({"usage": {"prices": {}}}))
        self.assertFalse(any("cost_usd" in p for p in unpriced["providers"]))
        self.assertFalse(any("cost_usd" in f for f in unpriced["families"]))
        self.assertNotIn("cost_usd", unpriced["total"])

    def test_only_the_period_is_counted(self):
        rep = self.providers(days=1)
        self.assertEqual(rep["total"]["requests"], 0)
        self.assertEqual(rep["providers"], [])
        self.assertEqual(rep["families"], [])

    def test_no_database_or_empty_events_is_an_empty_report(self):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(usage.db_path() + suffix)
            except OSError:
                pass
        shutil.rmtree(os.environ["AIA_PROJECTS"], ignore_errors=True)
        self.update()
        rep = self.providers()
        self.assertEqual((rep["providers"], rep["families"], rep["total"]["requests"]), ([], [], 0))


class Cli(ProviderCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_providers_json_text_days(self):
        self.assertEqual(self.run_cli("usage", "providers")[0], 1)
        self.providers_cfg()
        self.recipe("a", "s1", "claude-minimax")
        self.put("s1", [title("a"), ans(T0, "m1", inp=10, out=2)])
        self.assertEqual(self.run_cli("usage", "update")[0], 0)
        code, out, _ = self.run_cli("usage", "providers", "--json", "--days", "7")
        self.assertEqual(code, 0)
        rep = json.loads(out)
        self.assertEqual(rep["days"], 7)
        self.assertEqual(rep["providers"][0]["provider"], "minimax")
        code, out, _ = self.run_cli("usage", "providers")
        self.assertEqual(code, 0)
        self.assertIn("provider", out)
        self.assertIn("minimax", out)
        self.assertIn("families:", out)

    def test_bad_arguments_exit_2(self):
        self.update()
        self.assertEqual(self.run_cli("usage", "providers", "--days", "x")[0], 2)
        self.assertEqual(self.run_cli("usage", "providers", "--nope")[0], 2)
        self.assertEqual(self.run_cli("usage", "providers", "--days")[0], 2)


class Codexes(ProviderCase):
    SID = "sid-codex-1"

    def iso(self, ts):
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def codex_env(self, mapped=None):
        os.environ["AIA_CODEX_SESSIONS"] = os.path.join(self.tmp, "codex-sessions.json")
        with open(os.environ["AIA_CODEX_SESSIONS"], "w") as f:
            json.dump({"cx-role": self.SID} if mapped is None else mapped, f)

    def rollout(self, events, sid=None, raw=None, append=False):
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "12", "19")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "rollout-2026-12-19T23-00-00-%s.jsonl" % (sid or self.SID))
        with open(p, "a" if append else "w") as f:
            f.write(raw if raw is not None else "".join(json.dumps(e) + "\n" for e in events))
        return p

    def trec(self, at, rid, model="gpt-6.3-astra", inp=1000, cached=800, cw=10, out=50):
        return {"timestamp": self.iso(at), "type": "token_usage_record",
                "payload": {"session_id": self.SID, "thread_id": self.SID, "response_id": rid, "model": model,
                            "usage": {"input_tokens": inp, "cached_input_tokens": cached,
                                      "cache_write_input_tokens": cw, "output_tokens": out,
                                      "reasoning_output_tokens": 0, "total_tokens": inp + out}}}

    def test_rollout_records_become_events_of_the_role(self):
        self.providers_cfg()
        self.codex_env()
        self.rollout([
            {"timestamp": self.iso(T0 - 5), "type": "event_msg", "payload": {"type": "task_started"}},
            self.trec(T0, "resp-1"),
            self.trec(T1, "resp-2", out=30, cached=900),
        ])
        self.assertEqual(self.update()["events"], 2)
        self.assertEqual(self.rows("SELECT mid,file,sid,side,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family "
                                   "FROM events ORDER BY ts"),
                         [("codex:resp-1", "codex:sid-codex-1", "sid-codex-1", 0, None, "codex", 200, 50, 0, 10, 800,
                           "gpt-6.3-astra", "codex", "codex"),
                          ("codex:resp-2", "codex:sid-codex-1", "sid-codex-1", 0, 400.0, "codex", 100, 30, 0, 10, 900,
                           "gpt-6.3-astra", "codex", "codex")])
        rep = self.report(days=14, tz="UTC")
        self.assertEqual([(r["role"], r["requests"]) for r in rep["roles"]], [("cx-role", 2)])
        pv = self.providers()
        self.assertEqual([(p["provider"], p["requests"]) for p in pv["providers"]], [("codex", 2)])

    def test_an_unchanged_rollout_is_skipped_and_an_append_gets_its_gap(self):
        self.providers_cfg()
        self.codex_env()
        self.rollout([self.trec(T0, "resp-1")])
        self.assertEqual(self.update()["events"], 1)
        self.assertEqual(self.update()["events"], 0)
        self.rollout([self.trec(T1, "resp-2")], append=True)
        self.assertEqual(self.update()["events"], 1)
        self.assertEqual(self.rows("SELECT mid,gap FROM events ORDER BY ts"), [("codex:resp-1", None),
                                                                               ("codex:resp-2", 400.0)])

    def test_the_model_provider_map_overrides_the_codex_subscription(self):
        self.providers_cfg({"usage": {"model_providers": {"gpt-6.3": "minimax"}}})
        self.codex_env()
        self.rollout([self.trec(T0, "resp-1")])
        self.update()
        self.assertEqual(self.rows("SELECT provider,family FROM events"), [("minimax", "minimax")])

    def test_without_a_session_map_and_with_bad_lines_nothing_breaks(self):
        self.providers_cfg()
        os.environ["AIA_CODEX_SESSIONS"] = os.path.join(self.tmp, "missing-map.json")
        self.rollout([self.trec(T0, "resp-1")])
        self.assertEqual(self.update()["events"], 0)
        self.codex_env()
        self.rollout([], raw="not json\n" + json.dumps(self.trec(T0, "resp-1")) + "\n{broken\n")
        self.update()
        self.assertEqual(self.rows("SELECT mid FROM events"), [("codex:resp-1",)])


class OpenCodes(ProviderCase):
    """OpenCode V2 roles: one event per assistant message from `opencode.db` (mapped by the bridge's session map)."""
    SID = "ses_oc_test_1"
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS session_v2(id TEXT PRIMARY KEY, title TEXT, metadata TEXT, directory TEXT,
      agent TEXT, model TEXT, cost REAL, tokens_input INTEGER, tokens_output INTEGER, tokens_reasoning INTEGER,
      tokens_cache_read INTEGER, tokens_cache_write INTEGER, time_created INTEGER, time_updated INTEGER,
      idle_outcome TEXT);
    CREATE TABLE IF NOT EXISTS session_message(id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,
      time_created INTEGER, time_updated INTEGER, data TEXT);
    """

    def oc_env(self, mapped=None, sid=None):
        with open(os.environ["AIA_OPENCODE_SESSIONS"], "w") as f:
            json.dump({"oc-role": sid or self.SID} if mapped is None else mapped, f)
        con = sqlite3.connect(os.environ["AIA_OPENCODE_DB"])
        con.executescript(self.SCHEMA)
        con.execute("INSERT OR REPLACE INTO session_v2(id,title,metadata,directory,time_created,time_updated) "
                    "VALUES(?,?,?,?,?,?)", (sid or self.SID, "oc-role", '{"role":"oc-role"}', self.project,
                                            int(T0 * 1000), int(T1 * 1000)))
        con.commit()
        con.close()

    def msg(self, mid, typ, seq, at, data, sid=None):
        con = sqlite3.connect(os.environ["AIA_OPENCODE_DB"])
        con.executescript(self.SCHEMA)
        con.execute("INSERT OR REPLACE INTO session_message VALUES(?,?,?,?,?,?,?)",
                    (mid, sid or self.SID, typ, seq, int(at * 1000), int(at * 1000), json.dumps(data)))
        con.commit()
        con.close()

    def assistant(self, mid, seq, at, inp=200, out=40, reasoning=10, cr=800, cw=20, model="big-pickle",
                  provider="opencode"):
        self.msg(mid, "assistant", seq, at, {
            "type": "assistant", "id": mid, "time": {"created": int(at * 1000), "completed": int(at * 1000)},
            "tokens": {"input": inp, "output": out, "reasoning": reasoning, "cache": {"read": cr, "write": cw}},
            "model": {"id": model, "providerID": provider}, "cost": 0})

    def compaction(self, mid, seq, at, reason="manual", status="completed"):
        self.msg(mid, "compaction", seq, at, {
            "type": "compaction", "id": mid, "time": {"created": int(at * 1000)}, "status": status, "reason": reason,
            "summary": "…"})

    def test_assistant_messages_become_events_of_the_role_with_a_gap_between_them(self):
        self.providers_cfg()
        self.oc_env()
        self.assistant("msg-1", 2, T0)
        self.compaction("cmp-1", 3, T0 + 100)
        self.assistant("msg-2", 5, T1, inp=100, out=20, reasoning=0, cr=900, cw=0)
        self.compaction("cmp-failed", 6, T1 + 50, reason="auto", status="failed")
        self.assertEqual(self.update()["events"], 2)
        self.assertEqual(self.rows("SELECT mid,file,sid,side,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family "
                                   "FROM events ORDER BY ts"),
                         [("opencode:msg-1", "opencode:" + self.SID, self.SID, 0, None, "opencode", 200, 50, 0, 20,
                           800, "big-pickle", "opencode", "opencode"),
                          ("opencode:msg-2", "opencode:" + self.SID, self.SID, 0, float(T1 - T0), "opencode", 100, 20,
                           0, 0, 900, "big-pickle", "opencode", "opencode")])
        self.assertEqual(self.rows("SELECT cid,how,pre,post FROM compacts"), [("opencode:cmp-1", "manual", None, None)])
        rep = self.report(days=14, tz="UTC")
        self.assertEqual([(r["role"], r["requests"]) for r in rep["roles"]], [("oc-role", 2)])
        pv = self.providers()
        self.assertEqual([(p["provider"], p["requests"]) for p in pv["providers"]], [("opencode", 2)])

    def test_a_second_update_skips_known_messages_and_appended_ones_get_their_gap(self):
        self.providers_cfg()
        self.oc_env()
        self.assistant("msg-1", 2, T0)
        self.assertEqual(self.update()["events"], 1)
        self.assertEqual(self.update()["events"], 0)
        self.assistant("msg-2", 3, T1)
        self.assertEqual(self.update()["events"], 1)
        self.assertEqual(self.rows("SELECT mid,gap FROM events ORDER BY ts"),
                         [("opencode:msg-1", None), ("opencode:msg-2", float(T1 - T0))])

    def test_the_model_provider_map_overrides_the_opencode_subscription(self):
        self.providers_cfg({"usage": {"model_providers": {"deepseek": "minimax"}}})
        self.oc_env()
        self.assistant("msg-1", 2, T0, model="deepseek-v4.1-flash")
        self.update()
        self.assertEqual(self.rows("SELECT provider,family,model FROM events"),
                         [("minimax", "minimax", "deepseek-v4.1-flash")])

    def test_without_a_map_or_database_nothing_breaks(self):
        self.providers_cfg()
        self.assistant("msg-1", 2, T0)
        mp = os.environ.pop("AIA_OPENCODE_SESSIONS", None)
        self.assertEqual(self.update()["events"], 0)
        os.environ["AIA_OPENCODE_SESSIONS"] = mp
        self.oc_env()
        os.environ["AIA_OPENCODE_DB"] = os.path.join(self.tmp, "missing-opencode.db")
        self.assertEqual(self.update()["events"], 0)


class RoleCosts(ProviderCase):
    """`aia usage report`: money per role and the breakdown of a role by subscription."""

    def setUp(self):
        super().setUp()
        self.providers_cfg({"usage": {"model_providers": {"deepseek-v4-pro": "deepseek"}}})
        self.recipe("mix-a", "s1", "claude-minimax")
        self.put("s1", [title("mix"), turn(T0, "m1", model="claude-x", inp=1000, out=100)])
        self.put("s1", [turn(T0 + 5, "x1", model="deepseek-v4-pro", out=1000000)], sub="ag")
        self.recipe("mix-b", "s2", "claude-deepseek")
        self.put("s2", [title("mix"), turn(T0 + 10, "m2", model="deepseek-flash", inp=1000000)])
        self.put("s3", [title("plain"), turn(T0 + 20, "m3", model="claude-x", out=10)])
        self.update()

    def test_report_roles_carry_cost_and_provider_breakdown(self):
        rep = self.report(days=14, tz="UTC")
        r = [x for x in rep["roles"] if x["role"] == "mix"][0]
        pr = usage.Pricing()
        c1 = pr.cost("deepseek-v4-pro", 0, 1000000, 0, 0, T0 + 5)          # the sub-agent, reattributed to deepseek
        c2 = pr.cost("deepseek-flash", 1000000, 0, 0, 0, T0 + 10)          # the parent answer
        self.assertAlmostEqual(r["cost_usd"], c2)
        self.assertAlmostEqual(r["cost_usd_subagents"], c1)
        by = {p["provider"]: p for p in r["providers"]}
        self.assertEqual(set(by), {"minimax", "deepseek"})
        self.assertEqual((by["minimax"]["requests"], by["minimax"]["subagent_requests"]), (1, 0))
        self.assertEqual(by["minimax"]["tokens"]["input"], 1000)
        self.assertNotIn("cost_usd", by["minimax"])
        self.assertEqual((by["deepseek"]["requests"], by["deepseek"]["subagent_requests"]), (1, 1))
        self.assertEqual(by["deepseek"]["tokens"]["input"], 1000000)
        self.assertEqual(by["deepseek"]["subagent_tokens"]["output"], 1000000)
        self.assertAlmostEqual(by["deepseek"]["cost_usd"], c1 + c2)
        self.assertAlmostEqual(sum(p["share_pct"] for p in r["providers"]), 100.0)
        self.assertAlmostEqual(rep["total"]["cost_usd"], c2)
        self.assertAlmostEqual(rep["total"]["cost_usd_subagents"], c1)

    def test_an_unpriced_role_has_no_money_keys(self):
        rep = self.report(days=14, tz="UTC")
        r = [x for x in rep["roles"] if x["role"] == "plain"][0]
        self.assertNotIn("cost_usd", r)
        self.assertNotIn("cost_usd_subagents", r)
        self.assertEqual(r["providers"][0]["provider"], "(unknown)")
        self.assertNotIn("cost_usd", r["providers"][0])
        unpriced = usage.compute(sqlite3.connect(usage.db_path()), 14, usage.parse_tz("UTC"), "UTC",
                                 pr=usage.Pricing({"usage": {"prices": {}}}))
        self.assertFalse(any("cost_usd" in x or "cost_usd_subagents" in x for x in unpriced["roles"]))
        self.assertFalse(any("cost_usd" in p for x in unpriced["roles"] for p in x["providers"]))
        self.assertNotIn("cost_usd", unpriced["total"])
        self.assertNotIn("cost_usd_subagents", unpriced["total"])

    def test_the_text_shows_the_money_column_and_the_breakdown(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["usage", "report", "--tz", "UTC", "--days", "14"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("cost_usd", text)
        self.assertIn("by role and provider:", text)
        line = [l for l in text.splitlines() if l.startswith("mix ") and "deepseek" in l]
        self.assertEqual(len(line), 1)
        self.assertIn("money: USD", text)


class RoleLimitPct(ProviderCase):
    """`aia usage report`: the role's share of its subscription's limit windows, split by tokens inside the window."""

    def setUp(self):
        super().setUp()
        self.providers_cfg()
        self.recipe("alpha", "s1", "claude-minimax")
        self.put("s1", [title("alpha"), turn(NOW - 1800, "m1", model="claude-x", inp=1000, out=0)])
        self.recipe("beta", "s2", "claude-minimax")
        self.put("s2", [title("beta"), turn(NOW - 600, "m2", model="claude-x", inp=3000, out=0)])
        self.recipe("gamma", "s3", "claude-minimax")
        self.put("s3", [title("gamma"), turn(NOW - 5 * HOUR, "m3", model="claude-x", inp=2000, out=0)])
        self.update()
        self.hist = limits.history_path()
        os.makedirs(os.path.dirname(self.hist), exist_ok=True)

    def snapshot(self, at=NOW - 60, w=None, wr=None):
        with open(self.hist, "w") as f:
            row = {"at": at, "alias": "minimax", "family": "minimax", "status": "ok",
                   "w": w if w is not None else {"5h": 10.0, "week": 20.0},
                   "wr": wr if wr is not None else {"5h": NOW + HOUR, "week": NOW + 3 * DAY}}
            f.write(json.dumps(row) + "\n")

    def test_the_role_share_of_each_window_is_used_percent_times_its_token_share(self):
        self.snapshot()
        rep = self.report(days=14, tz="UTC")
        by = {r["role"]: {p["provider"]: p for p in r["providers"]} for r in rep["roles"]}
        # 5h window: reset NOW+1h, start NOW-4h: alpha 1000 + beta 3000, gamma (NOW-5h) outside; used 10%
        self.assertEqual(by["alpha"]["minimax"]["limit_pct"], {"5h": 2.5, "week": 3.33})
        self.assertEqual(by["beta"]["minimax"]["limit_pct"], {"5h": 7.5, "week": 10.0})
        self.assertEqual(by["gamma"]["minimax"]["limit_pct"], {"5h": 0.0, "week": 6.67})
        # the tokens-per-percent link and window bounds of the same snapshot
        con = sqlite3.connect(usage.db_path())
        try:
            sh = usage.limit_shares(con, NOW, days=14, cfg={})
        finally:
            con.close()
        w5 = sh["minimax"]["5h"]
        self.assertEqual((w5["used_percent"], w5["tokens"], w5["from"]), (10.0, 4000, int(NOW - 4 * HOUR)))
        self.assertAlmostEqual(w5["tokens_per_pct"], 400.0)
        self.assertEqual(w5["roles"]["alpha"]["tokens"], 1000)
        self.assertAlmostEqual(w5["roles"]["alpha"]["pct"], 2.5)
        self.assertEqual(w5["roles"].get("gamma"), None)                 # no tokens inside the 5h window
        self.assertAlmostEqual(sh["minimax"]["week"]["tokens_per_pct"], 6000 / 20.0)
        # text: the limit% column with the window values
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["usage", "report", "--tz", "UTC", "--days", "14"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("limit%", text)
        self.assertTrue(any(l.startswith("alpha ") and "minimax" in l and "5h:2.50" in l and "week:3.33" in l
                            for l in text.splitlines()), text)

    def test_a_window_whose_reset_passed_and_a_missing_history_leave_no_limit_pct(self):
        self.snapshot(wr={"5h": NOW - 10, "week": NOW + 3 * DAY})
        rep = self.report(days=14, tz="UTC")
        lp = {r["role"]: {p["provider"]: p for p in r["providers"]} for r in rep["roles"]}["alpha"]["minimax"].get("limit_pct")
        self.assertEqual(set(lp), {"week"})                              # the 5h window is stale — not guessed
        os.unlink(self.hist)
        rep = self.report(days=14, tz="UTC")
        self.assertFalse(any("limit_pct" in p for r in rep["roles"] for p in r["providers"]))

    def test_a_snapshot_of_an_unknown_alias_is_skipped(self):
        with open(self.hist, "w") as f:
            f.write(json.dumps({"at": NOW - 60, "alias": "nope", "w": {"5h": 5.0}, "wr": {"5h": NOW + HOUR}}) + "\n")
        rep = self.report(days=14, tz="UTC")
        self.assertFalse(any("limit_pct" in p for r in rep["roles"] for p in r["providers"]))

    def test_role_view_carries_its_providers_with_limit_pct(self):
        self.snapshot()
        con = sqlite3.connect(usage.db_path())
        try:
            v = usage.role_view(con, "alpha", 14, now=NOW)
        finally:
            con.close()
        by = {p["provider"]: p for p in v["providers"]}
        self.assertEqual(set(by), {"minimax"})
        self.assertEqual(by["minimax"]["limit_pct"], {"5h": 2.5, "week": 3.33})
        self.assertEqual(by["minimax"]["requests"], 1)
        self.assertEqual(by["minimax"]["tokens"]["input"], 1000)
        self.assertNotIn("cost_usd", by["minimax"])                      # claude-x is unpriced
        os.unlink(self.hist)
        con = sqlite3.connect(usage.db_path())
        try:
            v2 = usage.role_view(con, "alpha", 14, now=NOW)
        finally:
            con.close()
        self.assertNotIn("limit_pct", v2["providers"][0])                # no history — the spend stays


class PeakSplit(ProviderCase):
    """The answers and weighted tokens split into peak / off-peak (`usage.peak_utc`) in the reports."""

    PEAK = int(datetime.datetime(2026, 1, 6, 2, 30, tzinfo=datetime.timezone.utc).timestamp())   # Tuesday
    OFF = int(datetime.datetime(2026, 1, 6, 5, 30, tzinfo=datetime.timezone.utc).timestamp())
    OFF2 = int(datetime.datetime(2026, 1, 6, 23, 0, tzinfo=datetime.timezone.utc).timestamp())
    LATER = int(datetime.datetime(2026, 1, 7, 0, 0, tzinfo=datetime.timezone.utc).timestamp())

    def setUp(self):
        super().setUp()
        self.providers_cfg()
        self.recipe("alpha", "s1", "claude-minimax")
        self.put("s1", [title("alpha"),
                        turn(self.PEAK, "m1", model="claude-x", inp=1000, out=0),
                        turn(self.OFF, "m2", model="claude-x", inp=1000, out=0)])
        self.put("s1", [turn(self.OFF2, "x1", model="claude-x", out=100)], sub="ag")
        self.recipe("beta", "s2", "claude-deepseek")
        self.put("s2", [title("beta"),
                        turn(self.PEAK + 60, "m3", model="deepseek-flash", inp=2000, out=0),
                        turn(self.OFF2 + 60, "m4", model="deepseek-flash", inp=2000, out=0)])
        self.update()

    def comp(self, days=14, **kw):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.compute(con, days, usage.parse_tz("UTC"), "UTC", now=self.LATER, **kw)
        finally:
            con.close()

    def test_the_report_splits_roles_providers_and_the_total_into_peak_and_off_peak(self):
        rep = self.comp()
        by = {r["role"]: r for r in rep["roles"]}
        a = by["alpha"]
        self.assertEqual((a["peak_requests"], a["offpeak_requests"]), (1, 1))
        self.assertEqual((a["peak_subagent_requests"], a["offpeak_subagent_requests"]), (0, 1))
        # alpha eq: 1000 + 1000 + 100*5 (out weight) = 2500; off eq = 1000 + 500 = 1500 -> 60%
        self.assertAlmostEqual(a["offpeak_share_pct"], 60.0)
        pa = {p["provider"]: p for p in a["providers"]}["minimax"]
        self.assertEqual((pa["peak_requests"], pa["offpeak_requests"]), (1, 1))
        self.assertEqual((pa["peak_subagent_requests"], pa["offpeak_subagent_requests"]), (0, 1))
        self.assertAlmostEqual(pa["offpeak_share_pct"], 60.0)
        b = by["beta"]
        self.assertEqual((b["peak_requests"], b["offpeak_requests"]), (1, 1))
        self.assertAlmostEqual(b["offpeak_share_pct"], 50.0)
        t = rep["total"]
        self.assertEqual((t["peak_requests"], t["offpeak_requests"]), (2, 2))
        self.assertEqual((t["peak_subagent_requests"], t["offpeak_subagent_requests"]), (0, 1))
        self.assertAlmostEqual(t["offpeak_share_pct"], 100 * 3500 / 6500)

    def test_providers_view_splits_providers_families_and_the_total(self):
        rep = self.providers(now=self.LATER)
        by = {p["provider"]: p for p in rep["providers"]}
        self.assertEqual((by["minimax"]["peak_requests"], by["minimax"]["offpeak_requests"]), (1, 1))
        self.assertEqual((by["minimax"]["peak_subagent_requests"], by["minimax"]["offpeak_subagent_requests"]), (0, 1))
        self.assertAlmostEqual(by["minimax"]["offpeak_share_pct"], 60.0)
        self.assertEqual((by["deepseek"]["peak_requests"], by["deepseek"]["offpeak_requests"]), (1, 1))
        self.assertAlmostEqual(by["deepseek"]["offpeak_share_pct"], 50.0)
        fam = {f["family"]: f for f in rep["families"]}
        self.assertEqual((fam["minimax"]["peak_requests"], fam["minimax"]["offpeak_requests"]), (1, 1))
        self.assertAlmostEqual(fam["minimax"]["offpeak_share_pct"], 60.0)
        t = rep["total"]
        self.assertEqual((t["peak_requests"], t["offpeak_requests"]), (2, 2))
        self.assertEqual((t["peak_subagent_requests"], t["offpeak_subagent_requests"]), (0, 1))
        self.assertAlmostEqual(t["offpeak_share_pct"], 100 * 3500 / 6500)

    def test_provider_view_carries_the_off_peak_share_and_its_text_shows_the_split_unpriced(self):
        con = sqlite3.connect(usage.db_path())
        try:
            v = usage.provider_view(con, "minimax", 14, now=self.LATER)
            d = usage.provider_view(con, "deepseek", 14, now=self.LATER)
        finally:
            con.close()
        self.assertEqual((v["peak_requests"], v["offpeak_requests"]), (1, 1))
        self.assertAlmostEqual(v["offpeak_share_pct"], 60.0)
        self.assertNotIn("cost_usd", v)
        self.assertAlmostEqual(d["offpeak_share_pct"], 50.0)
        self.assertIn("cost_usd", d)
        os.environ["AIA_NOW"] = str(self.LATER)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["usage", "provider", "minimax", "--days", "14"])
        self.assertEqual(code, 0)
        self.assertIn("peak: 1 answers; off-peak: 2 answers (60.0% off-peak by weighted tokens)", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["usage", "provider", "deepseek", "--days", "14"])
        self.assertEqual(code, 0)
        self.assertIn("off-peak: 1 answers", out.getvalue())
        self.assertIn("(50.0% off-peak)", out.getvalue())

    def test_role_view_providers_carry_the_cost_of_priced_models(self):
        con = sqlite3.connect(usage.db_path())
        try:
            a = usage.role_view(con, "alpha", 14, now=self.LATER)
            b = usage.role_view(con, "beta", 14, now=self.LATER)
        finally:
            con.close()
        pa = {p["provider"]: p for p in a["providers"]}["minimax"]
        self.assertNotIn("cost_usd", pa)                                 # claude-x is unpriced
        pb = {p["provider"]: p for p in b["providers"]}["deepseek"]
        # deepseek-flash peak: 2000 miss * 0.30 / 1M; off-peak (05:30 was not used — beta: 02:30+60 is peak, 23:00+60 is off)
        expected = (2000 * 0.30 + 2000 * 0.30 * 0.5) / 1e6
        self.assertAlmostEqual(pb["cost_usd"], expected)
        self.assertAlmostEqual(a["summary"].get("cost_usd", 0.0), 0.0)

    def test_the_text_shows_the_off_peak_columns_and_the_total_line(self):
        os.environ["AIA_NOW"] = str(self.LATER)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["usage", "report", "--tz", "UTC", "--days", "14"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("off%", text)
        self.assertTrue(any(l.startswith("alpha ") and "60.0" in l for l in text.splitlines()), text)
        self.assertIn("peak/off-peak answers: 2 / 2, sub-agents: 0 / 1 (53.8% off-peak by weighted tokens)", text)
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["usage", "providers", "--days", "14"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("off%", text)
        self.assertTrue(any(l.startswith("minimax ") and "60.0" in l for l in text.splitlines()), text)
        self.assertIn("peak/off-peak answers: 2 / 2, sub-agents: 0 / 1 (53.8% off-peak by weighted tokens)", text)


if __name__ == "__main__":
    unittest.main()
