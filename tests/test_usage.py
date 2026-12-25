"""usage spec — the transcript reader and the numbers. Synthetic transcripts only; no real data."""

from __future__ import annotations

import datetime
import io
import json
import os
import sqlite3
import threading
import time
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import cli, usage

NOW = int(time.time())
T0 = NOW - 3 * 86400          # the base time of a fixture: three days ago


def iso(t: float) -> str:
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def line(rec: dict) -> str:
    return json.dumps(rec, separators=(",", ":")) + "\n"


def ans(t, mid, inp=0, out=0, cw=0, cr=0, cw5m=0, model=None):
    """An assistant record the way the transcript writes it; cw = 1 h cache write, cw5m = 5 min cache write."""
    m = {"id": mid, "content": [{"type": "text", "text": "SECRET-ANSWER"}],
         "usage": {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr,
                   "cache_creation_input_tokens": cw + cw5m,
                   "cache_creation": {"ephemeral_1h_input_tokens": cw, "ephemeral_5m_input_tokens": cw5m}}}
    if model is not None:
        m["model"] = model
    return {"type": "assistant", "timestamp": iso(t), "message": m}


def user(kind="human", text="SECRET-PROMPT"):
    return {"type": "user", "origin": {"kind": kind}, "message": {"content": text}}


def tool_result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": "SECRET-OUTPUT"}]}}


class Usage(Isolated):
    def setUp(self):
        super().setUp()
        os.environ["AIA_NOW"] = str(NOW)

    def tearDown(self):
        os.environ.pop("AIA_NOW", None)
        super().tearDown()

    def path(self, sid, sub=None):
        d = os.path.join(self.tmp, "projects", "SECRET-DIR")
        if sub:
            d = os.path.join(d, sid, "subagents")
            return os.path.join(d, sub + ".jsonl")
        return os.path.join(d, sid + ".jsonl")

    def put(self, sid, recs, sub=None, raw=None):
        p = self.path(sid, sub)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a") as f:
            f.write(raw if raw is not None else "".join(line(r) for r in recs))
        return p

    def update(self, rebuild=False):
        return usage.update(rebuild=rebuild)

    def report(self, days=14, tz="UTC"):
        con = sqlite3.connect(usage.db_path())
        try:
            return usage.compute(con, days, usage.parse_tz(tz), tz)
        finally:
            con.close()

    def role(self, rep, name):
        return [r for r in rep["roles"] if r["role"] == name][0]

    def events(self):
        con = sqlite3.connect(usage.db_path())
        try:
            return con.execute("SELECT mid,gap,waker FROM events ORDER BY ts, mid").fetchall()
        finally:
            con.close()


class Incremental(Usage):
    def test_second_update_reads_nothing(self):
        self.put("s1", [ans(T0, "m1", out=1), ans(T0 + 10, "m2", out=1)])
        a = self.update()
        self.assertEqual((a["read"], a["events"]), (1, 2))
        b = self.update()
        self.assertEqual((b["bytes"], b["read"], b["unchanged"], b["events"]), (0, 0, 1, 0))

    def test_an_append_reads_only_the_new_bytes(self):
        p = self.put("s1", [ans(T0, "m1", out=1)])
        self.update()
        size = os.path.getsize(p)
        self.put("s1", [ans(T0 + 10, "m2", out=1)])
        s = self.update()
        self.assertEqual(s["bytes"], os.path.getsize(p) - size)
        self.assertEqual(s["events"], 1)
        self.assertEqual(len(self.events()), 2)

    def test_gap_and_waker_survive_between_updates(self):
        self.put("s1", [ans(T0, "m1")])
        self.update()
        self.put("s1", [user("peer"), ans(T0 + 4000, "m2")])
        self.update()
        self.assertEqual(self.events(), [("m1", None, "unknown"), ("m2", 4000.0, "mailbox")])

    def test_what_woke_the_turn_survives_between_updates(self):
        self.put("s1", [ans(T0, "m1"), user("peer")])
        self.update()
        self.put("s1", [ans(T0 + 4000, "m2")])
        self.update()
        self.assertEqual(self.events()[1], ("m2", 4000.0, "mailbox"))

    def test_a_synthetic_placeholder_is_not_an_answer(self):
        ph = ans(T0 + 2000, "ph0", model="<synthetic>")        # «No response requested.» / «API Error: …» — zero usage
        self.put("s1", [ans(T0, "m1"), ph, user("peer"), ans(T0 + 4000, "m2")])
        s = self.update()
        self.assertEqual(s["events"], 2)                        # the placeholder makes no event
        self.assertEqual(self.events(), [("m1", None, "unknown"), ("m2", 4000.0, "mailbox")])   # it eats no gap and no waker

    def test_an_unfinished_last_line_is_left_for_the_next_update(self):
        whole = line(ans(T0, "m1", out=1))
        second = line(ans(T0 + 10, "m2", out=1))
        self.put("s1", None, raw=whole + second[:40])
        self.assertEqual(self.update()["events"], 1)
        self.put("s1", None, raw=second[40:])
        s = self.update()
        self.assertEqual(s["events"], 1)
        self.assertEqual([e[0] for e in self.events()], ["m1", "m2"])

    def test_a_rewritten_file_is_read_again_from_the_start(self):
        p = self.put("s1", [ans(T0, "m1", out=1), ans(T0 + 10, "m2", out=1)])
        self.update()
        os.remove(p)
        self.put("s1", [ans(T0 + 5, "x1", out=1), ans(T0 + 15, "x2", out=1), ans(T0 + 25, "x3", out=1)])
        s = self.update()
        self.assertEqual(s["rewritten"], 1)
        self.assertEqual([e[0] for e in self.events()], ["x1", "x2", "x3"])

    def test_a_truncated_file_drops_what_it_no_longer_holds(self):
        p = self.put("s1", [ans(T0, "m1", out=1), ans(T0 + 10, "m2", out=1)])
        self.update()
        with open(p, "w") as f:
            f.write(line(ans(T0, "m1", out=1)))
        s = self.update()
        self.assertEqual(s["rewritten"], 1)
        self.assertEqual([e[0] for e in self.events()], ["m1"])

    def test_a_file_cut_short_beyond_its_hashed_head_is_read_again(self):
        # the head hash covers the first 4096 bytes only; a cut that keeps them must still be seen as a cut
        recs = [ans(T0 + i, "m%d" % i, out=1) for i in range(60)]
        p = self.put("s1", recs)
        self.assertGreater(os.path.getsize(p), 8192)
        self.update()
        with open(p, "w") as f:
            f.write("".join(line(r) for r in recs[:40]))
        self.assertEqual(self.update()["rewritten"], 1)
        self.assertEqual(len(self.events()), 40)

    def test_a_message_seen_twice_counts_once(self):
        # a resumed session copies the old history into a new file; the same message id must not be paid twice
        self.put("s1", [ans(T0, "m1", out=7), ans(T0, "m1", out=7)])
        self.put("s2", [ans(T0, "m1", out=9), ans(T0 + 10, "m2", out=1)])   # the first copy read is the one that counts
        self.update()
        self.assertEqual([e[0] for e in self.events()], ["m1", "m2"])
        self.assertEqual(self.role(self.report(), usage.UNNAMED)["tokens"]["output"], 8)

    def test_rebuild_gives_the_same_numbers_as_updates(self):
        self.put("a", [{"type": "custom-title", "customTitle": "alpha"}, user("peer"), ans(T0, "a1", out=3, cw=100, cr=1000)])
        self.update()
        self.put("a", [user("human"), ans(T0 + 7200, "a2", out=2, cw=50, cr=2000), tool_result(), ans(T0 + 7300, "a3", out=1)])
        self.put("b", [{"type": "agent-name", "agentName": "beta"}, ans(T0 + 100, "b1", inp=5)])
        self.put("a", [ans(T0 + 7400, "s1", out=9)], sub="sub1")
        self.update()
        self.put("b", [user("peer"), ans(T0 + 100 + 400, "b2", out=4, cw5m=9)])
        self.update()
        incremental = (self.report(), self.events())
        rebuilt = self.update(rebuild=True)
        self.assertEqual(rebuilt["events"], 6)
        self.assertEqual((self.report(), self.events()), incremental)

    def test_a_database_of_another_schema_is_started_over(self):
        self.put("s1", [ans(T0, "m1", out=1)])
        self.update()
        con = sqlite3.connect(usage.db_path())
        con.execute("PRAGMA user_version = 99")
        con.commit()
        con.close()
        self.assertEqual(self.update()["events"], 1)
        self.assertEqual(len(self.events()), 1)

    def test_old_unknown_files_are_not_read_but_known_ones_are_followed(self):
        old = self.put("old", [ans(T0, "o1")])
        os.utime(old, (NOW - 90 * 86400, NOW - 90 * 86400))
        s = self.update()
        self.assertEqual((s["checked"], s["events"]), (0, 0))


class Safety(Usage):
    """A second process, a bad record or a vanished file must never cost the collected numbers."""

    def test_a_locked_database_is_not_a_stale_one(self):
        self.put("s1", [ans(T0, "m1", out=1)])
        self.update()
        blocker = sqlite3.connect(usage.db_path())
        blocker.execute("PRAGMA journal_mode=DELETE")     # in write-ahead mode a writer does not stop a reader: use the old mode
        blocker.execute("BEGIN EXCLUSIVE")
        self.addCleanup(blocker.close)
        with mock.patch.object(usage, "BUSY_TIMEOUT", 0.05):
            with self.assertRaises(sqlite3.OperationalError):
                usage.connect()
        blocker.rollback()
        self.assertEqual(len(self.events()), 1)

    def test_the_busy_timeout_is_read_from_the_package(self):
        # the split modules look BUSY_TIMEOUT up on `aia.usage`, so patching it there reaches every connection they open
        seen, real = [], sqlite3.connect

        def spy(*a, **k):
            seen.append(k.get("timeout"))
            return real(*a, **k)
        self.put("s1", [ans(T0, "m1", out=1)])
        self.update()
        with mock.patch.object(usage, "BUSY_TIMEOUT", 7), mock.patch("sqlite3.connect", spy):
            usage.connect().close()
            usage.db_state()
        self.assertEqual(set(seen), {7})

    def test_a_second_update_waits_and_does_not_wipe_the_database(self):
        self.put("s1", [ans(T0, "m1", out=1)])
        self.update()
        self.put("s2", [ans(T0, "m2", out=1)])
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        real = usage.scan

        def slow(*a, **k):
            entered.set()
            release.wait(10)
            return real(*a, **k)

        def second():
            usage.update(rebuild=True)
            done.set()

        with mock.patch.object(usage, "scan", slow):
            first = threading.Thread(target=usage.update)
            first.start()
            self.assertTrue(entered.wait(10))
            other = threading.Thread(target=second)
            other.start()
            self.assertFalse(done.wait(0.5))              # it waits for the first one ...
            self.assertEqual(len(self.events()), 1)       # ... and the database still holds what it held
            release.set()
            first.join(10)
            other.join(10)
        self.assertEqual(len(self.events()), 2)

    def test_without_waiting_a_busy_database_is_reported(self):
        with usage.locked():
            with self.assertRaises(usage.Busy):
                usage.update(wait=False)

    def test_a_record_of_the_wrong_shape_is_skipped_not_fatal(self):
        bad = [{"type": "assistant", "timestamp": 1700000000, "message": {"id": "n", "usage": {"output_tokens": 1}}},
               {"type": "assistant", "timestamp": iso(T0), "message": "text"},
               {"type": "assistant", "timestamp": iso(T0), "message": {"id": "u", "usage": {"output_tokens": "many"}}},
               {"type": "assistant", "timestamp": iso(T0), "message": {"id": "c", "usage": {
                   "cache_creation": "x", "cache_creation_input_tokens": [1]}}},
               {"type": "user", "message": "text", "isMeta": True}, {"type": "custom-title", "customTitle": 5}]
        self.put("s1", bad + [ans(T0 + 10, "ok", out=1)])
        s = self.update()
        self.assertEqual([e[0] for e in self.events() if e[0] == "ok"], ["ok"])
        self.assertEqual(s["skipped"], 0)

    def test_a_file_that_breaks_the_reader_is_skipped_and_the_rest_go_on(self):
        self.put("bad", [ans(T0, "boom", out=1)])
        self.put("good", [ans(T0, "fine", out=1)])
        real = usage.usage_of

        def picky(d):
            if (d.get("message") or {}).get("id") == "boom":
                raise RuntimeError("secret " + self.path("bad"))
            return real(d)

        with mock.patch.object(usage, "usage_of", picky):
            s = self.update()
        self.assertEqual((s["skipped"], s["events"]), (1, 1))
        self.assertEqual([e[0] for e in self.events()], ["fine"])

    def test_a_file_that_vanishes_during_the_update_is_not_fatal(self):
        p = self.put("s1", [ans(T0, "m1", out=1)])
        real = usage._head_hash

        def gone(path, n):
            os.remove(p)
            return real(path, n)

        with mock.patch.object(usage, "_head_hash", gone):
            s = self.update()
        self.assertEqual(s["skipped"], 1)

    def test_the_head_hash_of_a_missing_file_is_none(self):
        self.assertIsNone(usage._head_hash(os.path.join(self.tmp, "nope.jsonl"), 10))

    def test_errors_show_no_transcript_path(self):
        err = FileNotFoundError(2, "No such file or directory", "/home/someone/SECRET-DIR/x.jsonl")
        with mock.patch.object(usage, "update", side_effect=err):
            code, out, e = Cli.run_cli(self, "usage", "update")
        self.assertEqual(code, 1)
        self.assertNotIn("SECRET", out + e)
        self.assertNotIn("SECRET", usage.safe_error(err))

    def test_the_tail_is_read_in_pieces(self):
        self.put("s1", [ans(T0 + i, "m%d" % i, out=1) for i in range(50)])
        real_open = open

        class Guard:
            def __init__(self, f):
                self.f = f

            def read(self, *a):
                if not a or a[0] in (None, -1):
                    raise AssertionError("whole-file read")
                return self.f.read(*a)

            def __getattr__(self, name):
                return getattr(self.f, name)

            def __iter__(self):
                return iter(self.f)

            def __enter__(self):
                self.f.__enter__()
                return self

            def __exit__(self, *a):
                return self.f.__exit__(*a)

        def opener(path, *a, **k):
            f = real_open(path, *a, **k)
            return Guard(f) if str(path).endswith(".jsonl") else f

        with mock.patch("builtins.open", opener):
            self.assertEqual(self.update()["events"], 50)


class Weights(Usage):
    def test_the_weights_come_from_the_config(self):
        self.config({"usage": {"weights": {"output": 10, "cache_read": 0}}}, user=True)
        self.put("a", [{"type": "custom-title", "customTitle": "a"}, ans(T0, "a1", out=1, cr=1000)])
        self.put("b", [{"type": "custom-title", "customTitle": "b"}, ans(T0, "b1", inp=10)])
        self.update()
        rep = self.report()
        self.assertEqual(rep["weights"]["inp"], 1.0)
        self.assertEqual(rep["weights"]["out"], 10.0)
        self.assertAlmostEqual(self.role(rep, "a")["share_pct"], 50.0)     # 10 vs 10

    def test_a_bad_weight_falls_back_to_the_default(self):
        self.config({"usage": {"weights": {"output": "lots", "input": -1, "cache_read": True}}}, user=True)
        self.assertEqual(usage.weights(), usage.WEIGHTS)

    def test_a_cold_share_uses_the_weight_of_each_write_kind(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a"), ans(T0 + 7200, "b", cw5m=80)])
        self.update()
        r = self.role(self.report(), "r")
        self.assertAlmostEqual(r["share_pct"], 100.0)
        self.assertAlmostEqual(r["cold_share_pct"], 100.0)       # 80 x 1.25 of 80 x 1.25 (not 80 x 2.0 of 100)
        self.assertAlmostEqual(self.report()["total"]["cold"]["1-6h"]["share_pct"], 100.0)

    def test_the_zone_names_need_python_39(self):
        with mock.patch.dict("sys.modules", {"zoneinfo": None}):
            with self.assertRaises(ValueError) as c:
                usage.parse_tz("Europe/Berlin")
        self.assertIn("IANA zone names need Python 3.9+", str(c.exception))
        self.assertIn("local, UTC, +HH:MM", str(c.exception))


class Numbers(Usage):
    def session(self, sid, name, gap):
        """One named session: an answer, then another after `gap` seconds."""
        self.put(sid, [{"type": "custom-title", "customTitle": name}, ans(T0, sid + "1", cw=10), user("peer"),
                       ans(T0 + gap, sid + "2", cw=10)])

    def test_idle_boundaries(self):
        gaps = {"g299": 299, "g300": 300, "g3599": 3599, "g3600": 3600, "g21599": 21599, "g21600": 21600,
                "g86399": 86399, "g86400": 86400}
        for name, g in gaps.items():
            self.session(name, name, g)
        self.update()
        rep = self.report(30)
        r = {n: self.role(rep, n) for n in gaps}
        self.assertEqual([r[n]["wakes"] for n in gaps], [0, 1, 1, 1, 1, 1, 1, 1])
        self.assertEqual([r[n]["wakes_1h"] for n in gaps], [0, 0, 0, 1, 1, 1, 1, 1])
        self.assertEqual([r[n]["wakes_6h"] for n in gaps], [0, 0, 0, 0, 0, 1, 1, 1])
        kinds = {n: {k: v["n"] for k, v in r[n]["cold"].items() if v["n"] and k != "new-session"} for n in gaps}
        self.assertEqual(kinds["g3599"], {})
        self.assertEqual(kinds["g3600"], {"1-6h": 1})
        self.assertEqual(kinds["g21599"], {"1-6h": 1})
        self.assertEqual(kinds["g21600"], {"6-24h": 1})
        self.assertEqual(kinds["g86399"], {"6-24h": 1})
        self.assertEqual(kinds["g86400"], {">=24h": 1})
        # the first answer of every session is a cold start, with its own cache write
        self.assertEqual(r["g299"]["cold"]["new-session"], {"n": 1, "cache_write": 10})

    def test_a_cold_write_counts_both_cache_write_kinds(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a"), ans(T0 + 7200, "b", cw=30, cw5m=12)])
        self.update()
        self.assertEqual(self.role(self.report(), "r")["cold"]["1-6h"], {"n": 1, "cache_write": 42})

    def test_weights(self):
        # role a: 100 input + 10 output + 50 1h-write + 20 5m-write + 1000 read = 100 + 50 + 100 + 25 + 50 = 325
        # role b: 1 output = 5          sub-agent of a: 10 output = 50
        self.put("a", [{"type": "custom-title", "customTitle": "a"}, ans(T0, "a1", inp=100, out=10, cw=50, cw5m=20, cr=1000)])
        self.put("b", [{"type": "custom-title", "customTitle": "b"}, ans(T0, "b1", out=1)])
        self.put("a", [ans(T0, "s1", out=10)], sub="x")
        self.update()
        rep = self.report()
        self.assertAlmostEqual(self.role(rep, "a")["share_pct"], 100 * 375 / 380)
        self.assertAlmostEqual(self.role(rep, "b")["share_pct"], 100 * 5 / 380)
        self.assertEqual(rep["roles"][0]["role"], "a")

    def test_a_total_without_the_split_is_a_one_hour_write(self):
        rec = ans(T0, "m")
        rec["message"]["usage"] = {"cache_creation_input_tokens": 40}
        self.put("a", [{"type": "custom-title", "customTitle": "a"}, rec])
        self.update()
        self.assertAlmostEqual(self.role(self.report(), "a")["share_pct"], 100.0)
        self.assertEqual(self.role(self.report(), "a")["tokens"]["cache_write"], 40)

    def test_subagents_never_wake_anything_and_follow_the_parent(self):
        self.put("a", [{"type": "custom-title", "customTitle": "a"}, ans(T0, "a1")])
        self.put("a", [ans(T0 + 10, "s1", out=1), ans(T0 + 9000, "s2", out=1)], sub="x")
        self.update()
        r = self.role(self.report(), "a")
        self.assertEqual((r["wakes"], r["requests"], r["sessions"]), (0, 1, 1))

    def test_what_woke_the_session(self):
        recs = [{"type": "custom-title", "customTitle": "r"}, ans(T0, "m0")]
        t = T0
        for i, (rec, _) in enumerate([
                (user("human"), "user"), (user("peer"), "mailbox"), (user("task-notification"), "background"),
                ({"type": "system", "subtype": "scheduled_task_fire"}, "timer"), (user("none"), "unknown")], 1):
            t += 600
            recs += [rec, ans(t, "m%d" % i)]
        t += 600
        recs += [tool_result(), ans(t, "mt")]          # a long tool run is not a new turn
        self.put("s", recs)
        self.update()
        c = self.role(self.report(), "r")["causes"]
        self.assertEqual(c, {"new-session": 1, "user": 1, "mailbox": 1, "background": 1, "timer": 1, "unknown": 1,
                             "tool-wait": 1})

    def test_the_first_cause_of_a_turn_wins(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a"), user("peer"), tool_result(), user("human"),
                       ans(T0 + 900, "b")])
        self.update()
        self.assertEqual(self.role(self.report(), "r")["causes"], {"new-session": 1, "mailbox": 1})

    def test_names(self):
        self.put("a", [{"type": "custom-title", "customTitle": "titled"}, {"type": "agent-name", "agentName": "agent"},
                       ans(T0, "a1")])
        self.put("b", [{"type": "custom-title", "customTitle": "only-title"}, ans(T0, "b1")])
        self.put("c", [ans(T0, "c1")])
        self.update()
        self.assertEqual(sorted(r["role"] for r in self.report()["roles"]), ["(unnamed)", "agent", "only-title"])

    def test_median_idle_and_the_period(self):
        recs = [{"type": "custom-title", "customTitle": "r"}, ans(T0, "m0")]
        t = T0
        for i, gap in enumerate([400, 1000, 5000], 1):
            t += gap
            recs.append(ans(t, "m%d" % i))
        self.put("s", recs)
        old = [{"type": "custom-title", "customTitle": "r"}, ans(NOW - 20 * 86400, "o0"), ans(NOW - 20 * 86400 + 900, "o1")]
        self.put("o", old)
        self.update()
        self.assertEqual(self.role(self.report(7), "r")["median_idle"], 1000)
        self.assertEqual(self.role(self.report(7), "r")["wakes"], 3)
        r30 = self.role(self.report(30), "r")
        self.assertEqual((r30["wakes"], r30["median_idle"]), (4, 950))

    def test_the_map_uses_the_zone(self):
        t = T0 - T0 % 3600 + 1800            # half past some hour, UTC
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(t - 1000, "a"), ans(t, "b")])
        self.update()
        utc = datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
        east = utc + datetime.timedelta(hours=5, minutes=30)
        h_utc = self.report(tz="UTC")["total"]["heat"]
        h_east = self.report(tz="+05:30")["total"]["heat"]
        self.assertEqual(h_utc[utc.weekday() * 24 + utc.hour], 1)
        self.assertEqual(sum(h_utc), 1)
        self.assertEqual(h_east[east.weekday() * 24 + east.hour], 1)

    def test_zone_names(self):
        self.assertIsNone(usage.parse_tz(""))
        self.assertEqual(usage.parse_tz("-0530").utcoffset(None), datetime.timedelta(hours=-5, minutes=-30))
        with self.assertRaises(ValueError):
            usage.parse_tz("Nowhere/Land")

    def test_the_report_holds_no_text_and_no_path(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, user("peer"), ans(T0, "a"), user("human"), ans(T0 + 900, "b")])
        self.update()
        con = sqlite3.connect(usage.db_path())
        dump = "\n".join(con.iterdump())
        con.close()
        out = json.dumps(self.report())
        for word in ("SECRET-PROMPT", "SECRET-ANSWER", "SECRET-OUTPUT"):
            self.assertNotIn(word, dump)       # the database keeps no message text
        self.assertNotIn("SECRET", out)        # and a report no text and no path


class Cli(Usage):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_update_report_rebuild(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a", out=2), user("peer"), ans(T0 + 900, "b")])
        code, out, _ = self.run_cli("usage", "update")
        self.assertEqual(code, 0)
        self.assertIn("new events 2", out)
        code, out, _ = self.run_cli("usage", "update")
        self.assertIn("bytes read 0", out)
        code, out, _ = self.run_cli("usage", "report", "--tz", "UTC")
        self.assertEqual(code, 0)
        self.assertIn("r ", out)
        self.assertIn("mailbox 1", out)
        code, out, _ = self.run_cli("usage", "report", "--json", "--days", "7")
        self.assertEqual(json.loads(out)["days"], 7)
        code, out, _ = self.run_cli("usage", "rebuild")
        self.assertIn("new events 2", out)

    def test_report_without_a_database_says_so(self):
        code, _, err = self.run_cli("usage", "report")
        self.assertEqual(code, 1)
        self.assertIn("aia usage update", err)

    def test_bad_arguments(self):
        self.assertEqual(self.run_cli("usage")[0], 2)
        self.assertEqual(self.run_cli("usage", "update", "x")[0], 2)
        self.update()
        self.assertEqual(self.run_cli("usage", "report", "--days", "x")[0], 2)
        self.assertEqual(self.run_cli("usage", "report", "--tz", "Nowhere/Land")[0], 2)

    def test_the_zone_comes_from_the_config(self):
        self.config({"usage": {"tz": "+02:00"}}, user=True)
        self.put("s", [ans(T0, "a")])
        self.update()
        self.assertEqual(json.loads(self.run_cli("usage", "report", "--json")[1])["tz"], "+02:00")


if __name__ == "__main__":
    unittest.main()
