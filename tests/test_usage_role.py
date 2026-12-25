"""usage spec — the agent (role) page: the reader's new fields, the numbers of one role, `/api/role`, the routing.
Synthetic transcripts only; no real data."""

from __future__ import annotations

import datetime
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from urllib.parse import quote

from test_usage import NOW, T0, Usage, ans, line, user
from test_usage_dashboard import Page

from aia import dashboard, usage

HOUR, DAY = 3600, 86400


def turn(t, mid, model="m-1", tools=(), **kw):
    """An answer with a model and tool calls (tool inputs carry text that must never be kept)."""
    r = ans(t, mid, **kw)
    r["message"]["model"] = model
    r["message"]["content"] += [{"type": "tool_use", "id": "tu-%s-%d" % (mid, i), "name": n, "input": {"command": "SECRET-INPUT"}}
                                for i, n in enumerate(tools)]
    return r


def boundary(t, how="manual", pre=500, post=50, uid=None):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": datetime.datetime.fromtimestamp(
        t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"), "uuid": uid or "cb-%d" % t, "content": "SECRET-COMPACT",
        "compactMetadata": {"trigger": how, "preTokens": pre, "postTokens": post, "preservedSegment": {"headUuid": "SECRET-UUID"}}}


V1 = """
CREATE TABLE files(path TEXT PRIMARY KEY, sid TEXT, side INTEGER, size INTEGER, mtime REAL,
  offset INTEGER, head_len INTEGER, head_hash TEXT, prev_ts REAL, pending TEXT, title TEXT, atitle TEXT);
CREATE TABLE events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL,
  waker TEXT, inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER);
CREATE INDEX ev_file ON events(file);
CREATE INDEX ev_ts ON events(ts);
"""


def make_database(version=1, schema=V1, events=()):
    """A database of an older (or unknown) schema version, with the given events from transcripts that no longer exist."""
    os.makedirs(os.path.dirname(usage.db_path()), exist_ok=True)
    con = sqlite3.connect(usage.db_path())
    con.executescript(schema)
    for mid, sid, ts, out in events:
        con.execute("INSERT INTO files(path,sid,side,size,mtime,offset,head_len,head_hash,title) VALUES(?,?,0,1,1,1,0,'',?)",
                    ("/gone/%s.jsonl" % sid, sid, "old-role"))
        con.execute("INSERT INTO events VALUES(?,?,?,0,?,NULL,'user',0,?,0,0,0)", (mid, "/gone/%s.jsonl" % sid, sid, ts, out))
    con.execute("PRAGMA user_version = %d" % version)
    con.commit()
    con.close()


def title(name):
    return {"type": "custom-title", "customTitle": name}


class RoleCase(Usage):
    def view(self, name="r", days=14, **kw):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.role_view(con, name, days, tz=usage.parse_tz("UTC"), tz_spec="UTC", **kw)
        finally:
            con.close()

    def rows(self, sql):
        con = sqlite3.connect(usage.db_path())
        try:
            return con.execute(sql).fetchall()
        finally:
            con.close()


class Reader(RoleCase):
    def test_the_model_and_the_tools_are_read_and_no_text(self):
        self.put("s", [title("r"), turn(T0, "a", model="opus-x", tools=("Bash", "Read")), turn(T0 + 10, "b", tools=("Bash",))])
        self.update()
        self.assertEqual(self.rows("SELECT mid,model FROM events ORDER BY ts"), [("a", "opus-x"), ("b", "m-1")])
        self.assertEqual(self.rows("SELECT name,COUNT(*) FROM toolcalls GROUP BY name ORDER BY name"), [("Bash", 2), ("Read", 1)])
        con = sqlite3.connect(usage.db_path())
        dump = "\n".join(con.iterdump())
        con.close()
        for secret in ("SECRET-INPUT", "SECRET-ANSWER", "SECRET-PROMPT"):     # (the file column holds paths, as before)
            self.assertNotIn(secret, dump)

    def test_a_tool_call_split_over_records_counts_once_and_is_not_lost(self):
        a = turn(T0, "a", tools=("Bash",))
        b = turn(T0, "a", tools=("Bash", "Edit"))        # the same answer again, now with a second call
        b["message"]["content"] = [x for x in b["message"]["content"] if x.get("type") == "tool_use"]
        self.put("s", [title("r"), a, b])
        self.update()
        self.assertEqual(self.rows("SELECT name FROM toolcalls ORDER BY name"), [("Bash",), ("Edit",)])
        self.assertEqual(len(self.events()), 1)

    def test_compactions_are_kept_as_numbers_only(self):
        self.put("s", [title("r"), turn(T0, "a"), boundary(T0 + 60, "auto", 900, 90), turn(T0 + 120, "b")])
        self.put("s", [boundary(T0 + 30, uid="side-one")], sub="agent-1")      # a sub-agent's own: not the role's
        self.update()
        self.assertEqual(self.rows("SELECT sid,how,pre,post FROM compacts"), [("s", "auto", 900, 90)])
        con = sqlite3.connect(usage.db_path())
        dump = "\n".join(con.iterdump())
        con.close()
        for secret in ("SECRET-COMPACT", "SECRET-UUID"):
            self.assertNotIn(secret, dump)

    def test_a_rewritten_file_drops_its_tools_and_compactions(self):
        p = self.put("s", [title("r"), turn(T0, "a", tools=("Bash",)), boundary(T0 + 5)])
        self.update()
        os.remove(p)
        self.put("s", [title("r"), turn(T0 + 1, "z", tools=("Read",))])
        self.update()
        self.assertEqual(self.rows("SELECT name FROM toolcalls"), [("Read",)])
        self.assertEqual(self.rows("SELECT * FROM compacts"), [])

    def test_a_transcript_trimmed_at_a_boundary_keeps_its_events(self):
        # `aia transcript archive` cuts the prefix before the last compact_boundary: the history read from it stays,
        # the tail is read again from its start and known message ids deduplicate themselves
        p = self.put("s", [title("r"), turn(T0, "a", tools=("Bash",)), boundary(T0 + 60),
                           turn(T0 + 120, "b", tools=("Read",))])
        self.update()
        with open(p, "rb") as f:
            data = f.read()
        i = data.rfind(b'"compact_boundary"')
        start = data.rfind(b"\n", 0, i) + 1
        with open(p, "wb") as f:
            f.write(data[start:])
        s = self.update()
        self.assertEqual((s["trimmed"], s["rewritten"]), (1, 0))
        self.assertEqual(self.rows("SELECT mid FROM events ORDER BY ts"), [("a",), ("b",)])
        self.assertEqual(self.rows("SELECT name FROM toolcalls ORDER BY name"), [("Bash",), ("Read",)])
        self.assertEqual(len(self.rows("SELECT cid FROM compacts")), 1)
        self.put("s", [turn(T0 + 180, "c", tools=("Edit",))])
        s = self.update()
        self.assertEqual((s["trimmed"], s["events"]), (0, 1))
        self.assertEqual(self.rows("SELECT mid FROM events ORDER BY ts"), [("a",), ("b",), ("c",)])

    def test_rebuild_gives_what_the_updates_gave(self):
        self.put("s", [title("r"), turn(T0, "a", tools=("Bash",), out=3)])
        self.update()
        self.put("s", [boundary(T0 + 9), turn(T0 + 20, "b", tools=("Read",), cw=7)])
        self.update()
        q = "SELECT (SELECT group_concat(mid||model,',') FROM events), (SELECT group_concat(name) FROM toolcalls), (SELECT count(*) FROM compacts)"
        before = self.rows(q)
        self.update(rebuild=True)
        self.assertEqual(self.rows(q), before)

    def test_the_state_of_the_database_is_seen_and_not_created_by_looking(self):
        self.assertEqual(usage.db_state(), "missing")
        self.assertFalse(os.path.exists(usage.db_path()))
        make_database(1)
        self.assertEqual(usage.db_state(), "old")
        os.remove(usage.db_path())
        make_database(99)
        self.assertEqual(usage.db_state(), "stale")
        os.remove(usage.db_path())
        self.put("s", [title("r"), turn(T0, "a")])
        self.update()
        self.assertEqual(usage.db_state(), "ok")

    def test_the_previous_schema_is_migrated_in_place_and_the_history_stays(self):
        make_database(1, events=[("gone-1", "deleted-session", T0, 7)])      # its transcript is not on the disk any more
        self.assertEqual(usage.db_state(), "old")
        self.put("s", [title("r"), turn(T0 + 50, "new-1", model="opus-x", tools=("Bash",))])
        s = self.update()
        self.assertEqual(usage.db_state(), "ok")
        self.assertEqual(self.rows("SELECT mid,out,model FROM events ORDER BY ts"), [("gone-1", 7, None), ("new-1", 0, "opus-x")])
        self.assertEqual(self.rows("SELECT name FROM toolcalls"), [("Bash",)])
        self.assertEqual(self.view("old-role")["feed"]["rows"][0]["model"], None)
        self.update()                                     # and again: nothing breaks, nothing is lost
        self.assertEqual(len(self.events()), 2)

    def test_a_migration_that_stopped_half_way_can_be_run_again(self):
        make_database(1, events=[("gone-1", "d", T0, 7)])
        con = sqlite3.connect(usage.db_path())
        con.execute("ALTER TABLE events ADD COLUMN model TEXT")        # the column is there, the version is not
        con.commit()
        con.close()
        self.update()
        self.assertEqual((usage.db_state(), len(self.events())), ("ok", 1))

    def test_an_unknown_version_is_still_started_over(self):
        make_database(99, events=[("gone-1", "d", T0, 7)])
        self.put("s", [title("r"), turn(T0, "a")])
        self.update()
        self.assertEqual([e[0] for e in self.events()], ["a"])

    def test_only_if_stale_leaves_a_good_database_and_rebuilds_a_stale_one(self):
        self.put("s", [title("r"), turn(T0, "a")])
        self.update()
        make_extra = sqlite3.connect(usage.db_path())
        make_extra.execute("DELETE FROM events")
        make_extra.commit()
        make_extra.close()
        usage.update(rebuild=True, only_if_stale=True)                  # the other process was first: nothing to do
        self.assertEqual(self.events(), [])
        con = sqlite3.connect(usage.db_path())
        con.execute("PRAGMA user_version = 99")
        con.commit()
        con.close()
        usage.update(rebuild=True, only_if_stale=True)
        self.assertEqual([e[0] for e in self.events()], ["a"])


class Feed(RoleCase):
    def test_a_turn_carries_time_cause_idle_tokens_model_context(self):
        self.put("s", [title("r"), turn(T0, "a", model="opus-x", inp=1, out=2, cw=30, cw5m=4, cr=500),
                       user("peer"), turn(T0 + 2 * HOUR, "b", model="opus-y", inp=3, out=1, cw=5, cr=100)])
        self.update()
        feed = self.view()["feed"]
        self.assertEqual((feed["total"], feed["offset"], feed["limit"]), (2, 0, 100))
        b, a = feed["rows"]                                   # newest first
        self.assertEqual((b["t"], b["cause"], b["idle"], b["cold"], b["model"], b["ctx"], b["session"]),
                         (int(T0 + 2 * HOUR), "mailbox", 2 * HOUR, "1-6h", "opus-y", 3 + 5 + 100, "s"))
        self.assertEqual(b["tokens"], {"input": 3, "output": 1, "cache_write_1h": 5, "cache_write_5m": 0, "cache_read": 100})
        self.assertEqual((a["cause"], a["idle"], a["cold"], a["ctx"]), ("new-session", None, "new-session", 1 + 30 + 4 + 500))
        self.assertEqual(a["tokens"]["cache_write_5m"], 4)

    def test_the_feed_has_no_text_and_no_path(self):
        self.put("s", [title("r"), user("human"), turn(T0, "a", tools=("Bash",)), boundary(T0 + 1)])
        self.put("s", [turn(T0 + 5, "sub1")], sub="agent-7")
        self.update()
        blob = json.dumps(self.view())
        for secret in ("SECRET", self.tmp, ".jsonl", "projects"):
            self.assertNotIn(secret, blob)

    def test_pages_of_a_hundred(self):
        self.put("s", [title("r")] + [ans(T0 + i * 10, "m%03d" % i) for i in range(250)])
        self.update()
        seen = []
        for off, n in ((0, 100), (100, 100), (200, 50), (250, 0), (10 ** 6, 0)):
            f = self.view(offset=off)["feed"]
            self.assertEqual((f["total"], len(f["rows"])), (250, n))
            seen += [r["t"] for r in f["rows"]]
        self.assertEqual(seen, sorted(seen, reverse=True))
        self.assertEqual(len(set(seen)), 250)

    def test_filters(self):
        self.put("s", [title("r"), ans(T0, "a"),                                    # new session
                       user("peer"), ans(T0 + 400, "b"),                           # mailbox wake, not cold
                       user("peer"), ans(T0 + 400 + 2 * HOUR, "c"),                # mailbox wake, cold
                       tool_result(), ans(T0 + 400 + 2 * HOUR + 5, "d"),           # tool-wait, short
                       tool_result(), ans(T0 + 400 + 2 * HOUR + 9, "f"),           # and another
                       user("human"), ans(T0 + 400 + 2 * HOUR + 5 + 7 * HOUR, "e")])  # user, cold
        self.update()
        self.assertEqual(self.view()["feed"]["total"], 6)
        self.assertEqual(sorted({r["cause"] for r in self.view()["feed"]["rows"]}), ["mailbox", "new-session", "tool-wait", "user"])
        self.assertEqual(self.view(cause="mailbox")["feed"]["total"], 2)
        self.assertEqual(self.view(cause="tool-wait")["feed"]["total"], 2)
        self.assertEqual(self.view(cause="new-session")["feed"]["total"], 1)
        self.assertEqual(self.view(cause="user", cold=True)["feed"]["total"], 1)
        self.assertEqual(self.view(cold=True)["feed"]["total"], 3)      # a, c, e
        self.assertEqual(self.view(cause="new-session", wake=True)["feed"]["total"], 0)
        self.assertEqual(self.view(wake=True)["feed"]["total"], 3)      # b, c, e: a session start is not a wake-up
        self.assertEqual(self.view(cause="mailbox", wake=True, cold=True)["feed"]["total"], 1)
        self.assertEqual(self.view(cause="nobody")["feed"]["total"], 0)

    def test_the_period_filter(self):
        self.put("s", [title("r"), ans(NOW - 20 * DAY, "old"), ans(NOW - 2 * DAY, "new")])
        self.update()
        self.assertEqual(self.view(days=7)["feed"]["total"], 1)
        self.assertEqual(self.view(days=30)["feed"]["total"], 2)

    def test_the_feed_is_the_parent_only_and_part_feed_is_only_the_feed(self):
        self.put("s", [title("r"), ans(T0, "a")])
        self.put("s", [ans(T0 + 5, "sub")], sub="agent-1")
        self.update()
        self.assertEqual(self.view()["feed"]["total"], 1)
        part = self.view(part="feed")
        self.assertEqual(sorted(part), ["days", "feed", "generated", "generated_at", "role", "tz"])

    def test_an_empty_and_an_unknown_role(self):
        self.put("s", [title("r"), ans(T0, "a")])
        self.update()
        for name in ("nobody", ""):
            v = self.view(name)
            self.assertEqual(v["feed"], {"total": 0, "offset": 0, "limit": 100, "rows": []})
            self.assertEqual((v["summary"]["requests"], v["sessions"], v["tools"], v["compacts"], v["context"]), (0, [], [], [], []))
            self.assertEqual(len(v["hourly"]), 24)
            self.assertTrue(v["daily"])
        self.assertEqual(self.view(usage.UNNAMED)["feed"]["total"], 0)

    def test_a_session_without_a_name_is_the_unnamed_role(self):
        self.put("s", [ans(T0, "a")])
        self.update()
        self.assertEqual(self.view(usage.UNNAMED)["feed"]["total"], 1)

    def test_the_name_is_a_parameter_never_sql(self):
        self.put("s", [title("r"), ans(T0, "a")])
        self.update()
        for evil in ("x' OR '1'='1", "r' --", "%", "r\" OR 1=1 --", "x') OR ('1'='1"):
            self.assertEqual(self.view(evil)["feed"]["total"], 0, evil)
        self.assertEqual(self.view("r")["feed"]["total"], 1)

    def test_the_role_with_a_hostile_name_is_found(self):
        name = "<script>alert(1)</script>"
        self.put("s", [title(name), ans(T0, "a")])
        self.update()
        self.assertEqual(self.view(name)["feed"]["total"], 1)


def tool_result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": "SECRET-OUTPUT"}]}}


class Numbers(RoleCase):
    def test_what_woke_the_role_is_counted_as_on_the_home_page(self):
        self.put("s", [title("r"), ans(T0, "a"),                                 # session start
                       user("peer"), ans(T0 + 400, "b"),                          # mailbox wake
                       tool_result(), ans(T0 + 1000, "c"),                        # a long wait for a tool: tool-wait on both
                       tool_result(), ans(T0 + 1010, "d"),                        # goes on
                       user("human"), ans(T0 + 1020, "e")])                       # a user turn after 10 s: not a wake-up
        self.update()
        home = [r for r in self.report()["roles"] if r["role"] == "r"][0]
        v = self.view()
        self.assertEqual(v["causes"], {"new-session": 1, "mailbox": 1, "tool-wait": 1})
        self.assertEqual(v["causes"], home["causes"])
        self.assertEqual(v["continuations"], 2)

    def test_a_sub_agent_without_its_parent_transcript_is_unnamed_on_both_pages(self):
        self.put("s", [title("named"), ans(T0, "a", out=10)])
        self.put("lost", [ans(T0 + 5, "x", out=30)], sub="agent-9")           # no transcript of the parent "lost"
        self.update()
        rep = self.report()
        un = [r for r in rep["roles"] if r["role"] == usage.UNNAMED][0]
        nm = [r for r in rep["roles"] if r["role"] == "named"][0]
        v, n = self.view(usage.UNNAMED), self.view("named")
        w = usage.weights()
        self.assertAlmostEqual(v["summary"]["eq_subagents"], 30 * w["out"])
        total = v["summary"]["eq"] + v["summary"]["eq_subagents"] + n["summary"]["eq"] + n["summary"]["eq_subagents"]
        self.assertAlmostEqual(un["share_pct"], 100 * (v["summary"]["eq"] + v["summary"]["eq_subagents"]) / total)
        self.assertAlmostEqual(nm["share_pct"], 100 * (n["summary"]["eq"] + n["summary"]["eq_subagents"]) / total)
        self.assertEqual(v["subagents"][0]["agent"], "sub-agent 1 of lost")

    def test_one_zone_for_the_feed_the_sessions_and_the_compactions(self):
        t = (NOW // DAY) * DAY - DAY + 22 * HOUR + 125                   # 22:02:05 UTC yesterday
        self.put("s", [title("r"), ans(t, "a"), boundary(t + 60)])
        self.put("s", [ans(t + 30, "sub")], sub="agent-1")
        self.update()
        for spec, hh in (("UTC", "22"), ("+03:00", "01"), ("-0530", "16")):
            con = sqlite3.connect(usage.db_path())
            try:
                v = usage.role_view(con, "r", 14, tz=usage.parse_tz(spec), tz_spec=spec)
            finally:
                con.close()
            ats = [v["feed"]["rows"][0]["at"], v["sessions"][0]["first_at"], v["sessions"][0]["last_at"], v["compacts"][0]["at"],
                   v["subagents"][0]["first_at"], v["context_span"][0]]
            for a in ats:
                self.assertRegex(a, r"^\d\d-\d\d %s:\d\d:\d\d$" % hh, (spec, a))
            self.assertTrue(v["feed"]["rows"][0]["at"].endswith(":02:05" if spec != "-0530" else ":32:05"))
            self.assertTrue(v["generated_at"])

    def test_sub_agents_are_numbered_in_their_session_by_start_over_the_whole_history(self):
        self.put("s", [title("r"), ans(T0, "a")])
        self.put("s", [ans(NOW - 20 * DAY, "old", out=1)], sub="agent-a")        # outside a week, but it was the first
        self.put("s", [ans(T0 + 10, "n1", out=5)], sub="agent-b")
        self.put("s", [ans(T0 + 20, "n2", out=9)], sub="agent-c")
        self.put("t", [title("r"), ans(T0 + 30, "b")])
        self.put("t", [ans(T0 + 40, "t1", out=2)], sub="agent-d")
        self.update()
        v = self.view(days=7)
        self.assertEqual({x["agent"] for x in v["subagents"]}, {"sub-agent 2 of s", "sub-agent 3 of s", "sub-agent 1 of t"})
        self.assertTrue(all(x["first_at"] for x in v["subagents"]))
        self.assertNotIn("agent-", json.dumps([x["agent"] for x in v["subagents"]]).replace("sub-agent", ""))

    def test_summary_splits_the_parent_and_its_sub_agents(self):
        self.put("s1", [title("r"), ans(T0, "a", inp=10, out=2, cr=100), ans(T0 + 10, "b", out=1)])
        self.put("s2", [title("r"), ans(T0 + 20, "c", out=4)])
        self.put("s1", [ans(T0 + 5, "x", out=100)], sub="agent-1")
        self.put("s1", [ans(T0 + 6, "y", out=40)], sub="agent-2")
        self.put("o", [title("other"), ans(T0, "z", out=999)])
        self.update()
        v = self.view()
        w = usage.weights()
        s = v["summary"]
        self.assertEqual((s["requests"], s["subagent_requests"], s["sessions"]), (3, 2, 2))
        self.assertEqual(s["tokens"], {"input": 10, "output": 7, "cache_write_1h": 0, "cache_write_5m": 0, "cache_read": 100})
        self.assertAlmostEqual(s["eq"], 10 + 7 * w["out"] + 100 * w["cr"])
        self.assertAlmostEqual(s["eq_subagents"], 140 * w["out"])
        self.assertEqual(sorted((x["agent"], x["requests"], x["session"]) for x in v["subagents"]), [("sub-agent 1 of s1", 1, "s1"), ("sub-agent 2 of s1", 1, "s1")])
        self.assertEqual(v["subagents"][0]["agent"], "sub-agent 1 of s1")      # the costlier first
        self.assertEqual(v["subagents_total"], 2)
        self.assertEqual({x["session"]: x["requests"] for x in v["sessions"]}, {"s1": 2, "s2": 1})
        self.assertAlmostEqual([x for x in v["sessions"] if x["session"] == "s1"][0]["eq_subagents"], 140 * w["out"])
        self.assertEqual(v["causes"], {"new-session": 2})            # b went on after 10 s: not a wake-up
        self.assertEqual(v["continuations"], 1)

    def test_the_days_and_the_hours_add_up_to_the_total(self):
        base = NOW - 2 * DAY
        self.put("s", [title("r")] + [ans(base + i * 5000, "m%d" % i, out=i + 1) for i in range(30)])
        self.put("s", [ans(base + 100, "sub", out=50)], sub="agent-1")
        self.update()
        v = self.view()
        self.assertAlmostEqual(sum(d["eq"] for d in v["daily"]), v["summary"]["eq"])
        self.assertAlmostEqual(sum(d["eq_subagents"] for d in v["daily"]), v["summary"]["eq_subagents"])
        self.assertAlmostEqual(sum(h["eq"] for h in v["hourly"]), v["summary"]["eq"])
        self.assertEqual(sum(d["requests"] for d in v["daily"]), 30)
        self.assertEqual([h["hour"] for h in v["hourly"]], list(range(24)))
        days = [d["day"] for d in v["daily"]]
        self.assertEqual(days, sorted(set(days)))
        self.assertEqual(len(days), 15)                       # a fortnight and today: empty days are there too

    def test_the_token_flow_series_folds_into_hours_or_six_hours(self):
        h0 = (NOW // DAY) * DAY - DAY                          # midnight UTC yesterday
        self.put("s", [title("r"), ans(h0 + 60, "a", inp=1, out=2, cw=3, cw5m=4, cr=10),
                       ans(h0 + 1000, "b", inp=1, out=1, cw=0, cr=30),          # same hour, another quarter
                       ans(h0 + HOUR + 5, "c", inp=0, out=5, cw=0, cr=0),       # next hour, nothing prompted
                       ans(h0 + 5 * HOUR, "d", inp=2, out=1, cw=2, cr=6)])
        self.put("s", [ans(h0 + 70, "sub", inp=99, out=99, cr=99)], sub="agent-1")   # a sub-agent is not in the flow
        self.update()
        v = self.view(days=2)
        self.assertEqual([x["t"] for x in v["series"]], [h0, h0 + HOUR, h0 + 5 * HOUR])
        a, b, c = v["series"]
        self.assertEqual((a["input"], a["output"], a["cache_write"], a["cache_read"]), (2, 3, 7, 40))
        self.assertAlmostEqual(a["hit"], 40 / 49)
        self.assertEqual((b["output"], b["hit"]), (5, None))
        self.assertAlmostEqual(c["hit"], 6 / 10)
        w = self.view(days=7)["series"]                        # six-hour buckets
        self.assertEqual([x["t"] for x in w], [h0])
        self.assertEqual((w[0]["input"], w[0]["output"], w[0]["cache_write"], w[0]["cache_read"]), (4, 9, 9, 46))
        self.assertAlmostEqual(w[0]["hit"], 46 / 59)
        self.assertEqual(self.view("nobody")["series"], [])

    def test_the_zone_moves_the_hours(self):
        t = (NOW // DAY) * DAY - DAY + 22 * HOUR              # 22:00 UTC yesterday
        self.put("s", [title("r"), ans(t, "a", out=1)])
        self.update()
        con = sqlite3.connect(usage.db_path())
        try:
            hours = lambda spec: [h["hour"] for h in usage.role_view(con, "r", 14, tz=usage.parse_tz(spec), tz_spec=spec)["hourly"] if h["eq"]]
        finally:
            pass
        self.assertEqual(hours("UTC"), [22])
        self.assertEqual(hours("+03:00"), [1])
        self.assertEqual(hours("-0530"), [16])                 # a zone off by half an hour keeps its hour
        con.close()

    def test_the_context_grows_over_the_run_and_is_thinned(self):
        self.put("s", [title("r")] + [ans(T0 + i * 7, "m%04d" % i, cr=i) for i in range(1002)])
        self.update()
        pts = self.view()["context"][0]["points"]
        self.assertLessEqual(len(pts), usage.CTX_POINTS + 1)
        self.assertGreater(len(pts), usage.CTX_POINTS // 2)
        self.assertEqual(pts[0][1], 0)
        self.assertEqual(pts[-1][1], 1001)                      # the last answer is always there
        self.assertEqual([p[0] for p in pts], sorted(p[0] for p in pts))

    def test_only_the_newest_sessions_are_drawn(self):
        for i in range(usage.CTX_SESSIONS + 3):
            self.put("s%d" % i, [title("r"), ans(T0 + i * 100, "m%d" % i)])
        self.update()
        ctx = self.view()["context"]
        self.assertEqual(len(ctx), usage.CTX_SESSIONS)
        self.assertEqual(ctx[0]["session"], "s%d" % (usage.CTX_SESSIONS + 2))

    def test_the_tools_and_the_compactions(self):
        self.put("s", [title("r"), turn(T0, "a", tools=("Bash", "Bash", "Read")), boundary(T0 + 10, "manual", 800, 80),
                       turn(T0 + 20, "b", tools=("Bash",)), boundary(T0 + 30, "auto", 700, 70)])
        self.put("o", [title("other"), turn(T0, "z", tools=("Edit",)), boundary(T0 + 1)])
        self.update()
        v = self.view()
        self.assertEqual(v["tools"], [{"name": "Bash", "calls": 3}, {"name": "Read", "calls": 1}])
        self.assertEqual(v["compacts_total"], 2)
        self.assertEqual([(c["how"], c["before"], c["after"], c["session"]) for c in v["compacts"]],
                         [("auto", 700, 70, "s"), ("manual", 800, 80, "s")])

    def test_the_models(self):
        self.put("s", [title("r"), turn(T0, "a", model="x"), turn(T0 + 1, "b", model="x"), ans(T0 + 2, "c")])
        self.update()
        self.assertEqual(self.view()["models"], [{"model": "x", "requests": 2}, {"model": "(unknown)", "requests": 1}])


class Large(RoleCase):
    def test_a_huge_role_is_summed_and_paged_in_the_database_not_in_memory(self):
        n = 6000
        recs = [title("big")] + [turn(T0 + i * 3, "m%05d" % i, tools=("Bash",), cr=i) for i in range(n)]
        self.put("s", recs)
        self.update()
        stmts = []
        con = sqlite3.connect(usage.db_path())
        con.set_trace_callback(stmts.append)
        v = usage.role_view(con, "big", 14, offset=2000, tz=usage.parse_tz("UTC"), tz_spec="UTC")
        con.close()
        self.assertEqual((v["feed"]["total"], len(v["feed"]["rows"])), (n, 100))
        self.assertEqual(v["summary"]["requests"], n)
        self.assertEqual(v["tools"], [{"name": "Bash", "calls": n}])
        self.assertLess(len(json.dumps(v)), 120000)            # the answer does not grow with the role
        rowwise = [s for s in stmts if "FROM events" in s and "GROUP BY" not in s and "COUNT(" not in s]
        self.assertTrue(rowwise)
        for s in rowwise:                                       # a statement that returns events one by one is bounded or per session
            self.assertTrue("LIMIT" in s or "ORDER BY ts" in s and "sid=" in s, s)


class Api(Page, RoleCase):
    def setUp(self):
        super().setUp()
        dashboard._rebuild["error"] = ""

    def api(self, srv, query, host=None, headers=None):
        status, h, body = self.get(srv, "/api/role" + query, host=host, headers=headers)
        return status, h, body

    def test_the_answer_is_json_and_nosniff(self):
        self.put("s", [title("r"), turn(T0, "a", tools=("Bash",))])
        srv = self.serve(update_every=0)
        status, h, body = self.api(srv, "?name=r&days=14")
        self.assertEqual(status, 200)
        self.assertEqual(h["Content-Type"].split(";")[0], "application/json")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.assertEqual(h["Cache-Control"], "no-store")
        v = json.loads(body)
        self.assertEqual((v["role"], v["feed"]["total"], v["tools"]), ("r", 1, [{"name": "Bash", "calls": 1}]))

    def test_the_query_is_read_by_name(self):
        self.put("s", [title("a b&c=d"), ans(T0, "a")])
        srv = self.serve(update_every=0)
        v = json.loads(self.api(srv, "?name=" + quote("a b&c=d", safe="") + "&days=7&cold=1&offset=0&cause=new-session")[2])
        self.assertEqual(v["feed"]["total"], 1)
        v = json.loads(self.api(srv, "?name=" + quote("a b&c=d", safe="") + "&part=feed&cause=mailbox")[2])
        self.assertEqual(v["feed"]["total"], 0)

    def test_a_role_named_like_html_cannot_break_the_answer(self):
        name = "<script>alert(1)</script>"
        self.put("s", [title(name), ans(T0, "a")])
        srv = self.serve(update_every=0)
        status, h, body = self.api(srv, "?name=" + quote(name, safe=""))
        self.assertEqual(status, 200)
        self.assertNotIn("<", body)
        self.assertEqual(json.loads(body)["role"], name)

    def test_missing_or_bad_parameters_are_400_json(self):
        self.put("s", [title("r"), ans(T0, "a")])
        srv = self.serve(update_every=0)
        for q in ("", "?days=7", "?name=", "?name=r&days=x", "?name=r&days=0", "?name=r&days=367", "?name=r&days=9999", "?name=r&offset=-1",
                  "?name=r&offset=abc", "?name=r&part=zzz", "?name=" + "x" * 300, "?name=r&cause=" + "y" * 100):
            status, h, body = self.api(srv, q)
            self.assertEqual(status, 400, q)
            self.assertEqual(h["Content-Type"].split(";")[0], "application/json")
            self.assertIn("error", json.loads(body))

    def test_a_foreign_host_and_a_foreign_site_get_403_and_no_work(self):
        self.put("s", [title("r"), ans(T0, "a")])
        srv = self.serve(update_every=0)
        self.assertEqual(self.api(srv, "?name=r&days=366")[0], 200)
        self.assertEqual(self.api(srv, "?name=r", host="evil.example")[0], 403)
        self.assertEqual(self.api(srv, "?name=r", host="127.0.0.1:1")[0], 403)
        for hdr in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "same-site"}):
            status, _, body = self.api(srv, "?name=r", headers=hdr)
            self.assertEqual(status, 403, hdr)
            self.assertNotIn("feed", body)
        self.assertEqual(self.api(srv, "?name=r", headers={"Sec-Fetch-Site": "same-origin"})[0], 200)
        self.assertEqual(self.api(srv, "?name=r", headers={"Origin": "http://localhost:%d" % srv.server_address[1]})[0], 200)

    def test_a_same_site_navigation_may_open_the_page_but_never_the_api(self):
        self.put("s", [title("r"), ans(T0, "a")])
        srv = self.serve(update_every=0)
        nav = {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        self.assertEqual(self.get(srv, "/", headers=nav)[0], 200)
        status, _, body = self.api(srv, "?name=r", headers=nav)
        self.assertEqual(status, 403)
        self.assertNotIn("feed", body)
        for hdr in ({"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
                    {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
                                                      "Sec-Fetch-Dest": "document"}):
            self.assertEqual(self.api(srv, "?name=r", headers=hdr)[0], 403, hdr)
        self.assertEqual(self.api(srv, "?name=r", headers={"Sec-Fetch-Site": "none"})[0], 200)

    def test_too_many_parameters_are_a_400_not_a_crash(self):
        srv = self.serve(update_every=0)
        status, h, body = self.api(srv, "?name=r" + "&x=1" * 50)
        self.assertEqual(status, 400)
        self.assertEqual(h["Content-Type"].split(";")[0], "application/json")
        self.assertIn("error", json.loads(body))
        self.assertEqual(self.api(srv, "?name=r")[0], 200)

    def test_a_name_is_bounded_by_characters_not_bytes(self):
        srv = self.serve(update_every=0)
        ok, bad = "\U0001F600" * 200, "\U0001F600" * 201
        self.assertEqual(self.api(srv, "?name=" + quote(ok, safe=""))[0], 200)
        self.assertEqual(self.api(srv, "?name=" + quote(bad, safe=""))[0], 400)

    def test_an_allowed_host_name_may_ask(self):
        self.put("s", [title("r"), ans(T0, "a")])
        srv = self.serve(allow_hosts=["usage.localhost"], update_every=0)
        self.assertEqual(self.api(srv, "?name=r", host="usage.localhost")[0], 200)
        self.assertEqual(self.api(srv, "?name=r", host="evil.usage.localhost")[0], 403)

    def test_other_methods_and_paths(self):
        srv = self.serve()
        self.assertEqual(self.get(srv, "/api/other?name=r")[0], 404)
        self.assertEqual(self.get(srv, "/api/")[0], 404)
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1])
        c.request("POST", "/api/role?name=r", body=b"x")
        self.assertIn(c.getresponse().status, (501, 405))
        c.close()

    def test_an_empty_database_and_no_database(self):
        srv = self.serve(update_on_open=False)
        status, _, body = self.api(srv, "?name=r")
        self.assertEqual(status, 200)
        self.assertIn("note", json.loads(body))
        self.assertNotIn("feed", json.loads(body))
        srv = self.serve(update_every=0)
        self.assertEqual(json.loads(self.api(srv, "?name=r")[2])["feed"]["total"], 0)       # a database with nothing in it
        self.put("s", [title("other"), ans(T0, "a")])
        self.update()
        v = json.loads(self.api(srv, "?name=r")[2])
        self.assertEqual(v["feed"]["total"], 0)

    def test_the_api_reads_new_transcript_bytes_at_most_once_per_interval(self):
        self.put("s", [title("r"), ans(T0, "a")])
        srv = self.serve(update_every=3600)
        self.assertEqual(json.loads(self.api(srv, "?name=r")[2])["feed"]["total"], 1)
        self.put("s", [ans(T0 + 5, "b")])
        self.assertEqual(json.loads(self.api(srv, "?name=r")[2])["feed"]["total"], 1)   # not read again yet
        srv._last_update = None
        self.assertEqual(json.loads(self.api(srv, "?name=r")[2])["feed"]["total"], 2)

    def test_an_error_gives_a_plain_json_500_without_details(self):
        srv = self.serve()
        with unittest.mock.patch.object(dashboard, "role_data", side_effect=RuntimeError("SECRET /x/y.jsonl")):
            status, h, body = self.api(srv, "?name=r")
        self.assertEqual(status, 500)
        self.assertNotIn("SECRET", body)
        self.assertEqual(json.loads(body), {"error": "internal error"})

    def test_the_previous_schema_is_migrated_when_the_page_is_opened_and_nothing_is_lost(self):
        make_database(1, events=[("gone-1", "deleted-session", T0, 7)])
        self.put("s", [title("r"), turn(T0, "a", tools=("Bash",))])
        srv = self.serve(update_every=0)
        status, _, html = self.get(srv)
        self.assertEqual(status, 200)
        d = self.data(html)
        self.assertFalse(d.get("rebuilding"))
        self.assertEqual(sorted(x["role"] for x in d["periods"]["7"]["roles"]), ["old-role", "r"])
        v = json.loads(self.api(srv, "?name=old-role")[2])
        self.assertEqual(v["feed"]["total"], 1)
        self.assertEqual(usage.db_state(), "ok")

    def test_a_database_of_an_unknown_version_says_so_and_is_rebuilt(self):
        self.put("s", [title("r"), turn(T0, "a", tools=("Bash",))])
        make_database(99)
        srv = self.serve(update_every=0)
        status, _, html = self.get(srv)
        self.assertEqual(status, 200)                                 # not a 500
        status, _, body = self.api(srv, "?name=r")
        self.assertEqual(status, 200)
        t = dashboard._rebuild["thread"]
        if t is not None:
            t.join(30)
        self.assertEqual(usage.db_state(), "ok")
        v = json.loads(self.api(srv, "?name=r")[2])
        self.assertEqual((v["feed"]["total"], v["tools"]), (1, [{"name": "Bash", "calls": 1}]))
        self.assertTrue(self.data(self.get(srv)[2])["periods"])

    def test_while_it_is_rebuilt_the_page_and_the_api_say_so(self):
        self.put("s", [title("r"), ans(T0, "a")])
        make_database(99)
        gate = threading_event()
        real = usage.update

        def slow(*a, **k):
            gate.wait(20)
            return real(*a, **k)
        with unittest.mock.patch.object(usage, "update", side_effect=slow):
            srv = self.serve(update_every=0)
            d = self.data(self.get(srv)[2])
            self.assertIn("rebuilt", d["note"])
            self.assertTrue(d["rebuilding"])
            self.assertEqual(d["periods"], {})
            api = json.loads(self.api(srv, "?name=r")[2])
            self.assertTrue(api["rebuilding"])
            self.assertIn("rebuilt", api["note"])
            self.assertTrue(dashboard.rebuilding())
            gate.set()
            dashboard._rebuild["thread"].join(30)
        self.assertFalse(dashboard.rebuilding())
        self.assertEqual(usage.db_state(), "ok")

    def test_no_update_never_starts_a_rebuild_or_a_migration(self):
        make_database(99)
        srv = self.serve(update_on_open=False)
        for ask in (lambda: self.data(self.get(srv)[2])["note"], lambda: json.loads(self.api(srv, "?name=r")[2])["note"]):
            self.assertIn("aia usage rebuild", ask())
        self.assertFalse(dashboard.rebuilding())
        self.assertEqual(usage.db_state(), "stale")                   # untouched
        os.remove(usage.db_path())
        make_database(1)
        self.assertIn("aia usage update", self.data(self.get(srv)[2])["note"])
        self.assertEqual(usage.db_state(), "old")

    def test_a_failed_rebuild_is_shown_and_not_started_again(self):
        self.put("s", [title("r"), ans(T0, "a")])
        make_database(99)
        calls = []

        def boom(*a, **k):
            calls.append(1)
            raise OSError(5, "Input/output error", "/home/x/SECRET-DIR/y.jsonl")
        with unittest.mock.patch.object(usage, "update", side_effect=boom):
            srv = self.serve(update_every=0)
            self.get(srv)
            dashboard._rebuild["thread"].join(10)
            notes = [self.data(self.get(srv)[2])["note"], json.loads(self.api(srv, "?name=r")[2])["note"]]
        for n in notes:
            self.assertIn("rebuild failed: Input/output error", n)
            self.assertIn("aia usage rebuild", n)
            self.assertNotIn("SECRET", n)
        self.assertEqual(len(calls), 1)

    def test_looking_at_a_missing_database_does_not_create_it(self):
        srv = self.serve(update_on_open=False)
        self.assertEqual(self.api(srv, "?name=r")[0], 200)
        self.assertFalse(os.path.exists(usage.db_path()))


def threading_event():
    import threading
    return threading.Event()


class Routing(unittest.TestCase):
    def test_the_page_routes_by_hash_and_builds_with_text_nodes_only(self):
        p = dashboard.PAGE
        self.assertIn("function go()", p)
        self.assertIn("hashchange", p)
        self.assertIn("/api/role?", p)
        self.assertIn("window.addEventListener(\"hashchange\",route)", p)
        self.assertIn('"role/"+encodeURIComponent(s.role)', p)
        self.assertIn('"/api/role?name="+encodeURIComponent(state.role)', p)
        self.assertIn("all turns", p)              # the feed shows wake-ups unless asked for every turn
        self.assertNotIn("innerHTML", p)
        self.assertNotIn("outerHTML", p)
        self.assertNotIn("insertAdjacentHTML", p)
        self.assertNotIn("document.write", p)
        self.assertNotIn("eval(", p)

    def run_state(self, calls):
        """Run the page's own parseHash/buildHash (the block between the URLSTATE markers) in node."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        block = re.search(r"/\*URLSTATE\*/(.*?)/\*END-URLSTATE\*/", dashboard.PAGE, re.S).group(1)
        prog = block + "\nvar calls=JSON.parse(require('fs').readFileSync(0,'utf8'));" \
            "console.log(JSON.stringify(calls.map(function(c){return c[0]==='p'?parseHash(c[1]):buildHash(c[1])})));"
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.js")
            with open(path, "w") as f:
                f.write(prog)
            r = subprocess.run([node, path], input=json.dumps(calls), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    DEFAULT = {"role": None, "days": "14", "offset": 0, "cause": "", "cold": False, "wake": True}

    def test_the_address_holds_the_state_and_gives_it_back(self):
        states = [
            dict(self.DEFAULT),
            dict(self.DEFAULT, days="7"),
            dict(self.DEFAULT, role="ai-most", days="30"),
            dict(self.DEFAULT, role="a b/c?d&e=f#g%h <script>", days="7", offset=200, cause="mailbox", cold=True, wake=False),
            dict(self.DEFAULT, role="\u0440\u043e\u043b\u044c", cause="tool-wait"),
        ]
        hashes = self.run_state([["b", s] for s in states])
        self.assertEqual(hashes[0], "#/?days=14")
        self.assertEqual(hashes[2], "#/role/ai-most?days=30")
        self.assertEqual(hashes[3], "#/role/" + quote("a b/c?d&e=f#g%h <script>", safe="") + "?days=7&offset=200&cause=mailbox&cold=1&wake=0")
        self.assertEqual(len(set(hashes)), len(states))
        self.assertEqual(self.run_state([["p", h] for h in hashes]), states)       # F5 and a link in a new tab
        for h in hashes:
            self.assertNotRegex(h, r"[ <>\"']")

    def test_whatever_is_in_the_address_is_checked_against_a_white_list(self):
        D = self.DEFAULT
        cases = {
            "": D, "#": D, "#/": D, "#/?days=99": D, "#/?days=7": dict(D, days="7"), "#/?days=7;rm": D, "#garbage": D,
            "#/role/": D, "#/role/%E0%A4%A": D,                                       # empty, malformed escape
            "#/role/x?days=1e3&offset=-1&cause=A%27B&cold=yes&wake=maybe": dict(D, role="x", wake=True),
            "#/role/x?offset=12345678901": dict(D, role="x"),                         # too long a number
            "#/role/x?offset=007": dict(D, role="x", offset=7),
            "#/role/x?cause=" + "a" * 41: dict(D, role="x"),
            "#/role/x?cause=new-session&cold=1&wake=0&unknown=1&__proto__=1": dict(D, role="x", cause="new-session", cold=True, wake=False),
            "#/role/" + "y" * 201: D,
            "#/role/a%00b": D,
            "#/role/" + quote("\U0001F600" * 200, safe=""): dict(D, role="\U0001F600" * 200),     # 200 characters, 400 UTF-16 units
            "#/role/" + quote("\U0001F600" * 201, safe=""): D,
            "#/?offset=5&cause=mailbox&cold=1&wake=0": D,                              # the feed's parts mean nothing on the home page
            "#/role/x?days=14&days=7": dict(D, role="x", days="7"),
        }
        got = self.run_state([["p", h] for h in cases])
        for (h, want), g in zip(cases.items(), got):
            self.assertEqual(g, want, h)

    def test_the_policy_lets_the_page_ask_its_own_server_and_nobody_else(self):
        self.assertIn("connect-src 'self'", dashboard.CSP)
        self.assertIn("default-src 'none'", dashboard.CSP)
        self.assertNotRegex(dashboard.CSP, r"(?i)https?:|\*|data:.*connect|unsafe-eval")

    def test_the_page_script_has_valid_syntax(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        js = re.search(r"<script>(.*)</script>", dashboard.PAGE, re.S).group(1).replace("__DATA__", "{}")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "page.js")
            with open(path, "w") as f:
                f.write(js)
            r = subprocess.run([node, "--check", path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
