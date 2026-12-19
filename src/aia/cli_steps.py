"""aia steps pre-compact|wake-up|sleep — print the project's extra steps for a skill (decision D5), or nothing.

The file is config `extra_steps.<skill>` (default .claude/sessions/<skill>.md), relative to the project root."""

from __future__ import annotations

import os
import sys

from . import config


def main(argv: list) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config.load()
    rel = (cfg.get("extra_steps") or {}).get(argv[0])
    if not rel:
        return 0
    path = config.expand(rel, cfg["_root"])
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            print("Project extra steps (%s):\n" % path)
            print(f.read().rstrip())
    return 0
