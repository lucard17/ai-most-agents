"""Argument scanning and messages shared by the cli_* modules.

A tiny scanner instead of argparse: argparse words its errors its own way, and the text of the CLI is a contract.
`scan` knows three kinds of tokens — boolean flags, flags with a value, positionals — and reports a problem as a
`Bad` carrying the kind and the token, so every command words it the way it always did.

  missing  a flag with a value is the last token, or its value starts with `--` (it would swallow the next flag:
           `--match --dry` must not turn the dry run into a real one)
  unknown  a token starting with `-` that is not declared
  extra    one positional too many (when `max_pos` is set)
"""

from __future__ import annotations

import sys
from typing import Dict, List, Sequence, Tuple


class Bad(Exception):
    def __init__(self, kind: str, token: str):
        super().__init__("%s: %s" % (kind, token))
        self.kind = kind  # "missing" | "unknown" | "extra"
        self.token = token


def scan(argv: Sequence[str], flags: Sequence[str] = (), values: Sequence[str] = (), repeat: Sequence[str] = (),
         max_pos: int = -1, aliases: Dict[str, str] = None) -> Tuple[dict, List[str]]:
    """-> (options, positionals). Boolean flags give True; value flags give the string (the last one given) or None;
    `repeat` flags give a list. `aliases` maps a spelling to the canonical flag (`-n` -> `--name`)."""
    aliases = aliases or {}
    opts: dict = {f: False for f in flags}
    opts.update({f: None for f in values})
    for f in repeat:
        opts[f] = []
    pos: List[str] = []
    i = 0
    while i < len(argv):
        a = aliases.get(argv[i], argv[i])
        if a in flags:
            opts[a] = True
        elif a in values or a in repeat:
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise Bad("missing", a)
            if a in repeat:
                opts[a].append(argv[i + 1])
            else:
                opts[a] = argv[i + 1]
            i += 1
        elif a.startswith("-"):
            raise Bad("unknown", a)
        else:
            if 0 <= max_pos <= len(pos):
                raise Bad("extra", a)
            pos.append(a)
        i += 1
    return opts, pos


def number(text: str, what: str, cmd: str, lo: int = None):
    """int(text), or None after `cmd: <what> needs a number` on stderr."""
    try:
        n = int(text)
    except (TypeError, ValueError):
        n = None
    if n is None or (lo is not None and n < lo):
        say("%s: %s needs a number" % (cmd, what), err=True)
        return None
    return n


def say(msg: str, err: bool = False) -> None:
    print(msg, file=sys.stderr if err else sys.stdout)


def fail(msg: str, code: int = 2) -> int:
    """Print `msg` on stderr and return the exit code (`return cliargs.fail(...)`)."""
    print(msg, file=sys.stderr)
    return code
