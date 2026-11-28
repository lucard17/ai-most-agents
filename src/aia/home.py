"""Work home pinned to a session id (home spec). The pin file is at config `home.pin` with `{session_id}`; its first
line is the home path, absolute or relative to the project root."""

from __future__ import annotations

import os
import time
from typing import Optional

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


def describe(home: str) -> str:
    age = context_age(home)
    return "%s (context.md: %s)" % (home, "missing" if age is None else "updated %d min ago" % (age // 60))


def set_home(cfg: dict, sid: str, target: str) -> str:
    root = cfg["_root"]
    absolute = target if os.path.isabs(target) else os.path.join(root, target)
    os.makedirs(absolute, exist_ok=True)
    pin = pin_path(cfg, sid)
    os.makedirs(os.path.dirname(pin), exist_ok=True)
    rel = os.path.relpath(absolute, root)
    with open(pin, "w", encoding="utf-8") as f:
        f.write((target if os.path.isabs(target) or rel.startswith("..") else rel) + "\n")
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
