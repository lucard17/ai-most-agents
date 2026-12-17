"""aia launch show <name> — how the launch of a session is built: which layer set provider, model, window,
thresholds and bypass, the warnings (a clamped window) and the errors (the start is refused). Settings are not printed."""

from __future__ import annotations

import sys

from . import claude, config, launch, recipe, session_settings


def main(argv: list) -> int:
    if len(argv) != 2 or argv[0] != "show":
        print(__doc__, file=sys.stderr)
        return 2
    cfg = config.load()
    name = argv[1]
    rec = recipe.read(name) or {}
    program = rec.get("launcher") or "claude"
    built = launch.build(cfg, name, program, bypass=launch.real_bypass(cfg, rec),
                         requested_window=claude.session_setting(rec.get("session_id") or "") or None,
                         settings=session_settings.of(name))
    print("%s: program %s" % (name, program))
    for l in built.layers:
        print("  %-11s %-24s (%s)" % (l["key"], l["value"], l["layer"]))
    for w in built.warnings:
        print("  warning: " + w)
    for e in built.errors:
        print("  ERROR: " + e)
    return 1 if built.errors else 0
