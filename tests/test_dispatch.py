"""aia dispatch once — one scheduled pass: limits sample, idle compaction, nightly sleep; one summary line in dispatch.log."""

from __future__ import annotations

import io
import json
import os
import unittest.mock
from contextlib import redirect_stderr, redirect_stdout

from helpers import ROOT, Isolated

from aia import cli, config, dispatch, idle, limits, sleep


def out_of(fn, *a):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = fn(*a)
    return rc, o.getvalue() + e.getvalue()


class T(Isolated):
    def setUp(self):
        super().setUp()
        self.cfg = config.load()

    def test_once_runs_limits_idle_sleep_in_order_and_writes_one_pass_line(self):
        calls = []

        def lim(cfg, refresh=False, now=None):
            calls.append(("limits", refresh, now))
            return [{"alias": "go-a"}, {"alias": "go-b"}]

        def idl(cfg, dry, thr):
            calls.append(("idle", dry, thr))
            return 2

        def slp(cfg, dry):
            calls.append(("sleep", dry))
            return 1

        with unittest.mock.patch.object(limits, "collect", side_effect=lim), \
             unittest.mock.patch.object(idle, "_pass", side_effect=idl), \
             unittest.mock.patch.object(sleep, "_pass", side_effect=slp):
            res = dispatch.once(self.cfg, now=1234.0)
        self.assertEqual([c[0] for c in calls], ["limits", "idle", "sleep"])
        self.assertEqual(calls[0], ("limits", True, 1234.0))
        self.assertEqual(calls[1], ("idle", False, None))
        self.assertEqual(calls[2], ("sleep", False))
        self.assertEqual(res["steps"]["limits"], {"count": 2})
        self.assertEqual(res["steps"]["idle"], {"count": 2})
        self.assertEqual(res["steps"]["sleep"], {"count": 1})
        self.assertEqual(res["at"], 1234)
        self.assertTrue(res["dry"] is False)
        self.assertIsInstance(res["duration_ms"], int)
        line = [l for l in self.log("dispatch").splitlines() if " pass" in l][-1]
        self.assertIn("limits 2, idle 2, sleep 1", line)

    def test_a_failing_step_is_logged_and_never_hides_the_others(self):
        with unittest.mock.patch.object(limits, "collect", side_effect=RuntimeError("boom")), \
             unittest.mock.patch.object(idle, "_pass", return_value=1), \
             unittest.mock.patch.object(sleep, "_pass", return_value=0):
            res = dispatch.once(self.cfg)
        self.assertIn("RuntimeError: boom", res["steps"]["limits"]["error"])
        self.assertEqual(res["steps"]["idle"], {"count": 1})
        self.assertEqual(res["steps"]["sleep"], {"count": 0})
        log = self.log("dispatch")
        self.assertIn("limits: error RuntimeError: boom", log)
        self.assertIn("limits error (RuntimeError: boom)", log)

    def test_bad_sleep_window_is_a_step_error(self):
        with unittest.mock.patch.object(limits, "collect", return_value=[]), \
             unittest.mock.patch.object(idle, "_pass", return_value=0), \
             unittest.mock.patch.object(sleep, "_pass", return_value=-1):
            res = dispatch.once(self.cfg)
        self.assertEqual(res["steps"]["sleep"]["error"], "bad sleep.window")

    def test_dry_run_skips_the_limits_poll_and_passes_dry_to_idle_and_sleep(self):
        seen = []
        with unittest.mock.patch.object(limits, "collect", side_effect=AssertionError("must not poll")), \
             unittest.mock.patch.object(idle, "_pass", side_effect=lambda cfg, dry, thr: seen.append(("idle", dry)) or 0), \
             unittest.mock.patch.object(sleep, "_pass", side_effect=lambda cfg, dry: seen.append(("sleep", dry)) or 0):
            res = dispatch.once(self.cfg, dry=True)
        self.assertEqual(res["steps"]["limits"], {"count": 0, "skipped": "dry-run"})
        self.assertEqual(seen, [("idle", True), ("sleep", True)])
        self.assertIn("pass dry: limits skipped (dry-run), idle 0, sleep 0", self.log("dispatch"))

    def test_json_stdout_is_one_document_with_what_a_step_printed(self):
        def idl(cfg, dry, thr):
            print("compacted worker-1")
            return 1

        with unittest.mock.patch.object(limits, "collect", return_value=[]), \
             unittest.mock.patch.object(idle, "_pass", side_effect=idl), \
             unittest.mock.patch.object(sleep, "_pass", return_value=0):
            rc, out = out_of(cli.main, ["dispatch", "once", "--json"])
            self.assertEqual(rc, 0, out)
            d = json.loads(out)
            self.assertEqual(d["steps"]["idle"], {"count": 1, "output": ["compacted worker-1"]})
            self.assertNotIn("output", d["steps"]["sleep"])
            rc, out = out_of(cli.main, ["dispatch", "once"])
            self.assertIn("compacted worker-1", out)

    def test_cli_once_prints_the_summary_and_json_and_exits_1_on_a_step_error(self):
        with unittest.mock.patch.object(limits, "collect", return_value=[{"alias": "go-a"}]), \
             unittest.mock.patch.object(idle, "_pass", return_value=0), \
             unittest.mock.patch.object(sleep, "_pass", return_value=0):
            rc, out = out_of(cli.main, ["dispatch", "once"])
            self.assertEqual(rc, 0, out)
            self.assertIn("limits: 1", out)
            self.assertIn("idle: 0", out)
            self.assertIn("sleep: 0", out)
            rc, out = out_of(cli.main, ["dispatch", "once", "--json"])
            self.assertEqual(rc, 0, out)
            d = json.loads(out)
            self.assertEqual(d["steps"]["limits"], {"count": 1})
        with unittest.mock.patch.object(limits, "collect", side_effect=RuntimeError("net down")), \
             unittest.mock.patch.object(idle, "_pass", return_value=0), \
             unittest.mock.patch.object(sleep, "_pass", return_value=0):
            rc, out = out_of(cli.main, ["dispatch", "once"])
            self.assertEqual(rc, 1)
            self.assertIn("limits: error (RuntimeError: net down)", out)
        rc, out = out_of(cli.main, ["dispatch", "once", "--nope"])
        self.assertEqual(rc, 2)
        rc, out = out_of(cli.main, ["dispatch", "bogus"])
        self.assertEqual(rc, 2)
        rc, out = out_of(cli.main, ["dispatch", "--help"])
        self.assertEqual(rc, 0)
        self.assertIn("aia dispatch once", out)

    def test_the_dispatch_timer_unit_runs_dispatch_once_every_five_minutes(self):
        svc = self.read(os.path.join(ROOT, "contrib", "systemd", "aia-dispatch.service"))
        tmr = self.read(os.path.join(ROOT, "contrib", "systemd", "aia-dispatch.timer"))
        self.assertIn("ExecStart=%h/.local/bin/aia dispatch once", svc)
        self.assertIn("Type=oneshot", svc)
        self.assertIn("KillMode=process", svc)          # a detached `aia compact type` child outlives the pass
        self.assertIn("OnUnitActiveSec=5min", tmr)
        self.assertIn("WantedBy=timers.target", tmr)
