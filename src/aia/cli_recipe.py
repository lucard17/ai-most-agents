"""aia recipe show [<name>] | set [<name>] cwd <dir> | set [<name>] agent <role>|- | set [<name>] launcher <program>|claude
| set [<name>] args '<flags>'|- | off — the return recipe of a named session.

Without <name>: the calling session (CLAUDE_CODE_SESSION_ID → its name). A field set here is kept by the SessionStart
hook, which otherwise refreshes the recipe at every start. `launcher`: the program a return starts with (a wrapper that
runs claude on another provider); `claude` — plain claude; a program that is not on PATH is refused. `args`: the person's own
extras of the launch line (`--add-dir x`, a hand-written `--settings`…), one shell-quoted line; `-` clears them. A return is
built from the recipe alone, so what `show` prints under `args` is exactly what comes back."""

from __future__ import annotations

import json
import os
import sys

from . import claude, recipe


def _own_name() -> str:
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    return (claude.session_title(sid) or "") if sid else ""


def _set(name: str, rest: list) -> int:
    if not name:
        print("aia recipe: call it from a named Claude Code session", file=sys.stderr)
        return 2
    value = None if rest[1] == "-" and rest[0] == "agent" else rest[1]
    try:
        p = recipe.set_field(name, rest[0], value)
    except ValueError as e:
        print("aia recipe: %s: %s" % (rest[0], e), file=sys.stderr)
        return 1
    except KeyError:
        print("aia recipe: no recipe for %r yet (it is written at session start)" % name, file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print("aia recipe: not a directory: %s" % e, file=sys.stderr)
        return 2
    except recipe.NotOnPath as e:
        print("aia recipe: %s is not an executable on PATH (nor an absolute path to one)" % e, file=sys.stderr)
        return 2
    print("aia recipe: %s = %s (%s)" % (rest[0], value or ("claude" if rest[0] == "launcher" else value), p))
    if rest[0] == "agent":
        # live 2026-11-28: Claude Code keeps the role in the transcript ("agentSetting") and `--resume` brings it
        # back without the flag — the same conversation cannot drop its role
        print("aia recipe: note — a resumed conversation keeps the role it was started with (Claude Code stores it "
              "in the transcript); %s takes effect for a new conversation of this name."
              % ("dropping the role" if value is None else "a different role"), file=sys.stderr)
    return 0


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("show", [])
    if cmd == "show":
        name = rest[0] if rest else _own_name()
        rec = recipe.read(name) if name else None
        if not rec:
            print("aia recipe: no recipe for %r (%s)" % (name, recipe.path(name) if name else "session has no name"),
                  file=sys.stderr)
            return 1
        print(json.dumps(rec, ensure_ascii=False, indent=1))
        for flag in rec.get("args_skipped") or []:
            print("aia recipe: warning — %s was not recorded: the token after it is another flag (it would eat that flag at a "
                  "return). Set the extras by hand: aia recipe set %s args '<flags>'" % (flag, name), file=sys.stderr)
        return 0
    if cmd == "set" and len(rest) == 3 and rest[1] in recipe.EDITABLE:  # `set <name> <field> <value>`
        return _set(rest[0], rest[1:])
    if cmd == "set" and len(rest) == 2 and rest[0] in recipe.EDITABLE:
        return _set(_own_name(), rest)
    if cmd == "off" and not rest:
        name = _own_name()
        if not name or not recipe.remove(name):
            print("aia recipe: nothing to remove", file=sys.stderr)
            return 1
        print("aia recipe: removed for %r" % name)
        return 0
    print(__doc__, file=sys.stderr)
    return 2
