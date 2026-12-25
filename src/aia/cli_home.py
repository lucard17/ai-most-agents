"""aia home set [<dir>] | show — the work home pinned to the calling session (home spec).

set without <dir>: <main copy of the current repo>/.work/<session name>/"""

from __future__ import annotations

import os
import sys

from . import cliargs, codex, config, home, mcode, opencode


def main(argv: list) -> int:
    cmd = argv[0] if argv else "show"
    if cmd not in ("set", "show"):
        return cliargs.fail(__doc__)
    cfg = config.load()
    sid = mcode.calling_session_id(cfg) or codex.calling_session_id(cfg) or opencode.calling_session_id(cfg)
    if not sid:
        return cliargs.fail("aia home: no CLAUDE_CODE_SESSION_ID and no mcode/codex/opencode role session for this directory — call it "
                            "from a Claude Code session, an mcode, Codex or OpenCode role shell")
    if cmd == "set":
        if len(argv) > 2:
            return cliargs.fail("usage: aia home set [<dir>]")
        target = argv[1] if len(argv) == 2 else ""
        if not target:
            target, why = home.default_home(sid, os.getcwd())
            if not target:
                return cliargs.fail("aia home: " + why)
        path = home.set_home(cfg, sid, target)
        if home.in_linked_worktree(path):
            cliargs.say("aia home: warning — %s is inside a linked git worktree; `git worktree remove` deletes the home with "
                        "it. Prefer the main copy: aia home set (from the main copy)" % path, err=True)
        print("work home: " + home.describe(path))
        print("pin: " + home.pin_path(cfg, sid))
        return 0
    h = home.home_of(cfg, sid)
    if not h:
        print("no work home pinned for this session (pin: %s); set one: aia home set [<dir>]" % home.pin_path(cfg, sid))
        return 1
    print("work home: " + home.describe(h))
    return 0
