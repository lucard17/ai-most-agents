"""Processes via /proc (Linux). `$AISESS_PROC` replaces /proc (tests). Where /proc is absent every helper returns
"unknown" (None / empty) and callers fall back to the multiplexer's own data."""

from __future__ import annotations

import os
from typing import Dict, List, Optional


def root() -> str:
    return os.environ.get("AISESS_PROC") or "/proc"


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
        if not p or p <= 1:
            return
        yield p


def is_claude(pid: int) -> bool:
    args = cmdline(pid)
    return bool(args) and os.path.basename(args[0]) in ("claude", "claude.exe")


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
