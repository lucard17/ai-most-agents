"""aia — long Claude Code sessions that survive compaction.

  aia home set <dir> | show            work home pinned to this session
  aia compact request [--no-wake] "<focus>"   compact this session itself (fire/type — internal)
  aia tab open|bg|attach|ls …          start a named session or role in a tab or in the background
  aia idle set|unset|ls|once|check …   compact idle sessions before their prompt cache expires (check: token threshold, exit 10 when acted)
  aia restart ls|ask|answer|run …      restart sessions one by one, idle and asked first
  aia stats [--since D] [--all] [--json]   context size and compactions per session (read-only)
  aia tiers settings|get|ls [<name>]   context thresholds per session
  aia steps pre-compact|wake-up       the project's extra steps for a skill, if any
  aia recipe show|set|off [...]        the return recipe of a named session
  aia playbook new|check|show|ls|start|done|fail|stop|ask   agreed playbooks: steps without questions
  aia hook stop|session-start|budget   Claude Code hooks (JSON on stdin)

`aia plan` is the same as `aia playbook` for one release (deprecated; it prints a notice).
"""

from __future__ import annotations

import importlib
import os
import sys

from . import __version__

MODULES = {"home": "cli_home", "compact": "compact", "tab": "tab", "idle": "idle", "restart": "restart",
           "stats": "stats", "tiers": "cli_tiers", "steps": "cli_steps", "hook": "hooks", "recipe": "cli_recipe",
           "playbook": "plan", "plan": "plan"}  # `plan` — the old name, an alias for one release


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[0] in ("--version", "version"):
        print("aia " + __version__)
        return 0
    mod = MODULES.get(argv[0])
    if not mod:
        print("aia: unknown command %r\n\n%s" % (argv[0], __doc__.strip()), file=sys.stderr)
        return 2
    if argv[0] == "plan":
        print("aia plan is deprecated — use aia playbook (the alias goes away in the next release)", file=sys.stderr)
    return importlib.import_module("aia." + mod).main(argv[1:])
