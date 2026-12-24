"""Off-peak planning — `aia offpeak`: the peak schedule from `usage.peak_utc`, the current state, the next change
and the next off-peak start (the time to schedule autonomous work with `aimost remind add`)."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import ROOT, Isolated

from aia import cli, offpeak, usage

UTC = dt.timezone.utc


def ts(y, m, d, h, mi=0):
    return int(dt.datetime(y, m, d, h, mi, tzinfo=UTC).timestamp())


def loc(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


class Status(Isolated):
    def test_the_default_schedule_is_weekdays_one_four_and_six_ten_utc(self):
        t = ts(2026, 12, 22, 2, 30)                      # Tuesday, inside [01, 04)
        st = offpeak.status(now=t)
        self.assertTrue(st["peak"])
        self.assertEqual(st["now"], t)
        self.assertEqual(st["schedule"]["hours_utc"], [[1, 4], [6, 10]])
        self.assertEqual(st["schedule"]["weekdays"], [0, 1, 2, 3, 4])
        self.assertEqual(st["schedule"]["off_peak_factor"], 0.5)
        self.assertEqual(st["schedule"]["text"], "weekdays Mon-Fri, UTC hours 01-04, 06-10")
        nxt = ts(2026, 12, 22, 4)
        self.assertEqual(st["next_change"], {"ts": nxt, "peak": False, "in_sec": 5400, "local": loc(nxt)})
        self.assertEqual(st["next_offpeak"], {"ts": nxt, "in_sec": 5400, "local": loc(nxt), "remind_at": loc(nxt)})

    def test_off_peak_now_and_the_next_peak_start(self):
        t = ts(2026, 12, 22, 5, 30)                      # between the two peak windows
        st = offpeak.status(now=t)
        self.assertFalse(st["peak"])
        self.assertEqual(st["next_change"], {"ts": ts(2026, 12, 22, 6), "peak": True, "in_sec": 1800,
                                             "local": loc(ts(2026, 12, 22, 6))})
        self.assertEqual(st["next_offpeak"]["ts"], t)
        self.assertEqual(st["next_offpeak"]["in_sec"], 0)

    def test_the_outside_hours_evening_and_the_weekend(self):
        self.assertEqual(offpeak.status(now=ts(2026, 12, 22, 23))["next_change"]["ts"], ts(2026, 12, 23, 1))
        # Friday 10:15 (+10 after the last window) — the next peak is Monday 01:00
        self.assertEqual(offpeak.status(now=ts(2026, 12, 25, 10, 15))["next_change"]["ts"], ts(2026, 12, 28, 1))
        # Saturday is off-peak all day
        sat = offpeak.status(now=ts(2026, 12, 26, 3))
        self.assertFalse(sat["peak"])
        self.assertEqual(sat["next_change"]["ts"], ts(2026, 12, 28, 1))

    def test_exact_hour_boundaries_flip(self):
        self.assertFalse(offpeak.status(now=ts(2026, 12, 22, 4))["peak"])
        self.assertEqual(offpeak.status(now=ts(2026, 12, 22, 4))["next_change"]["ts"], ts(2026, 12, 22, 6))
        self.assertTrue(offpeak.status(now=ts(2026, 12, 22, 6))["peak"])
        self.assertEqual(offpeak.status(now=ts(2026, 12, 22, 6))["next_change"]["ts"], ts(2026, 12, 22, 10))

    def test_a_custom_schedule_and_always_off_peak(self):
        self.config({"usage": {"peak_utc": {"hours": [[9, 12]], "weekdays": [0, 1, 2, 3, 4]}}}, user=True)
        st = offpeak.status(now=ts(2026, 12, 21, 10))     # Monday
        self.assertTrue(st["peak"])
        self.assertEqual(st["next_change"]["ts"], ts(2026, 12, 21, 12))
        self.assertEqual(st["schedule"]["text"], "weekdays Mon-Fri, UTC hours 09-12")
        self.config({"usage": {"peak_utc": {"hours": [[9, 12]], "weekdays": [0, 2, 4]}}}, user=True)
        self.assertEqual(offpeak.status(now=ts(2026, 12, 21, 10))["schedule"]["text"],
                         "weekdays Mon, Wed, Fri, UTC hours 09-12")
        self.config({"usage": {"peak_utc": {"hours": [], "weekdays": [0, 1, 2, 3, 4]}}}, user=True)
        t = ts(2026, 12, 21, 10)
        st = offpeak.status(now=t)
        self.assertFalse(st["peak"])
        self.assertEqual(st["next_change"], None)
        self.assertEqual(st["schedule"]["text"], "always off-peak")
        self.assertEqual((st["next_offpeak"]["ts"], st["next_offpeak"]["in_sec"]), (t, 0))

    def test_the_text_names_the_state_and_the_remind_command_only_in_peak(self):
        peak = offpeak.text(offpeak.status(now=ts(2026, 12, 22, 2, 30)))
        self.assertIn("now: peak", peak)
        self.assertIn("off-peak starts", peak)
        self.assertIn("in 1h 30m", peak)
        self.assertIn("schedule: weekdays Mon-Fri, UTC hours 01-04, 06-10 (usage.peak_utc)", peak)
        self.assertIn('aimost remind add "%s"' % loc(ts(2026, 12, 22, 4)), peak)
        off = offpeak.text(offpeak.status(now=ts(2026, 12, 22, 5, 30)))
        self.assertIn("now: off-peak", off)
        self.assertIn("peak starts", off)
        self.assertNotIn("aimost remind", off)


class Cli(Isolated):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_json_text_and_the_state_now_from_aia_now(self):
        t = ts(2026, 12, 22, 2, 30)
        rc, out, _ = self.run_cli("offpeak", "--json", "--at", str(t))
        self.assertEqual(rc, 0)
        rep = json.loads(out)
        self.assertTrue(rep["peak"])
        self.assertEqual(rep["next_offpeak"]["ts"], ts(2026, 12, 22, 4))
        os.environ["AIA_NOW"] = str(t)
        rc, out, _ = self.run_cli("offpeak")
        self.assertEqual(rc, 0)
        self.assertIn("now: peak", out)
        os.environ["AIA_NOW"] = str(ts(2026, 12, 22, 5, 30))
        rc, out, _ = self.run_cli("offpeak")
        self.assertEqual(rc, 0)
        self.assertIn("now: off-peak", out)

    def test_bad_arguments_exit_2(self):
        for argv in (["offpeak", "--nope"], ["offpeak", "--at"], ["offpeak", "--at", "x"]):
            rc, _, err = self.run_cli(*argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("bad argument", err)


class Texts(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
            return f.read()

    def test_the_skill_and_the_canon_carry_the_rule(self):
        skill = self.read("skills", "offpeak", "SKILL.md")
        self.assertTrue(skill.startswith("---\nname: offpeak\ndescription: "))
        for needed in ("aia offpeak --json", "aimost remind add", "next_offpeak.remind_at", "Interactive or short work",
                       "do it now", "finish it", "aia-dispatch.timer", "docs/off-peak.md"):
            self.assertIn(needed, skill, needed)
        doc = self.read("docs", "off-peak.md")
        for needed in ("usage.peak_utc", "aia offpeak", "offpeak_share_pct", "aimost remind add",
                       "docs/hooks-and-work-home.md", "tests/test_offpeak.py::Status::test_the_default_schedule_is_weekdays_one_four_and_six_ten_utc"):
            self.assertIn(needed, doc, needed)
        index = self.read("docs", "README.md")
        self.assertIn("[`off-peak.md`](off-peak.md)", index)


if __name__ == "__main__":
    unittest.main()
