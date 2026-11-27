"""aisess — long Claude Code sessions that survive compaction.

  aisess home set <dir> | show            work home pinned to this session
  aisess compact request [--no-wake] "<focus>"   compact this session itself (fire/type — internal)
  aisess tab open|bg|attach|ls …          start a named session or role in a tab or in the background
  aisess idle set|unset|ls|once …         compact idle sessions before their prompt cache expires
  aisess restart ls|ask|answer|run …      restart sessions one by one, idle and asked first
  aisess stats [--since D] [--all] [--json]   context size and compactions per session (read-only)
  aisess tiers settings|get|ls [<name>]   context thresholds per session
  aisess steps pre-compact|wake-up       the project's extra steps for a skill, if any
  aisess hook stop|session-start|budget   Claude Code hooks (JSON on stdin)
"""

from __future__ import annotations

import importlib
import os
import sys

from . import __version__

MODULES = {"home": "cli_home", "compact": "compact", "tab": "tab", "idle": "idle", "restart": "restart",
           "stats": "stats", "tiers": "cli_tiers", "steps": "cli_steps", "hook": "hooks"}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[0] in ("--version", "version"):
        print("aisess " + __version__)
        return 0
    mod = MODULES.get(argv[0])
    if not mod:
        print("aisess: unknown command %r\n\n%s" % (argv[0], __doc__.strip()), file=sys.stderr)
        return 2
    return importlib.import_module("aisess." + mod).main(argv[1:])
