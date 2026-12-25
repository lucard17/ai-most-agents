"""context spec — stats. Oracle: context-stats.test.sh (1.1-1.5)."""

from __future__ import annotations

import datetime
import io
import json
import os
import sqlite3
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from unittest import mock

from aia import codex, config, opencode, stats

SINCE = "2026-11-27"
S0 = datetime.datetime(2026, 11, 27).timestamp()
SETTINGS50 = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50"}}'


def iso(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def ans(t, model, tokens):
    return {"type": "assistant", "timestamp": iso(t), "message": {"model": model, "usage": {
        "input_tokens": 2, "cache_read_input_tokens": tokens - 12, "cache_creation_input_tokens": 10}}}


def cb(t, trigger):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": iso(t),
            "compactMetadata": {"trigger": trigger, "preTokens": 500000}}


FAKE_AIMOST = '''#!/usr/bin/env python3
import sys
a = sys.argv[1:]
if a[:2] == ["inbox", "mode"]:
    print("chat (own bot)" if a[2] == "high" else "cli (default)")
'''


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self._path, self._aimost = os.environ.get("PATH", ""), os.environ.get("AIA_AIMOST")
        os.environ.pop("AIA_AIMOST", None)
        # a real `aimost` on PATH must not leak into "bridge absent" cases
        os.environ["PATH"] = os.pathsep.join(
            d for d in self._path.split(os.pathsep) if not os.path.exists(os.path.join(d, "aimost")))
        os.environ["AIA_NOW"] = str(S0 + 20 * 3600)

    def tearDown(self):
        os.environ["PATH"] = self._path
        if self._aimost is None:
            os.environ.pop("AIA_AIMOST", None)
        else:
            os.environ["AIA_AIMOST"] = self._aimost
        super().tearDown()

    def bridge(self):
        path = os.path.join(self.tmp, "aimost")
        self.write(path, FAKE_AIMOST)
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path

    def agents(self, rows):
        self.world["agents"] = rows
        self.save_world()

    def run_stats(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = stats.main(["--since", SINCE] + list(args))
        self.assertEqual(rc, 0, err.getvalue())
        return out.getvalue()

    def rows(self, *args):
        return {r["name"]: r for r in json.loads(self.run_stats("--json", *args))}


class Oracle(Base):
    """The upstream world, case by case."""

    def setUp(self):
        super().setUp()
        self.bridge()
        son, opus = "claude-sonnet-5", "claude-opus-5"
        t = self.transcript
        # s1: no compactions, 30 % of 200k
        t("s1", [ans(S0 + 3600, son, 60000)])
        self.proc(101, 1, ["claude", "-n", "plain"], {"HOME": "/h"})
        # s2: auto at 10:00 and 15:00 today, manual yesterday
        t("s2", [ans(S0 - 6 * 3600, son, 150000), cb(S0 - 5 * 3600, "manual"),
                 ans(S0 + 9 * 3600, son, 150000), cb(S0 + 10 * 3600, "auto"),
                 ans(S0 + 14 * 3600, son, 150000), cb(S0 + 15 * 3600, "auto"),
                 ans(S0 + 16 * 3600, son, 20000)])
        self.proc(102, 1, ["claude", "-n", "twice"])
        # s3: opus 620k of 1M, threshold 50 via --settings, another turn above it -> warn
        t("s3", [ans(S0 + 3600, opus, 620000), ans(S0 + 3700, opus, 625000)])
        self.proc(103, 1, ["claude", "--settings",
                           '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50","AIA_CONTEXT_TIERS":"20 35 50"}}',
                           "-n", "high"])
        # s10: idle at 53 % after one answer above the threshold (no next request) -> no warn
        t("s10", [ans(S0 + 3600, opus, 400000), ans(S0 + 3700, opus, 530000)])
        self.proc(110, 1, ["claude", "--settings", SETTINGS50, "-n", "idle53"])
        # s11: crossed, compacted on the next turn, small after -> no warn
        t("s11", [ans(S0 + 3600, opus, 500000), cb(S0 + 3650, "auto"), ans(S0 + 3700, opus, 30000)])
        self.proc(111, 1, ["claude", "--settings", SETTINGS50, "-n", "compacted"])
        # s4: threshold only in environ; s6: no threshold at 90 %
        t("s4", [ans(S0 + 3600, son, 60000)])
        self.proc(104, 1, ["claude", "-n", "envonly"], {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "40", "X": "1"})
        t("s6", [ans(S0 + 3600, son, 180000), ans(S0 + 3700, son, 180000)])
        self.proc(106, 1, ["claude", "-n", "nolimit"])
        # s8: background, threshold seen at a child shell; s9: background without children -> tiers table
        t("s8", [ans(S0 + 3600, son, 120000)])
        self.proc(108, 1, ["claude", "bg-spare"])
        self.proc(1081, 108, ["bash"], {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50", "AIA_CONTEXT_TIERS": "20 35 50"})
        t("s9", [ans(S0 + 3600, son, 120000)])
        self.proc(109, 1, ["claude", "bg-spare"])
        # s5: no process, fresh transcript -> only with --all; s7: no process, old transcript -> never
        t("s5", [ans(S0 + 3600, son, 50000)])
        p7 = t("s7", [ans(S0 - 9 * 86400, son, 50000)])
        os.utime(p7, (S0 - 9 * 86400, S0 - 9 * 86400))
        self.config({"context": {"tiers": [["bg*", 20, 35, 50]]}})
        self.agents([
            {"name": "plain", "sessionId": "s1", "pid": 101, "kind": "interactive"},
            {"name": "twice", "sessionId": "s2", "pid": 102}, {"name": "high", "sessionId": "s3", "pid": 103},
            {"name": "idle53", "sessionId": "s10", "pid": 110}, {"name": "compacted", "sessionId": "s11", "pid": 111},
            {"name": "envonly", "sessionId": "s4", "pid": 104}, {"name": "nolimit", "sessionId": "s6", "pid": 106},
            {"name": "bgchild", "sessionId": "s8", "pid": 108, "kind": "background"},
            {"name": "bglist", "sessionId": "s9", "pid": 109, "kind": "background"},
            {"name": "dead", "sessionId": "s5", "state": "blocked"},
            {"name": "old", "sessionId": "s7", "state": "blocked"}])
        os.utime(os.path.join(self.tmp, "projects", "p", "s5.jsonl"), (S0 + 3600, S0 + 3600))
        self.r = self.rows()

    def test_1_1_no_compactions(self):
        x = self.r["plain"]
        self.assertEqual((x["compacts_today"], x["compacts_total"], x["pct"], x["warn"]),
                         ({"auto": 0, "manual": 0}, {"auto": 0, "manual": 0}, 30, False))

    def test_1_2_today_and_total(self):
        x = self.r["twice"]
        self.assertEqual((x["compacts_today"], x["compacts_total"]),
                         ({"auto": 2, "manual": 0}, {"auto": 2, "manual": 1}))
        self.assertEqual(x["last_compact"], iso(S0 + 15 * 3600))

    def test_1_3_high_and_not_compacting(self):
        x = self.r["high"]
        self.assertEqual((x["autocompact_pct"], x["tiers"], x["window"], x["pct"], x["warn"], x["mode"]),
                         (50, "20 35", 1000000, 62, True, "chat"))

    def test_1_3_threshold_is_the_claude_code_formula(self):
        self.assertEqual(self.r["high"]["threshold_tokens"], 490000)  # (1M - 20k) * 50 %

    def test_idle_above_threshold_after_one_answer_no_warn(self):
        self.assertEqual((self.r["idle53"]["pct"], self.r["idle53"]["warn"]), (53, False))

    def test_crossed_and_compacted_no_warn(self):
        self.assertFalse(self.r["compacted"]["warn"])

    def test_1_4_threshold_from_environ(self):
        self.assertEqual((self.r["envonly"]["autocompact_pct"], self.r["envonly"]["warn"]), (40, False))

    def test_1_4_no_threshold_no_warn(self):
        x = self.r["nolimit"]
        self.assertEqual((x["autocompact_pct"], x["warn"], x["thresholds_from"]), (None, False, "process"))

    def test_background_threshold_at_child(self):
        self.assertEqual((self.r["bgchild"]["autocompact_pct"], self.r["bgchild"]["thresholds_from"]), (50, "process"))

    def test_background_without_children_from_table(self):
        self.assertEqual((self.r["bglist"]["autocompact_pct"], self.r["bglist"]["thresholds_from"]), (50, "table"))

    def test_1_5_dead_only_with_all(self):
        self.assertNotIn("dead", self.r)
        self.assertEqual(sorted(self.rows("--all")),
                         ["bgchild", "bglist", "compacted", "dead", "envonly", "high", "idle53", "nolimit", "plain",
                          "twice"])

    def test_table(self):
        tx = self.run_stats().splitlines()
        high = [l for l in tx if l.startswith("high ")]
        self.assertTrue(high and "⚠" in high[0], tx)
        bglist = [l for l in tx if l.startswith("bglist ")][0]
        self.assertRegex(bglist, r"^bglist +cli +50~ ")
        self.assertEqual(tx[-1], "sessions 9 · with ⚠ 1 · compactions today: auto 3, manual 0")
        self.assertIn("mode", tx[0])

    def test_read_only(self):
        before = sorted(os.listdir(os.path.join(self.tmp, "state")))
        self.run_stats()
        self.run_stats("--json", "--all")
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "state"))), before)


class Thresholds(Base):
    def one(self, argv, env=None, kind=None, records=None, tiers=None):
        self.transcript("a1", records or [ans(S0 + 3600, "claude-opus-5", 620000), ans(S0 + 3700, "claude-opus-5", 625000)])
        self.proc(201, 1, argv, env)
        row = {"name": "worker-1", "sessionId": "a1", "pid": 201}
        if kind:
            row["kind"] = kind
        self.agents([row])
        if tiers:
            self.config({"context": {"tiers": tiers}})
        return self.rows()["worker-1"]

    def test_cmdline_before_environ(self):
        x = self.one(["claude", "--settings", SETTINGS50], {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90"})
        self.assertEqual((x["autocompact_pct"], x["warn"]), (50, True))

    def test_settings_equals_form(self):
        x = self.one(["claude", "--settings=" + SETTINGS50])
        self.assertEqual(x["autocompact_pct"], 50)

    def test_settings_file(self):
        path = os.path.join(self.tmp, "s.json")
        self.write(path, SETTINGS50)
        self.assertEqual(self.one(["claude", "--settings", path])["autocompact_pct"], 50)

    def test_interactive_never_from_table(self):
        x = self.one(["claude"], tiers=[["worker-*", 20, 35, 50]])
        self.assertEqual((x["autocompact_pct"], x["thresholds_from"], x["warn"]), (None, "process", False))

    def test_background_without_pid_from_table(self):
        self.transcript("b1", [ans(S0 + 3600, "claude-sonnet-5", 120000)])
        self.agents([{"name": "worker-2", "sessionId": "b1", "kind": "background"}])
        self.config({"context": {"tiers": [["worker-*", 20, 35, 50]]}})
        x = self.rows("--all")["worker-2"]
        self.assertEqual((x["autocompact_pct"], x["tiers"], x["thresholds_from"]), (50, "20 35", "table"))
        tx = self.run_stats("--all")
        self.assertRegex(tx, r"worker-2 +50~ .*\(ended\)")

    def test_background_without_pid_uses_session_tiers(self):
        from aia import recipe
        self.transcript("b1", [ans(S0 + 3600, "claude-sonnet-5", 120000)])
        self.agents([{"name": "worker-2", "sessionId": "b1", "kind": "background"}])
        self.config({"context": {"tiers": [["worker-*", 20, 35, 50]]}})
        recipe._write({"name": "worker-2", "session_id": "b1", "cwd": ".", "agent": None, "kind": "background",
                       "args": [], "user_set": [], "settings": {"tiers": [10, 20, 30]}})
        x = self.rows("--all")["worker-2"]
        self.assertEqual((x["autocompact_pct"], x["tiers"], x["thresholds_from"]), (30, "10 20", "table"))

    def test_window_200k_for_sonnet_under_200k(self):
        x = self.one(["claude", "--settings", SETTINGS50],
                     records=[ans(S0, "claude-sonnet-5", 150000), ans(S0 + 60, "claude-sonnet-5", 160000)])
        # 200k window: E = 180000, threshold = min(90000, 167000) = 90000
        self.assertEqual((x["window"], x["pct"], x["threshold_tokens"], x["warn"]), (200000, 80, 90000, True))

    def test_threshold_capped_by_e_minus_13000(self):
        x = self.one(["claude", "--settings", '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"99"}}'])
        self.assertEqual(x["threshold_tokens"], 980000 - 13000)

    def test_under_threshold_no_warn(self):
        x = self.one(["claude", "--settings", SETTINGS50],
                     records=[ans(S0, "claude-opus-5", 480000), ans(S0 + 60, "claude-opus-5", 489999),
                              ans(S0 + 90, "claude-opus-5", 495000)])
        self.assertFalse(x["warn"])

    def test_no_bridge_no_mode_column(self):
        x = self.one(["claude"])
        self.assertNotIn("mode", x)
        self.assertNotIn("mode", self.run_stats().splitlines()[0])

    def test_bad_args(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(stats.main(["--bogus"]), 2)
            self.assertEqual(stats.main(["--since", "27.11.2026"]), 2)

    def test_default_since_is_local_midnight_of_now(self):
        self.transcript("a1", [cb(S0 - 3600, "auto"), cb(S0 + 3600, "manual"), ans(S0 + 7200, "claude-opus-5", 1000)])
        self.proc(201, 1, ["claude"])
        self.agents([{"name": "w", "sessionId": "a1", "pid": 201}])
        out = io.StringIO()
        with redirect_stdout(out):
            stats.main(["--json"])
        x = json.loads(out.getvalue())[0]
        self.assertEqual((x["compacts_today"], x["compacts_total"]), ({"auto": 0, "manual": 1}, {"auto": 1, "manual": 1}))


if __name__ == "__main__":
    unittest.main()


class SlotWindow(Base):
    def test_percent_uses_the_session_slot(self):
        self.transcript("s20", [ans(S0 + 3600, "claude-sonnet-5", 165000)])
        self.proc(120, 1, ["claude", "-n", "slot"], {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "245760"})
        self.agents([{"name": "slot", "sessionId": "s20", "pid": 120, "kind": "interactive"}])
        out = self.run_stats()
        self.assertIn("165k 67%", out)  # of 245760, not 82 % of 200k
        self.assertNotIn("165k 82%", out)


class CodexStats(Base):
    """Codex roles in the same table: the rollout's last token_count / model_context_window and compacted records."""

    SID = "01a29240-fbb2-7dc1-b45a-c47407c84c82"

    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s"]\n' % self.project)
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"cx-role": self.SID}))
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "11", "27")
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, "rollout-2026-11-27T10-00-00-" + self.SID + ".jsonl")

    def events(self, rows):
        with open(self.path, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        os.utime(self.path, (S0 + 3600, S0 + 3600))

    def tc(self, t, tokens, window=100000):
        return {"timestamp": iso(t), "type": "event_msg", "payload": {
            "type": "token_count", "info": {"model_context_window": window,
                                             "last_token_usage": {"input_tokens": tokens - 9, "output_tokens": 9,
                                                                  "total_tokens": tokens}}}}

    def start(self, t, attr=True):
        p = {"type": "task_started"}
        if attr:
            p["turn_attribution"] = {"turn_trigger": "user"}
        return {"timestamp": iso(t), "type": "event_msg", "payload": p}

    def compacted(self, t):
        return {"timestamp": iso(t), "type": "compacted", "payload": {"message": ""}}

    def run_rows(self, live=True, *args):
        wins = [{"tsession": "agents", "wid": "@1", "pid": 1, "pane": "%1"}] if live else []
        with mock.patch.object(codex, "windows", return_value=wins):
            return self.rows(*args)

    def test_tokens_window_compactions_and_model_come_from_the_rollout(self):
        self.bridge()
        self.events([
            {"timestamp": iso(S0 + 3600), "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}},
            self.start(S0 + 3600),
            self.tc(S0 + 3610, 25000),
            {"timestamp": iso(S0 + 3611), "type": "event_msg", "payload": {"type": "task_complete"}},
            self.compacted(S0 + 3620),                      # auto: inside a turn with turn_attribution
            self.start(S0 + 3630, attr=False),              # manual /compact: a turn without turn_attribution
            self.compacted(S0 + 3640),
            self.start(S0 + 3650),
            self.tc(S0 + 3660, 40000),
            {"timestamp": iso(S0 + 3661), "type": "response_item", "payload": {
                "type": "message", "role": "assistant", "content": [
                    {"type": "output_text", "text": "the compacted event is called context_compacted"}]}},
        ])
        x = self.run_rows(True)["cx-role"]
        self.assertEqual((x["harness"], x["alive"], x["tokens"], x["window"], x["pct"]), ("codex", True, 40000, 100000, 40))
        self.assertEqual(x["window_source"], "rollout")
        self.assertEqual(stats.scan_codex(self.path, S0)["model"], "gpt-6.3-astra")
        self.assertEqual((x["compacts_today"], x["compacts_total"]),
                         ({"auto": 1, "manual": 1}, {"auto": 1, "manual": 1}))
        self.assertEqual(x["last_compact"], iso(S0 + 3640))
        self.assertEqual(x["mode"], "cli")
        self.assertIsNone(x["autocompact_pct"])
        self.assertEqual((x["thresholds_from"], x["warn"]), ("none", False))

    def test_codex_tiers_from_session_settings_are_shown(self):
        from aia import session_settings
        session_settings.codex_set_value("cx-role", "tiers", [20, 35, 50])
        self.events([self.tc(S0 + 3600, 10000)])
        x = self.run_rows()["cx-role"]
        self.assertEqual(x["tiers"], "20 35")

    def test_a_closed_role_is_listed_only_with_all_and_a_fresh_rollout(self):
        self.events([self.tc(S0 + 3600, 10000)])
        self.assertNotIn("cx-role", self.run_rows(False))
        self.assertIn("cx-role", self.run_rows(False, "--all"))
        old = S0 - 9 * 86400
        os.utime(self.path, (old, old))
        self.assertNotIn("cx-role", self.run_rows(False, "--all"))

    def test_text_row_and_summary_count_codex_compactions(self):
        self.events([self.start(S0 + 3600, attr=False), self.compacted(S0 + 3610),
                     self.start(S0 + 3620), self.tc(S0 + 3630, 30000)])
        with mock.patch.object(codex, "windows", return_value=[{"pane": "%1"}]):
            out = self.run_stats()
        self.assertIn("cx-role", out)
        self.assertIn("30k 30%", out)
        self.assertIn("rollout", out)
        self.assertIn("compactions today: auto 0, manual 1", out)


class OpenCodeStats(Base):
    """OpenCode V2 roles in the same table: the V2 database's messages and the service's context window."""
    SID = "ses_oc_stats_1"

    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_OPENCODE_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "oc-role"\nadapter = "opencode"\nargs = ["--cwd", "%s"]\n' % self.project)
        self.write(os.environ["AIA_OPENCODE_SESSIONS"], json.dumps({"oc-role": self.SID}))
        con = sqlite3.connect(os.environ["AIA_OPENCODE_DB"])
        con.executescript("""
        CREATE TABLE session_v2(id TEXT PRIMARY KEY, title TEXT, metadata TEXT, directory TEXT, agent TEXT, model TEXT,
          cost REAL, tokens_input INTEGER, tokens_output INTEGER, tokens_reasoning INTEGER, tokens_cache_read INTEGER,
          tokens_cache_write INTEGER, time_created INTEGER, time_updated INTEGER, idle_outcome TEXT);
        CREATE TABLE session_message(id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,
          time_created INTEGER, time_updated INTEGER, data TEXT);
        """)
        con.execute("INSERT INTO session_v2(id,title,metadata,directory,time_created,time_updated) VALUES(?,?,?,?,?,?)",
                    (self.SID, "oc-role", '{"role":"oc-role"}', self.project,
                     int((S0 - 3600) * 1000), int((S0 + 3600) * 1000)))
        con.commit()
        con.close()

    def msg(self, mid, typ, seq, at, data):
        con = sqlite3.connect(os.environ["AIA_OPENCODE_DB"])
        con.execute("INSERT INTO session_message VALUES(?,?,?,?,?,?,?)",
                    (mid, self.SID, typ, seq, int(at * 1000), int(at * 1000), json.dumps(data)))
        con.commit()
        con.close()

    def assistant(self, mid, seq, at, inp=1000, out=10, reasoning=0, cr=900, cw=0, model="big-pickle"):
        self.msg(mid, "assistant", seq, at, {
            "type": "assistant", "id": mid, "time": {"created": int(at * 1000)},
            "tokens": {"input": inp, "output": out, "reasoning": reasoning, "cache": {"read": cr, "write": cw}},
            "model": {"id": model, "providerID": "opencode"}})

    def compaction(self, mid, seq, at, reason="manual", status="completed"):
        self.msg(mid, "compaction", seq, at, {
            "type": "compaction", "id": mid, "time": {"created": int(at * 1000)}, "status": status, "reason": reason,
            "summary": "…"})

    def touched(self, at):
        con = sqlite3.connect(os.environ["AIA_OPENCODE_DB"])
        con.execute("UPDATE session_v2 SET time_updated=? WHERE id=?", (int(at * 1000), self.SID))
        con.commit()
        con.close()

    def run_rows(self, live=True, *args, limit=160000):
        wins = [{"tsession": "agents", "wid": "@1", "pid": 1}] if live else []
        with mock.patch.object(opencode, "windows", return_value=wins), \
                mock.patch.object(opencode, "session_usage", return_value={"window": {"limit": limit}}):
            return self.rows(*args)

    def test_tokens_window_compactions_and_model_come_from_the_database(self):
        self.bridge()
        self.assistant("msg-1", 2, S0 + 3600, inp=1500, out=10, reasoning=5, cr=1000, cw=100)
        self.compaction("cmp-1", 3, S0 + 3610, reason="manual")
        self.compaction("cmp-2", 4, S0 + 3620, reason="auto")
        self.compaction("cmp-failed", 5, S0 + 3630, reason="manual", status="failed")
        self.assistant("msg-2", 6, S0 + 3640, inp=500, out=20, reasoning=0, cr=1000, cw=0)
        x = self.run_rows(True)["oc-role"]
        self.assertEqual((x["harness"], x["alive"], x["tokens"], x["window"], x["pct"]),
                         ("opencode", True, 1500, 160000, 1))
        self.assertEqual(x["window_source"], "usage")
        self.assertEqual(stats.scan_opencode(config.load(), self.SID, S0)["model"], "opencode/big-pickle")
        self.assertEqual((x["compacts_today"], x["compacts_total"]),
                         ({"auto": 1, "manual": 1}, {"auto": 1, "manual": 1}))
        self.assertEqual(x["last_compact"], iso(S0 + 3620))
        self.assertEqual(x["mode"], "cli")
        self.assertIsNone(x["autocompact_pct"])
        self.assertEqual((x["thresholds_from"], x["warn"]), ("none", False))

    def test_window_override_and_tiers_from_session_settings(self):
        from aia import session_settings
        session_settings.opencode_set_value("oc-role", "window", 200000)
        session_settings.opencode_set_value("oc-role", "tiers", [20, 35, 50])
        self.assistant("msg-1", 2, S0 + 3600, inp=1500, out=10, cr=1000, cw=0)
        x = self.run_rows()["oc-role"]
        self.assertEqual((x["window"], x["window_source"], x["pct"], x["tiers"]),
                         (200000, "session", 1, "20 35"))

    def test_a_closed_role_is_listed_only_with_all_and_a_fresh_update(self):
        self.assistant("msg-1", 2, S0 + 3600)
        self.assertNotIn("oc-role", self.run_rows(False))
        self.assertIn("oc-role", self.run_rows(False, "--all"))
        self.touched(S0 - 9 * 86400)
        self.assertNotIn("oc-role", self.run_rows(False, "--all"))

    def test_text_row_and_summary_count_opencode_compactions(self):
        self.assistant("msg-1", 2, S0 + 3600, inp=8000, out=10, cr=8000, cw=0)
        self.compaction("cmp-1", 3, S0 + 3610, reason="manual")
        with mock.patch.object(opencode, "windows", return_value=[{"pane": "%1"}]), \
                mock.patch.object(opencode, "session_usage", return_value={"window": {"limit": 160000}}):
            out = self.run_stats()
        self.assertIn("oc-role", out)
        self.assertIn("16k 10%", out)
        self.assertIn("usage", out)
        self.assertIn("compactions today: auto 0, manual 1", out)


class RegistryIterated(Base):
    """`collect` takes the rows of every harness of the registry that has the `stats` capability."""

    def test_a_fake_harness_appears_in_the_stats_rows(self):
        from unittest import mock
        from aia import harness

        class Fake(harness.Harness):
            name = "fake"
            caps = frozenset({"stats"})

            def stats_rows(self, cfg, since, show_all, bridge, seen):
                return [{"name": "fk", "tokens": 5}]

        with mock.patch.dict(harness.REGISTRY, {"fake": Fake()}):
            self.assertIn("fk", [r["name"] for r in stats.collect(config.load(), S0, True)])
        self.assertNotIn("fk", [r["name"] for r in stats.collect(config.load(), S0, True)])
