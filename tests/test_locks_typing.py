"""The background actors that type into panes take the session's lock: delivery, compact typing, the idle and sleep
passes, the dispatcher pass. Another process holds the lock (as a restart of that session would) and the actor refuses
or skips instead of typing over it."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import test_compact
import test_idle
import test_sleep
from helpers import ROOT, SID, SCREEN_EMPTY, Isolated

from aia import cli, compact, config, deliver, dispatch, idle, limits, locks, sleep


def hold_lock(key, seconds=30):
    """Another process holds the lock `key`."""
    code = ("import sys, time\nfrom aia import locks\n"
            "with locks.held(sys.argv[1], wait=0, what='restart of X'):\n"
            " print('ready', flush=True)\n time.sleep(float(sys.argv[2]))\n")
    p = subprocess.Popen([sys.executable, "-c", code, key, str(seconds)], stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src")))
    assert p.stdout.readline().strip() == "ready"
    return p


def release(p):
    p.kill()
    p.wait()
    p.stdout.close()


class Delivery(test_idle.Base):
    def test_type_into_a_locked_session_types_nothing(self):
        self.pane_proc()
        row = self.i("fz", "idle", test_idle.sid(10), pid=100)
        h = hold_lock("session-fz")
        try:
            with mock.patch.object(deliver, "TYPE_WAIT", 0.2):
                self.assertFalse(deliver.type_into(config.load(), row, ["/x"], lambda m: None))
        finally:
            release(h)
        self.assertEqual(self.typed(), [])
        self.assertTrue(deliver.type_into(config.load(), row, ["/x"], lambda m: None))
        self.assertEqual(self.typed(), ["/x", "<ENTER>"])


class IdlePass(test_idle.Base):
    def setUp(self):
        super().setUp()
        self.with_aimost()
        self.tr(test_idle.sid(1), 150000, 3300)
        self.tr(test_idle.sid(2), 150000, 3300)
        self.agents(self.i("a1", "idle", test_idle.sid(1)), self.i("a2", "idle", test_idle.sid(2)))

    def told(self):
        return [c[3] for c in self.acted() if c[:3] == ["aimost", "inbox", "put"]]

    def test_a_locked_session_is_skipped_and_the_other_is_handled(self):
        h = hold_lock("session-a1")
        try:
            test_idle.run("once")
        finally:
            release(h)
        self.assertEqual(self.told(), ["a2"])
        self.assertIn("skip a1: session busy this pass", self.log("idle"))
        self.assertNotIn("a1", self.done())

    def test_a_row_that_raises_does_not_stop_the_next_row(self):
        real = idle.usage

        def usage(cfg, sid, pid=None, row=None):
            if sid == test_idle.sid(1):
                raise RuntimeError("boom")
            return real(cfg, sid, pid, row)

        with mock.patch.object(idle, "usage", side_effect=usage):
            test_idle.run("once")
        self.assertEqual(self.told(), ["a2"])
        self.assertIn("error a1: RuntimeError: boom", self.log("idle"))

    def test_a_held_dispatch_lock_skips_the_whole_pass(self):
        h = hold_lock("dispatch")
        try:
            rc, out, _ = test_idle.run("once")
            rc2, out2, _ = test_idle.run("check", "--tokens", "100000")
        finally:
            release(h)
        self.assertEqual((rc, rc2), (0, 0))
        self.assertIn("another pass is running", out)
        self.assertIn("another pass is running", out2)
        self.assertEqual(self.told(), [])

    def test_state_files_are_written_whole_never_through_a_fixed_tmp_name(self):
        test_idle.run("once")
        d = os.path.join(self.tmp, "state", "idle")
        self.assertFalse([n for n in os.listdir(d) if n.endswith(".tmp")])
        self.assertIn("a1", self.done())
        with mock.patch.object(locks, "atomic_write") as w:
            idle._save("x.json", {"a": 1})
        self.assertEqual(w.call_args[0][1], json.dumps({"a": 1}, indent=1, sort_keys=True))


class SleepPass(test_sleep.Base):
    def setUp(self):
        super().setUp()
        self.fake_aimost()
        self.pin(test_sleep.SID)
        self.pin(test_sleep.SID2, "home2")
        self.live("worker", test_sleep.SID)
        self.live("worker2", test_sleep.SID2)

    def test_a_locked_session_is_skipped_and_the_other_is_slept(self):
        h = hold_lock("session-worker")
        try:
            test_sleep.run("once")
        finally:
            release(h)
        self.assertEqual([c[2] for c in self.aimost_calls()], ["worker2"])
        self.assertIn("skip worker: session busy this pass", self.log())
        self.assertEqual(self.done(), {"worker2": "2026-12-20"})

    def test_a_role_that_raises_does_not_stop_the_next_one(self):
        real = sleep._act

        def act(cfg, r, dry, log):
            if r["name"] == "worker":
                raise RuntimeError("boom")
            return real(cfg, r, dry, log)

        with mock.patch.object(sleep, "_act", side_effect=act):
            test_sleep.run("once")
        self.assertEqual([c[2] for c in self.aimost_calls()], ["worker2"])
        self.assertIn("error worker: RuntimeError: boom", self.log())

    def test_a_held_dispatch_lock_skips_the_pass(self):
        h = hold_lock("dispatch")
        try:
            rc, out, _ = test_sleep.run("once")
        finally:
            release(h)
        self.assertEqual(rc, 0)
        self.assertIn("another pass is running", out)
        self.assertEqual(self.aimost_calls(), [])


class CompactTyping(test_compact.TmuxCompact):
    def test_a_locked_session_sends_the_request_to_busy(self):
        self.config({"compact": {"busy_tries": 1, "busy_pause": 0.2}}, user=True)
        test_compact.run(compact.request, ["focus here"])
        h = hold_lock("session-hash")
        try:
            test_compact.stop_hook(SID)
        finally:
            release(h)
        self.assertEqual(self.typed(), [])
        base = os.path.join(self.tmp, "state", "compact", SID + ".json")
        self.assertTrue(os.path.exists(base + ".busy"))
        self.assertFalse(os.path.exists(base + ".fired"))
        self.assertIn("is busy", self.log())


class Dispatcher(Isolated):
    def test_a_held_dispatch_lock_skips_the_second_pass(self):
        h = hold_lock("dispatch")
        try:
            with mock.patch.object(limits, "collect", side_effect=AssertionError("must not run")):
                o, e = io.StringIO(), io.StringIO()
                with redirect_stdout(o), redirect_stderr(e):
                    rc = cli.main(["dispatch", "once", "--json"])
                    rc2 = cli.main(["dispatch", "once"])
        finally:
            release(h)
        self.assertEqual((rc, rc2), (0, 0))
        first = json.loads(o.getvalue().splitlines()[0])
        self.assertTrue(first["skipped"])
        self.assertIn("another pass is running", o.getvalue().splitlines()[1])
        self.assertIn("pass skipped", self.log("dispatch"))
