"""rm-home — the hygiene hook (home spec): a plain `rm` inside the session's own folders skips the permission flow.

A PreToolUse event on Bash answers `allow` when the command is exactly `rm` [flags…] [paths…] and every path
resolves (through realpath, no `..`, no substitution, no chaining) inside the session's home — the same chain
`aia home show` walks (the pin file, then the launcher's `AIA_HOME_PIN`, then the default `<repo>/.work/<name>/`)
— or under a scratch path carrying the session's own id as a path element. Silent everywhere else: the hook never
denies and never deletes anything itself; an unresolvable home and any error end in silence (exit 0, no output).
"""

from __future__ import annotations

import json
import os
import shlex
from typing import Optional

from . import config, home

# characters the shell gives a meaning beyond a literal path: such a command is never a plain `rm` (globs are
# allowed, but only in a path — a flag made of them fails the flag checks below)
_BAD_CHARS = "$(){}!#\\;`&|<>\n\r"
# long options of `rm` that take no value: one that does could swallow the next path as its argument
_PLAIN_LONG = frozenset(("--recursive", "--force", "--verbose", "--dir", "--no-preserve-root", "--one-file-system"))
_GLOBS = "*?"


def resolve_home(cfg: dict, sid: str, cwd: str) -> Optional[str]:
    """The session's own home: the pin file, then the launcher's `--home` (AIA_HOME_PIN), then the default
    `<main copy>/.work/<session name>/`; None when none of them names a home."""
    h = home.home_of(cfg, sid)
    if not h:
        pin = (os.environ.get("AIA_HOME_PIN") or "").strip()
        if pin:
            h = pin if os.path.isabs(pin) else os.path.join(cfg["_root"], pin)
    if not h:
        h, _why = home.default_home(sid, cwd or os.getcwd())
    return h or None


def _plain_flag(tok: str) -> bool:
    if tok.startswith("--"):
        return tok in _PLAIN_LONG
    return all(c.isalnum() for c in tok[1:])


def decide(command: str, home_dir: str, sid: str, cwd: str) -> bool:
    """True only for a plain `rm` whose every target lies inside the own home (or is a path carrying the session
    id): parsed conservatively, containment by realpath, nothing is rewritten."""
    if not isinstance(command, str) or not command.strip() or any(c in command for c in _BAD_CHARS):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    if tokens[:1] != ["rm"] or len(tokens) < 2:
        return False
    recursive, paths, rest = False, [], False
    for tok in tokens[1:]:
        if not rest and tok == "--":
            rest = True
            continue
        if not rest and tok.startswith("-") and len(tok) > 1:  # a lone `-` names a file called "-"
            if not _plain_flag(tok):
                return False
            if tok == "--recursive" or (not tok.startswith("--") and ("r" in tok or "R" in tok)):
                recursive = True
            continue
        if not tok:
            return False
        paths.append(tok)
    if not paths:
        return False
    home_r = os.path.realpath(home_dir)
    base = os.path.realpath(cwd or os.getcwd())
    for p in paths:
        if p.startswith("~") or ".." in p.split("/"):
            return False
        globbed = any(c in p for c in _GLOBS)
        target = p
        if globbed:
            # only the part before the first glob char is a literal directory; the globbed part can name no escape
            head = p[:min(i for i in (p.find(c) for c in _GLOBS) if i >= 0)]
            head = head[: head.rfind("/") + 1]
            target = base if not head else (head if head.startswith("/") else os.path.join(base, head))
        elif not p.startswith("/"):
            target = os.path.join(base, p)
        rp = os.path.realpath(target)
        if sid and sid in rp.split(os.sep):  # scratch carrying this session's own id
            continue
        if rp == home_r:  # the home itself: a directory removal (-r, or a glob of its contents) only
            if not (recursive or globbed):
                return False
            continue
        if not rp.startswith(home_r + os.sep):
            return False
    return True


def handle(data: dict) -> None:
    """PreToolUse/Bash: print the allow decision for a plain `rm` inside the own folders, stay silent otherwise."""
    try:
        if data.get("tool_name") != "Bash":
            return
        ti = data.get("tool_input")
        command = ti.get("command") if isinstance(ti, dict) else None
        if not isinstance(command, str) or not command.strip():
            return
        sid = data.get("session_id") or ""
        cwd = data.get("cwd") or ""
        home_dir = resolve_home(config.load(cwd or None), sid, cwd)
        if not home_dir or not decide(command, home_dir, sid, cwd):
            return
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "a plain rm inside the session's own folders (ai-most-agents hygiene)",
        }}))
    except Exception:  # silence over anything: the hook never denies, never fails the session
        pass
