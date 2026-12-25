"""The locking module: cross-process locks, reentrancy, atomic writes, locked JSON updates."""

import json
import os
import subprocess
import sys
import time

from helpers import Isolated, ROOT

from aia import locks

PY = [sys.executable]


def rd(path):
    with open(path) as f:
        return f.read()


def child(code: str, *args):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    return subprocess.Popen(PY + ["-c", code] + list(args), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


HOLD = """
import sys, time
from aia import locks
with locks.held(sys.argv[1], wait=0, what="restart of X"):
    print("ready", flush=True)
    time.sleep(float(sys.argv[2]))
"""

BUMP = """
import sys
from aia import locks
def inc(d):
    d["n"] = d.get("n", 0) + 1
for _ in range(25):
    locks.update_json(sys.argv[1], inc)
"""

WRITER = """
import sys
from aia import locks
big = "x" * 300000
for i in range(150):
    locks.atomic_write_json(sys.argv[1], {"i": i, "big": big})
"""


class Held(Isolated):
    @staticmethod
    def reap(p):
        p.wait()
        p.stdout.close()
        p.stderr.close()

    def start_holder(self, key="session-a", secs=1.0):
        p = child(HOLD, key, str(secs))
        self.assertEqual(p.stdout.readline().strip(), "ready")
        self.addCleanup(self.reap, p)
        return p

    def test_a_second_process_gets_busy_with_wait_zero(self):
        p = self.start_holder()
        with self.assertRaises(locks.Busy) as cm:
            with locks.held("session-a", wait=0):
                pass
        self.assertEqual(cm.exception.key, "session-a")
        self.assertEqual(cm.exception.holder["pid"], p.pid)
        self.assertIn("restart of X", str(cm.exception))

    def test_a_waiting_process_gets_the_lock_when_the_first_releases(self):
        self.start_holder(secs=0.6)
        t = time.monotonic()
        with locks.held("session-a", wait=10):
            waited = time.monotonic() - t
        self.assertGreater(waited, 0.2)
        self.assertLess(waited, 5)

    def test_wait_runs_out_into_busy(self):
        self.start_holder(secs=2)
        t = time.monotonic()
        with self.assertRaises(locks.Busy):
            with locks.held("session-a", wait=0.3):
                pass
        self.assertGreaterEqual(time.monotonic() - t, 0.3)

    def test_holder_names_the_pid_and_what(self):
        p = self.start_holder()
        h = locks.holder("session-a")
        self.assertEqual((h["pid"], h["what"]), (p.pid, "restart of X"))
        self.assertIsInstance(h["since"], float)

    def test_reentrant_in_one_process_releases_only_on_the_outer_exit(self):
        with locks.session("b", wait=0, what="outer"):
            with locks.session("b", wait=0):
                pass
            p = child(HOLD, "session-b", "0")      # still held after the inner exit
            self.assertNotEqual(p.stdout.read().strip(), "ready")
            self.reap(p)
            self.assertEqual(locks.holder("session-b")["what"], "outer")
        p = child(HOLD, "session-b", "0")
        self.assertEqual(p.stdout.readline().strip(), "ready")
        self.reap(p)

    def test_an_error_inside_releases_the_lock(self):
        with self.assertRaises(ValueError):
            with locks.held("limits", wait=0):
                raise ValueError("x")
        with locks.held("limits", wait=0):
            pass

    def test_keys_are_made_safe_for_a_file_name(self):
        with locks.held("a/b c", wait=0):
            pass
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "state", "locks", "a_b_c.lock")))


class Writes(Isolated):
    def test_atomic_write_leaves_no_temp_and_sets_the_mode(self):
        p = os.path.join(self.tmp, "f.txt")
        locks.atomic_write(p, "one")
        locks.atomic_write(p, b"two", 0o640)
        self.assertEqual(rd(p), "two")
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o640)
        self.assertEqual(sorted(n for n in os.listdir(self.tmp) if n.startswith(".aia-tmp")), [])

    def test_a_failed_write_removes_its_temp(self):
        with self.assertRaises(IsADirectoryError):
            locks.atomic_write(self.tmp, "x")
        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith(".aia-tmp")], [])

    def test_a_reader_never_sees_a_partial_file(self):
        p = os.path.join(self.tmp, "big.json")
        locks.atomic_write_json(p, {"i": -1})
        w = child(WRITER, p)
        reads = 0
        while w.poll() is None:
            with open(p) as f:
                json.load(f)      # a half file would raise
            reads += 1
        self.assertEqual(w.returncode, 0, w.stderr.read())
        w.stdout.close()
        w.stderr.close()
        self.assertGreater(reads, 5)
        self.assertEqual(json.loads(rd(p))["i"], 149)
        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith(".aia-tmp")], [])


class Update(Isolated):
    def test_parallel_increments_are_not_lost(self):
        p = os.path.join(self.tmp, "counter.json")
        procs = [child(BUMP, p) for _ in range(8)]
        for q in procs:
            q.wait()
            self.assertEqual(q.returncode, 0, q.stderr.read())
            q.stdout.close()
            q.stderr.close()
        self.assertEqual(json.loads(rd(p))["n"], 200)

    def test_missing_or_broken_file_starts_empty_and_fn_may_return_a_value(self):
        p = os.path.join(self.tmp, "x.json")
        self.assertEqual(locks.update_json(p, lambda d: {"a": 1}), {"a": 1})
        with open(p, "w") as f:
            f.write("{broken")
        self.assertEqual(locks.update_json(p, lambda d: d.update(b=2)), {"b": 2})
        self.assertEqual(json.loads(rd(p)), {"b": 2})
