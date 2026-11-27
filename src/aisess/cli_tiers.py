"""aisess tiers settings <name> | get <name> | ls — context thresholds per session (context spec)."""

from __future__ import annotations

import sys

from . import config, tiers


def main(argv: list) -> int:
    cfg = config.load()
    cmd = argv[0] if argv else ""
    if cmd == "settings" and len(argv) == 2:
        s = tiers.settings(cfg, argv[1])
        if s:
            print(s)
        return 0
    if cmd == "get" and len(argv) == 2:
        t = tiers.get(cfg, argv[1])
        if t:
            print("%d %d %d" % t)
        return 0
    if cmd == "ls":
        for row in cfg.get("context", {}).get("tiers") or []:
            print("\t".join(str(x) for x in row))
        return 0
    print(__doc__, file=sys.stderr)
    return 2
