"""aia.limits — `aia limits` command line."""

from __future__ import annotations

import json
import sys
from .. import config, state
from .correlation import correlate
from .render import _correlate_text, text


def _pkg():
    # the package namespace: a patched aia.limits.collect is what `aia limits` runs
    return sys.modules[__package__]


def _correlate_main(args: list) -> int:
    as_json, days, i = False, 14, 0
    try:
        while i < len(args):
            if args[i] == "--json":
                as_json = True
            elif args[i] == "--days" and i + 1 < len(args):
                days = int(args[i + 1])
                i += 1
            else:
                raise ValueError(args[i])
            i += 1
    except ValueError as e:
        print("aia limits correlate: bad argument %s" % e, file=sys.stderr)
        return 2
    rep = correlate(config.load(), days=days, now=state.now())
    print(json.dumps(rep, indent=1) if as_json else _correlate_text(rep))
    return 0


def main(argv: list) -> int:
    args = list(argv)
    if args and args[0] == "correlate":
        return _correlate_main(args[1:])
    as_json, refresh = False, False
    while args:
        a = args.pop(0)
        if a == "--json":
            as_json = True
        elif a == "--refresh":
            refresh = True
        else:
            print("aia limits: unexpected %r\n\n%s" % (a, _pkg().__doc__.split("\n")[0]), file=sys.stderr)
            return 2
    cfg = config.load()
    now = state.now()
    rows = _pkg().collect(cfg, refresh=refresh, now=now)
    if as_json:
        print(json.dumps({"at": int(now), "subscriptions": rows}, ensure_ascii=False, indent=1))
    else:
        print(text(rows, now))
    return 0
