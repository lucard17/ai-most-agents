"""Work home pinned to a session id (home spec). The pin file is at config `home.pin` with `{session_id}`; its first
line is the home path, absolute or relative to the project root.

Default home: `<main copy of the repo>/.work/<session name>/`; `.work/` keeps itself out of git with a `.gitignore` of `*`.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from typing import Optional, Tuple

WORK = ".work"

from . import config, state


def pin_path(cfg: dict, sid: str) -> str:
    return config.expand(cfg["home"]["pin"].replace("{session_id}", sid), cfg["_root"])


def home_of(cfg: dict, sid: str) -> Optional[str]:
    try:
        with open(pin_path(cfg, sid), encoding="utf-8") as f:
            line = f.readline().strip()
    except OSError:
        return None
    if not line:
        return None
    return line if os.path.isabs(line) else os.path.join(cfg["_root"], line)


def context_age(home: str) -> Optional[float]:
    try:
        return state.now() - os.stat(os.path.join(home, "context.md")).st_mtime
    except OSError:
        return None


def context_stale(cfg: dict, sid: str, repeat: bool = False) -> str:
    """Why a typed compaction/clear of session `sid` must not happen: "" when it may (no pinned home, or its
    `context.md` is no older than `compact.context_max_age`), else the reason in one line. The rule of `aia compact
    request` (exit 4): a reset over an absent or stale `context.md` loses the state. `repeat` words the fix for the
    person who files the request (write it, then repeat the request) instead of the idle pass."""
    h = home_of(cfg, sid) if sid else None
    if not h:
        return ""
    age = context_age(h)
    ctx = os.path.join(h, "context.md")
    if age is None:
        if repeat:
            return ("no %s — write it (/pre-compact: facts, decisions with quotes, next step, what not to do) and "
                    "repeat the request" % ctx)
        return "no %s — write it (/pre-compact) first" % ctx
    if age > cfg["compact"]["context_max_age"]:
        return "%s not updated for %d min — rewrite it in place (/pre-compact) %s" % (
            ctx, age // 60, "and repeat the request" if repeat else "first")
    return ""


def focus_path(home: str) -> str:
    """The home's brief for the first moves: `focus.md` next to `context.md` (the first file of the home)."""
    return os.path.join(home, "focus.md")


def focus_text(home: str) -> str:
    """`focus.md` of the home as one whitespace-normalized line; "" when the file is absent or unreadable."""
    try:
        with open(focus_path(home), encoding="utf-8") as f:
            return " ".join(f.read().split())
    except OSError:
        return ""


def calling_session(cfg: Optional[dict] = None) -> Tuple[str, str]:
    """(session name, session id) of the session a command runs in: `CLAUDE_CODE_SESSION_ID` (the name is the
    transcript's custom title), or the role mapped for the cwd in an mcode / Codex / OpenCode shell; ("", "") outside."""
    from . import claude, codex, mcode, opencode
    sid = mcode.calling_session_id(cfg) or codex.calling_session_id(cfg) or opencode.calling_session_id(cfg)
    if not sid:
        return "", ""
    name = (claude.session_title(sid) or mcode.role_of_session(sid) or codex.role_of_session(sid)
            or opencode.role_of_session(sid) or "")
    return name, sid


def describe(home: str) -> str:
    age = context_age(home)
    return "%s (context.md: %s)" % (home, "missing" if age is None else "updated %d min ago" % (age // 60))


def _git(cwd: str, *args: str) -> str:
    try:
        p = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def main_copy(path: str) -> str:
    """Top of the MAIN working copy of the repo `path` is in (not a linked worktree: `git worktree remove` would take
    the home with it); "" — not in a git work tree."""
    if not _git(path, "rev-parse", "--show-toplevel"):
        return ""
    common = _git(path, "rev-parse", "--git-common-dir")
    if not common:
        return ""
    common = os.path.normpath(os.path.join(path, common))
    if os.path.basename(common) == ".git":
        return os.path.dirname(common)
    return _git(path, "rev-parse", "--show-toplevel")


def in_linked_worktree(path: str) -> bool:
    d = path
    while d and not os.path.isdir(d):
        d = os.path.dirname(d)
    git_dir, common = _git(d, "rev-parse", "--git-dir"), _git(d, "rev-parse", "--git-common-dir")
    return bool(git_dir and common) and os.path.normpath(os.path.join(d, git_dir)) != os.path.normpath(
        os.path.join(d, common))


def default_home(sid: str, cwd: str) -> Tuple[str, str]:
    """(home, "") or ("", why not): `<main copy>/.work/<session name>`."""
    from . import claude, mcode, codex, opencode
    name = (claude.session_title(sid) or mcode.role_of_session(sid) or codex.role_of_session(sid)
            or opencode.role_of_session(sid) or "")
    if not name:
        return "", "the session has no name — /rename it first (the home is named after the session)"
    top = main_copy(cwd)
    if not top:
        return "", ("%s is not in a git repository — cd into the repo of the work (or the meta repo of a multi-repo "
                    "task), or give the dir: aia home set <dir>" % cwd)
    return os.path.join(top, WORK, re.sub(r"[/\\\s]+", "-", name.strip())), ""


def ignore_work_dir(home: str) -> str:
    """If the home is inside a `.work/` dir, make that dir ignore itself (`.gitignore` = `*`); returns the file written
    or ""."""
    d = os.path.abspath(home)
    while True:
        if os.path.basename(d) == WORK:
            gi = os.path.join(d, ".gitignore")
            if os.path.exists(gi):
                return ""
            with open(gi, "w", encoding="utf-8") as f:
                f.write("*\n")
            return gi
        parent = os.path.dirname(d)
        if parent == d:
            return ""
        d = parent


def set_home(cfg: dict, sid: str, target: str) -> str:
    root = cfg["_root"]
    absolute = os.path.normpath(target if os.path.isabs(target) else os.path.join(root, target))
    os.makedirs(absolute, exist_ok=True)
    ignore_work_dir(absolute)
    pin = pin_path(cfg, sid)
    os.makedirs(os.path.dirname(pin), exist_ok=True)
    # relative only for a pin kept inside the project (a project's own pin format); a user-level pin is absolute,
    # so it means the same from whatever directory a tool runs
    rel = os.path.relpath(absolute, root)
    inside = not os.path.relpath(pin, root).startswith("..")
    with open(pin, "w", encoding="utf-8") as f:
        f.write((rel if inside and not os.path.isabs(target) and not rel.startswith("..") else absolute) + "\n")
    return absolute


def rebind(cfg: dict, old: str, new: str) -> str:
    """A resumed background session has a NEW id: move the pin to it, never over an existing one. Returns the home
    path moved, or ""."""
    if not old or not new or old == new:
        return ""
    src, dst = pin_path(cfg, old), pin_path(cfg, new)
    if not os.path.isfile(src) or os.path.exists(dst):
        return ""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.replace(src, dst)
    return home_of(cfg, new) or ""


def wait_sid_by_name(name: str, tries: int = 20, pause: float = 3) -> Optional[str]:
    """sessionId of the live session with this name (a resumed session appears after a while)."""
    from . import claude
    for i in range(tries):
        rows = claude.by_name(name)
        if rows:
            return rows[0].get("sessionId")
        if i < tries - 1:
            time.sleep(pause)
    return None
