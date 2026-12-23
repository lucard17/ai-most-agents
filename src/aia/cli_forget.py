"""aia forget — remove named sessions from the panel's known-agents registry: the tree stops showing them as «не запущен».

  aia forget <name>... [--dry]                  forget these names (the recipe, the transcript and the usage stay)
  aia forget --match GLOB [--stopped] [--dry]   every matching known name (in the registry or with a recipe): `--stopped`
                                                keeps only names with no live session right now — for instance
                                                `aia forget --stopped --match 'mp-harness-worker-*'`

The panel (`agents-web`, `~/.local/state/agents-web/panel.db`, table `agents`) is the one that remembers every name it ever
saw; a forgotten name is gone from «Без категории» until such a session is started again. One-shot sessions launched with
`--ephemeral` are forgotten by the panel themselves once they are not live (`recipe.record` marks `ephemeral: true`).
The database path may be overridden by `AIA_PANEL_DB` (tests). Exit: 0 done; 1 nothing to forget or refused; 2 usage.
"""

from __future__ import annotations

import fnmatch
import glob
import os
import sqlite3
import sys
from typing import List

from . import state


def db_path() -> str:
    return os.environ.get("AIA_PANEL_DB") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "agents-web", "panel.db")


def known(path: str) -> set:
    """Names the panel knows (its registry) plus names that have a recipe."""
    out = set()
    try:
        con = sqlite3.connect(path, timeout=10)
        try:
            out |= {n for (n,) in con.execute("SELECT name FROM agents")}
        finally:
            con.close()
    except sqlite3.Error:
        pass
    try:
        for f in glob.glob(os.path.join(state.data_dir("recipes"), "*.json")):
            out.add(os.path.basename(f)[:-5])
    except OSError:
        pass
    return out


def forget(path: str, names) -> int:
    """Delete the rows of `names` from the panel registry; returns how many rows were removed."""
    if not os.path.exists(path):
        return 0
    try:
        con = sqlite3.connect(path, timeout=10)
        try:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agents'").fetchone():
                return 0
            n = 0
            for name in names:
                n += con.execute("DELETE FROM agents WHERE name=?", (name,)).rowcount
            con.commit()
            return n
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def live_names() -> set:
    from . import claude
    try:
        return {r.get("name") for r in claude.live() if r.get("name")}
    except Exception:
        return set()


def main(argv: List[str]) -> int:
    dry = stopped = False
    match, names, i = [], [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--dry":
            dry = True
        elif a == "--stopped":
            stopped = True
        elif a == "--match":
            if i + 1 >= len(argv):
                print("aia forget: --match needs a glob", file=sys.stderr)
                return 2
            match.append(argv[i + 1])
            i += 1
        elif a.startswith("-"):
            print("aia forget: unknown flag %s" % a, file=sys.stderr)
            return 2
        else:
            names.append(a)
        i += 1
    if not names and not match:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    path = db_path()
    if match:
        allknown = known(path)
        for n in sorted(allknown):
            if any(fnmatch.fnmatchcase(n, g) for g in match) and n not in names:
                names.append(n)
    if stopped:
        live = live_names()
        names = [n for n in names if n not in live]
    if not names:
        print("aia forget: nothing to forget")
        return 1
    if dry:
        print("aia forget (dry): %d name(s): %s" % (len(names), " ".join(names)))
        return 0
    n = forget(path, names)
    print("aia forget: removed %d row(s) of %d name(s): %s" % (n, len(names), " ".join(names)))
    return 0
