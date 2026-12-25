"""Processes via /proc (Linux). `$AIA_PROC` replaces /proc (tests). Where /proc is absent every helper returns
"unknown" (None / empty) and callers fall back to the multiplexer's own data."""

from __future__ import annotations

import json
import os
from typing import Dict, Iterable, List, Optional


def root() -> str:
    return os.environ.get("AIA_PROC") or "/proc"


def _read(pid: int, name: str) -> Optional[bytes]:
    try:
        with open(os.path.join(root(), str(pid), name), "rb") as f:
            return f.read()
    except OSError:
        return None


def parent(pid: int) -> Optional[int]:
    data = _read(pid, "status")
    if data:
        for line in data.decode("utf-8", "replace").splitlines():
            if line.startswith("PPid:"):
                try:
                    return int(line.split()[1])
                except (IndexError, ValueError):
                    return None
    stat = _read(pid, "stat")
    if stat:
        s = stat.decode("utf-8", "replace")
        try:
            return int(s[s.rindex(")") + 2:].split()[1])
        except (ValueError, IndexError):
            return None
    return None


def cmdline(pid: int) -> List[str]:
    data = _read(pid, "cmdline")
    return [a.decode("utf-8", "replace") for a in data.split(b"\0")[:-1]] if data else []


def process_cwd(pid: Optional[int]) -> str:
    """The real working directory of `pid` (`/proc/<pid>/cwd`), or "" when it cannot be read."""
    try:
        path = os.readlink(os.path.join(root(), str(pid), "cwd")) if pid else ""
    except OSError:
        return ""
    return "" if path.endswith(" (deleted)") else path  # the launch directory is gone: no place to come back to


def environ_known(pid: int) -> Optional[Dict[str, str]]:
    """The environment of `pid`, or None when it cannot be read (no such process, no /proc, no permission): an empty
    dict is a process that really has no variables, None is "unknown" — callers must not treat it as "no provider"."""
    data = _read(pid, "environ") if pid else None
    return None if data is None else environ(pid)


def environ(pid: int) -> Dict[str, str]:
    data = _read(pid, "environ")
    out = {}
    for item in (data or b"").split(b"\0"):
        if b"=" in item:
            k, v = item.split(b"=", 1)
            out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return out


def start(pid: int) -> str:
    """Start time (field 22 of stat) — tells a reused pid from the same process."""
    stat = _read(pid, "stat")
    if not stat:
        return ""
    s = stat.decode("utf-8", "replace")
    try:
        return s[s.rindex(")") + 2:].split()[19]
    except (ValueError, IndexError):
        return ""


def ancestors(pid: int, depth: int = 12):
    p = pid
    for _ in range(depth):
        p = parent(p)
        if not p or p < 1:
            return
        yield p


def is_claude(pid: int) -> bool:
    args = cmdline(pid)
    # `claude.exe daemon run` is the background daemon, not a session: its environment is not any session's
    return bool(args) and os.path.basename(args[0]) in ("claude", "claude.exe") and args[1:2] != ["daemon"]


def claude_ancestor(pid: Optional[int] = None, need_env: Optional[Dict[str, str]] = None) -> Optional[int]:
    """Nearest ancestor that is a `claude` process (and, if given, has these environment values)."""
    for p in ancestors(pid or os.getpid()):
        if not is_claude(p):
            continue
        if need_env:
            env = environ(p)
            if any(env.get(k) != v for k, v in need_env.items()):
                continue
        return p
    return None


CODEX_VALUE_FLAGS = {"-c", "--config", "-C", "--cd", "-m", "--model", "-s", "--sandbox",
                     "-a", "--ask-for-approval", "-p", "--profile", "--enable", "--disable", "--image", "-i",
                     "--add-dir", "--color", "-o", "--output-last-message", "--output-schema", "--remote"}


def codex_subcommand(argv: List[str]) -> str:
    """The subcommand of a `codex` argv (`exec`, `resume`, …; flag values skipped), "" when there is none."""
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--":
            return argv[i + 1] if i + 1 < len(argv) else ""
        if a in CODEX_VALUE_FLAGS:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        return a
    return ""


def codex_exec_ancestor(pid: Optional[int] = None) -> Optional[int]:
    """Nearest ancestor that is a non-interactive `codex exec` (or `codex review`): a turn without a person."""
    for p in ancestors(pid or os.getpid()):
        args = cmdline(p)
        if args and os.path.basename(args[0]) in ("codex", "codex.exe") and codex_subcommand(args) in ("exec", "e", "review"):
            return p
    return None


def is_bg_daemon(pid: int) -> bool:
    """`claude bg-spare` or the background daemon (`… daemon run`): `claude agents` may name it as a session's pid, but
    its environment is the daemon's, not the session's."""
    args = cmdline(pid)[1:]
    return any(a in ("bg-spare", "--bg-spare") for a in args) or any(
        a == "daemon" and b == "run" for a, b in zip(args, args[1:]))


def in_background(pid: Optional[int] = None) -> bool:
    """The calling Claude session runs in the background (claude --bg / its spare process)."""
    for p in ancestors(pid or os.getpid(), 10):
        args = cmdline(p)
        if any(a in ("--bg", "bg-spare", "--bg-spare") for a in args[1:]):
            return True
    return False


def children_map() -> Dict[int, List[int]]:
    kids: Dict[int, List[int]] = {}
    try:
        names = os.listdir(root())
    except OSError:
        return kids
    for n in names:
        if n.isdigit():
            p = parent(int(n))
            if p is not None:
                kids.setdefault(p, []).append(int(n))
    return kids


def descendants(pid: int, kids: Optional[Dict[int, List[int]]] = None) -> List[int]:
    kids = children_map() if kids is None else kids
    out, todo = [], list(kids.get(pid, []))
    while todo:
        c = todo.pop()
        out.append(c)
        todo.extend(kids.get(c, []))
    return out


def alive(pid: int) -> bool:
    return _read(pid, "stat") is not None


def proc_env(pid: int, keys: Iterable[str]) -> Dict[str, str]:
    """The named variables of a process: `--settings` in its cmdline first (that is how tiers and a slot's window are
    passed — they never reach /proc/<pid>/environ), then its environ. Several `--settings` flags are merged in order —
    a later one wins, as in Claude Code."""
    keys = tuple(keys)
    found: Dict[str, str] = {}
    argv = cmdline(pid)
    for i, a in enumerate(argv):
        v = argv[i + 1] if a == "--settings" and i + 1 < len(argv) else a[11:] if a.startswith("--settings=") else None
        if not v:
            continue
        try:
            env = (json.loads(v) or {}).get("env") or {}
        except (ValueError, AttributeError):
            try:  # --settings <file>
                with open(v, encoding="utf-8") as f:
                    env = (json.load(f) or {}).get("env") or {}
            except Exception:
                env = {}
        if not isinstance(env, dict):
            continue
        for k in keys:
            if k in env:
                found[k] = str(env[k])
    for k, v in environ(pid).items():
        if k in keys and k not in found:
            found[k] = v
    return found


def model_arg(pid: int) -> str:
    """The `--model <x>` / `--model=<x>` the process was started with ("" — none)."""
    argv = cmdline(pid)
    for i, a in enumerate(argv):
        if a == "--model" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--model="):
            return a[8:]
    return ""
