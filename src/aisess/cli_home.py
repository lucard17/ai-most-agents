"""aisess home set <dir> | show — the work home pinned to the calling session (home spec)."""

from __future__ import annotations

import os
import sys

from . import config, home


def main(argv: list) -> int:
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    cmd = argv[0] if argv else "show"
    if cmd not in ("set", "show"):
        print(__doc__, file=sys.stderr)
        return 2
    if not sid:
        print("aisess home: no CLAUDE_CODE_SESSION_ID — call it from a Claude Code session", file=sys.stderr)
        return 2
    cfg = config.load()
    if cmd == "set":
        if len(argv) != 2:
            print("usage: aisess home set <dir>", file=sys.stderr)
            return 2
        path = home.set_home(cfg, sid, argv[1])
        print("work home: " + home.describe(path))
        print("pin: " + home.pin_path(cfg, sid))
        return 0
    h = home.home_of(cfg, sid)
    if not h:
        print("no work home pinned for this session (pin: %s); set one: aisess home set <dir>" % home.pin_path(cfg, sid))
        return 1
    print("work home: " + home.describe(h))
    return 0
