"""`aia usage update|rebuild`: one locked pass over every source."""

from __future__ import annotations

import glob
import os
import sqlite3

from .. import claude
from .. import config
from .. import state
from collections import Counter
from .. import usage as _pkg   # patched names (BUSY_TIMEOUT, scan, ...) are looked up on the package
from .attribution import _resolve_providers, repair_families
from .common import DAY
from .db import connect, db_path, db_state, locked
from .ingest import _read_codex, _read_mcode, _read_opencode
from .pricing import window_days


COMMIT_EVERY = 200  # files read between commits of one update


def update(rebuild: bool = False, days: int | None = None, wait: bool = True, only_if_stale: bool = False,
           progress=None) -> Counter:
    """Read what is new, the whole run under the database lock. Another update running: wait for it, or with
    `wait=False` raise Busy. `only_if_stale`: after the lock is taken, do nothing unless the database is still of an
    unknown version (another process may have rebuilt it while this one waited). `progress(done, total)`, when given, is
    called before the first file and after each one (files, not bytes)."""
    with locked(wait):
        if only_if_stale and db_state() != "stale":
            return Counter()
        return _update(rebuild, days, progress)


def _update(rebuild: bool, days: int | None, progress=None) -> Counter:
    cfg = config.load()
    days = days or window_days(cfg)
    con = connect(fresh=rebuild)
    stats: Counter = Counter()
    since = state.now() - days * DAY
    known = {r[0] for r in con.execute("SELECT path FROM files")}
    cand = set(known)
    for root in claude.projects_dirs(cfg):
        for pat in (os.path.join(root, "*", "*.jsonl"), os.path.join(root, "*", "*", "subagents", "*.jsonl")):
            for f in glob.glob(pat):
                if f in known:
                    continue
                try:
                    if os.path.getmtime(f) >= since:
                        cand.add(f)
                except OSError:
                    pass
    try:
        if progress:
            progress(0, len(cand))
        for n, f in enumerate(sorted(cand), 1):
            try:
                _pkg.scan(con, f, 1 if (os.sep + "subagents" + os.sep) in f else 0, stats)
            except sqlite3.Error:
                raise                    # the database itself: that is not one bad file
            except Exception:            # one transcript the reader cannot take must not stop the rest
                stats["skipped"] += 1
            if n % _pkg.COMMIT_EVERY == 0:
                con.commit()             # readers see the numbers grow during a long first build
            if progress:
                progress(n, len(cand))
        stats["repaired"] = repair_families(con, cfg, db_path())
        _resolve_providers(con, cfg)
        _read_mcode(con, cfg, stats)
        _read_codex(con, cfg, stats)
        _read_opencode(con, cfg, stats)
        con.commit()
    finally:
        con.close()
    stats["checked"] = len(cand)
    return stats
