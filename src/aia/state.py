"""Plugin state and logs: $AIA_STATE_DIR, else $XDG_RUNTIME_DIR/ai-most-agents, else ~/.local/state/ai-most-agents.

Runtime dir is preferred: requests are meaningless after a reboot. Directories are created with mode 0700.
"""

from __future__ import annotations

import os
import time


def state_dir(*parts: str) -> str:
    base = os.environ.get("AIA_STATE_DIR")
    if not base:
        rt = os.environ.get("XDG_RUNTIME_DIR")
        base = os.path.join(rt, "ai-most-agents") if rt and os.path.isdir(rt) else os.path.join(
            os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "ai-most-agents")
    path = os.path.join(base, *parts)
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def data_dir(*parts: str) -> str:
    """Durable per-user data that must survive a reboot (pins): $AIA_DATA_DIR, else $XDG_STATE_HOME/ai-most-agents,
    else ~/.local/state/ai-most-agents. Never the runtime dir."""
    base = os.environ.get("AIA_DATA_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "ai-most-agents")
    path = os.path.join(base, *parts)
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def now() -> float:
    v = os.environ.get("AIA_NOW")
    return float(v) if v else time.time()


def log(component: str, msg: str) -> None:
    try:
        with open(os.path.join(state_dir(), component + ".log"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def read_log(component: str) -> str:
    try:
        with open(os.path.join(state_dir(), component + ".log"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""
