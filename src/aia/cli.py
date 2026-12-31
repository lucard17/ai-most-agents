"""aia — long Claude Code sessions that survive compaction.

  aia home set <dir> | show            work home pinned to this session
  aia compact request [--no-wake] "<focus>"   compact this session itself (fire/type — internal)
  aia clear request [--no-wake] "<focus>"     the same request with action=clear: /clear instead of /compact (fresh conversation)
  aia tab open|bg|attach|ls …          start a named session or role in a tab or in the background
  aia idle set|unset|ls|once|check …   compact idle sessions before their prompt cache expires (check: token threshold, exit 10 when acted)
  aia sleep once|ls [--dry-run]        nightly sleep pass for roles with a persistent home (window 03:00-05:00)
  aia dispatch once [--dry-run] [--json]  one pass: limits + idle compaction + nightly sleep + desired state (= aia agent reconcile)
  aia tasks show [<name>] [--json]     a session's open obligations: ai-plan stages, hanging rows, control dates (docs/tasks.md)
  aia tasks once [--dry-run]           the dispatcher's `tasks` step: deliver a changed digest to a free session
  aia fallback ls [--json]             per session: provider, chain, failures, headroom, what the pass would do (docs/fallback.md)
  aia rebalance plan|once [--dry-run] [--json]  move idle sessions between interchangeable subscriptions (docs/rebalance.md)
  aia proxy serve|status [--json] [--listen H]  local failover proxy in front of go-* providers: on repeated failures requests go to deepseek API on the fly (docs/proxy-failover.md)
  aia pi serve|ls|show|compact|models …  roles on the pi coding agent: the supervisor of a role, its state, compaction (docs/pi.md)
  aia offpeak [--json] [--at EPOCH]    is it peak or off-peak now (`usage.peak_utc`) and when the next window starts
  aia restart ls|ask|answer|run <name> [--provider P] [--model M] [--new] [--dry] …   restart sessions one by one, idle and asked first
  aia key set|rm|ls|path             one DeepSeek token per agent in the key file (hidden prompt, never printed)
  aia pack <agent> [--out D] [--tar] [--check] [--strict]   a clean move kit of one agent for another machine
  aia stats [--since D] [--all] [--json]   context size and compactions per session (read-only)
  aia usage update|rebuild|report|providers|provider|compare  spend and wake-ups per session and per provider (local database)
  aia limits [--json] [--refresh]      subscription limits of the providers: windows, balances, spend (read-only)
  aia limits correlate [--days N] [--json]  limit percent against tokens and money of the subscription
  aia transcript archive <name|sid> [--dry] | ls [--json]   cut the transcript's prefix before its last compact_boundary into an archive; list the archives
  aia dashboard [--port N] [--tz Z] [--allow-host NAME]   the same as a local page on 127.0.0.1
  aia tiers settings|get|ls [<name>]   context thresholds per session
  aia launch show <name>               how the launch of a session is built: layers, warnings, errors
  aia providers init <provider> [--proxy URL] [--tz ZONE]   create a provider folder (key, proxy, tz, own claude/)
  aia providers limits <provider>      a provider's reported context limits against the profile's ceilings (read-only)
  aia steps pre-compact|wake-up|sleep the project's extra steps for a skill, if any
  aia up <name> [--provider P] [--model M] [--dry] [--ephemeral] [--cwd DIR] [--home DIR]
         [--dangerously-skip-permissions] [--wake [--relaunch on|warn|off]] [--task T | --task-file F] [-- <tab args>]
                             start a named session in tmux (refuses a live one), check its wrapper
  aia close <name> [--yes]             stop an idle session and remove its tmux window (without --yes: show only)
                                       mcode/codex roles (wake-list entries with adapter = mcode|codex) are raised and closed
                                       as their own tmux windows (codex: with AIMOST_ROLE and the mapped session resumed)
  aia forget <name>… | --match GLOB [--stopped] [--dry]   remove names from the panel's known-agents registry (the tree no
                                       longer shows them as «не запущен»; recipe, transcript, usage stay)
  aia provider <name>                  provider alias and launcher of the session's recipe, and whether a person set it
  aia provider disable <alias> --move-to <target> [--dry] [--keep-config]   retire a provider: move its sessions to the
                                       target, list role files still naming it, drop its alias from the user config
  aia identity ls|check|fix|undo …     bring an identity wrapper to the AIA_INNER contract (fix shows a diff; --yes writes, with a backup)
  aia check                            live sessions started around their wrapper (exit 1 if any)
  aia session show|set <name> …        a session's whole configuration: read it, change it (model, provider, identity, window, ping…)
  aia session copy <from> <to>         a new named session from a recipe (role, identity, provider, flags, settings)
  aia session-config [args…]           this session's settings in one command (the /session-config hook or a Codex role's skill)
  aia agent show|ls|check [<name>] [--json]   an agent as one view: role, harness, recipe, settings, home, memory, plugins, manifest (read-only)
  aia recipe show|set|off [...]        the return recipe of a named session
  aia node tree --json                 this machine's agents as JSON for a panel that polls it over ssh (read-only)
  aia node read <path>                 one text document of this node as JSON for the panel's file viewer (read-only)
  aia ask once [--dry-run]             type answers given in chat into the open question dialogs (`ask watch`: the hook's watcher)
  aia hook stop|session-start|budget   Claude Code hooks (JSON on stdin); Codex roles use `stop` and `budget` too
  aia codex-hooks install|remove|status|check   the engine's hooks in Codex's hooks.json (Stop self-compact, PostToolUse budget) and their trust

`aia playbook` / `aia plan` moved to ai-playbooks (`aipb playbook …`); here they only print a notice (one release).
"""

from __future__ import annotations

import importlib
import os
import sys

from . import __version__

MODULES = {"home": "cli_home", "compact": "compact", "clear": "compact:clear_main", "tab": "tab", "idle": "idle", "sleep": "sleep", "dispatch": "dispatch", "offpeak": "offpeak", "restart": "session:cli_restart",
           "key": "cli_key", "pack": "cli_pack", "stats": "stats", "usage": "usage", "dashboard": "dashboard", "tiers": "cli_tiers", "launch": "cli_launch", "providers": "cli_providers", "steps": "cli_steps", "hook": "hooks", "recipe": "cli_recipe", "session": "session", "node": "node", "transcript": "transcript", "limits": "limits",
           "identity": "identity_tool", "up": "session:cli_up", "close": "session:cli_close", "provider": "sessions:provider", "check": "sessions:check", "forget": "session:cli_forget", "codex-hooks": "codex_hooks", "session-config": "session_config", "config": "cli_config", "agent": "cli_agent", "fallback": "fallback", "rebalance": "rebalance", "proxy": "proxy_failover", "pi": "cli_pi", "ask": "ask_answer", "tasks": "tasks"}
MOVED = ("aia playbook moved to ai-playbooks: install the ai-playbooks plugin and use `aipb playbook …` "
         "(github.com/lucard17/ai-playbooks)")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[0] in ("--version", "version"):
        print("aia " + __version__)
        return 0
    if argv[0] in ("playbook", "plan"):  # one-release stub
        print(MOVED, file=sys.stderr)
        return 3
    mod = MODULES.get(argv[0])
    if not mod:
        print("aia: unknown command %r\n\n%s" % (argv[0], __doc__.strip()), file=sys.stderr)
        return 2
    mod, _, func = mod.partition(":")
    return getattr(importlib.import_module("aia." + mod), func or "main")(argv[1:])
