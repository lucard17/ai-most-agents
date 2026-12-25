"""The usage database: schema, location, lock, connection, migration and state."""

from __future__ import annotations

import contextlib
import fcntl
import os
import sqlite3

from .. import state
from .. import usage as _pkg   # patched names (BUSY_TIMEOUT, scan, ...) are looked up on the package


SCHEMA_VERSION = 3   # 3: provider (subscription alias) and family per event; 2: model per answer, tool calls and compactions


OLD_VERSIONS = (1, 2)  # migrated in place: history outlives the transcripts it was read from; any other version is rebuilt


BUSY_TIMEOUT = 30  # seconds a connection waits for another one before "database is locked"


SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, sid TEXT, side INTEGER, size INTEGER, mtime REAL,
  offset INTEGER, head_len INTEGER, head_hash TEXT, prev_ts REAL, pending TEXT, title TEXT, atitle TEXT);
CREATE TABLE IF NOT EXISTS events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL,
  waker TEXT, inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER, model TEXT,
  provider TEXT, family TEXT);
CREATE INDEX IF NOT EXISTS ev_file ON events(file);
CREATE INDEX IF NOT EXISTS ev_ts ON events(ts);
CREATE INDEX IF NOT EXISTS ev_sid ON events(sid, ts);
CREATE TABLE IF NOT EXISTS toolcalls(tid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, name TEXT);
CREATE INDEX IF NOT EXISTS tc_file ON toolcalls(file);
CREATE INDEX IF NOT EXISTS tc_sid ON toolcalls(sid, ts);
CREATE TABLE IF NOT EXISTS compacts(cid TEXT PRIMARY KEY, file TEXT, sid TEXT, ts REAL, how TEXT, pre INTEGER, post INTEGER);
CREATE INDEX IF NOT EXISTS cp_file ON compacts(file);
CREATE INDEX IF NOT EXISTS cp_sid ON compacts(sid, ts);
"""


def db_path() -> str:
    return os.path.join(state.data_dir(), "usage.db")


class Busy(Exception):
    """Another process is updating the database right now."""


def lock_path() -> str:
    return db_path() + ".lock"


@contextlib.contextmanager
def locked(wait: bool = True):
    """The one lock of the database: dropping, recreating and filling it all happen under it, one process at a time."""
    os.makedirs(os.path.dirname(lock_path()), exist_ok=True)
    fd = os.open(lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Busy("another update is running") from None
        yield
    finally:
        os.close(fd)      # closing releases the lock


def safe_error(e: BaseException) -> str:
    """What may be shown of an error: never a file name (it could be a transcript path)."""
    if isinstance(e, OSError):
        return e.strerror or type(e).__name__
    return str(e) if isinstance(e, sqlite3.Error) else type(e).__name__


def connect(fresh: bool = False) -> sqlite3.Connection:
    """Open the database (the caller holds `locked()`): a database of another schema, or a broken one, is dropped; one that
    is merely busy is not — that raises."""
    path = db_path()
    if fresh or _stale_schema(path):
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass
    con = sqlite3.connect(path, timeout=_pkg.BUSY_TIMEOUT)
    # write-ahead log: a reader (the dashboard page) never waits for a long update, nor the update for a reader
    con.execute("PRAGMA journal_mode=WAL")
    if con.execute("PRAGMA user_version").fetchone()[0] in OLD_VERSIONS:
        _migrate(con)
    con.executescript(SCHEMA)
    con.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)
    return con


def _migrate(con: sqlite3.Connection) -> None:
    """An older version (1 or 2) -> 3 on the spot: the old events stay (their fields unknown so far, NULL; provider and
    family are filled when the session's recipe is known); the new tables are created by SCHEMA and filled from what is
    read from now on. Safe to run again after a crash half way."""
    have = {r[1] for r in con.execute("PRAGMA table_info(events)")}
    for col in ("model", "provider", "family"):
        if col not in have:
            con.execute("ALTER TABLE events ADD COLUMN %s TEXT" % col)
            con.commit()


def _stale_schema(path: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        con = sqlite3.connect(path, timeout=_pkg.BUSY_TIMEOUT)
        try:
            return con.execute("PRAGMA user_version").fetchone()[0] not in (SCHEMA_VERSION,) + OLD_VERSIONS
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            raise          # somebody is using it: that says nothing about its schema
        return True
    except sqlite3.Error:
        return True


def db_state(path: str | None = None) -> str:
    """'missing', 'ok', 'old' (the previous version: the next update migrates it in place), 'stale' (an unknown version: it
    is to be rebuilt). Read-only: asking never creates the file; a database that is merely busy is 'ok'."""
    path = path or db_path()
    if not os.path.exists(path):
        return "missing"
    try:
        uri = "file:%s?mode=ro" % path.replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        con = sqlite3.connect(uri, uri=True, timeout=_pkg.BUSY_TIMEOUT)
        try:
            v = con.execute("PRAGMA user_version").fetchone()[0]
            return "ok" if v == SCHEMA_VERSION else "old" if v in OLD_VERSIONS else "stale"
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        return "ok" if ("locked" in str(e) or "busy" in str(e)) else "stale"
    except sqlite3.Error:
        return "stale"
