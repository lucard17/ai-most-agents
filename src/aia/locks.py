"""The one locking module: named cross-process locks and atomic file writes (Linux, stdlib only).

`held(key)` takes an exclusive flock on `<state>/locks/<key>.lock`; it is reentrant inside one process (a nested `held`
of a key this process holds only counts, a second flock on a second fd of the same file would block against itself).
The lock file carries the holder (pid, what, since) so a refusal can say who works. Closing the fd releases the lock,
so a crashed holder never leaves a stale lock."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import tempfile
import time
from typing import Callable, Optional

from . import state

POLL = 0.05
_held: dict = {}      # key -> [depth, fd] of the locks this process holds


class Busy(Exception):
    """Another process holds the lock."""

    def __init__(self, key: str, holder: Optional[dict] = None):
        self.key, self.holder = key, holder
        who = ""
        if holder:
            since = holder.get("since")
            at = time.strftime("%H:%M", time.localtime(since)) if isinstance(since, (int, float)) else "?"
            who = " (%s pid %s, since %s)" % (holder.get("what") or "busy", holder.get("pid"), at)
        super().__init__("%s is already running%s" % (key, who))


def _safe(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", key) or "_"


def lock_path(key: str) -> str:
    return os.path.join(state.state_dir("locks"), _safe(key) + ".lock")


def holder(key: str) -> Optional[dict]:
    """Who holds `key` now ({pid, what, since}), or None when nobody wrote it or the file is empty."""
    try:
        with open(lock_path(key)) as f:
            d = json.loads(f.read() or "null")
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


@contextlib.contextmanager
def held(key: str, wait: float = 30.0, what: str = ""):
    """Exclusive lock `key`: wait up to `wait` seconds (0 — one try), then raise Busy."""
    mine = _held.get(key)
    if mine:
        mine[0] += 1
        try:
            yield
        finally:
            mine[0] -= 1
        return
    fd = os.open(lock_path(key), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + max(wait, 0)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy(key, holder(key)) from None
                time.sleep(POLL)
        try:
            os.ftruncate(fd, 0)
            os.pwrite(fd, json.dumps({"pid": os.getpid(), "what": what, "since": time.time()}).encode(), 0)
        except OSError:
            pass
        _held[key] = [1, fd]
        try:
            yield
        finally:
            _held.pop(key, None)
            try:      # the next holder writes its own; an empty file never names a dead process
                os.ftruncate(fd, 0)
            except OSError:
                pass
    finally:
        os.close(fd)      # closing releases the lock


def session(name: str, wait: float = 30.0, what: str = ""):
    """The lock of one session: restart, close, compact typing and the passes act on it one at a time."""
    return held("session-" + name, wait, what)


def atomic_write(path: str, data, mode: int = 0o600) -> None:
    """Temp file in the same directory, fsync, rename over `path`: a reader sees the old file or the new, never half."""
    if isinstance(data, str):
        data = data.encode()
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".aia-tmp-", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: str, obj, mode: int = 0o600) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n", mode)


def update_json(path: str, fn: Callable, key: Optional[str] = None, wait: float = 30.0):
    """Read-modify-write of a JSON file under one lock: `fn(old)` returns the new value (None — `old` mutated in place)."""
    with held(key or "file-" + os.path.basename(path), wait, "update " + os.path.basename(path)):
        try:
            with open(path) as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
        new = fn(old)
        if new is None:
            new = old
        atomic_write_json(path, new)
        return new
