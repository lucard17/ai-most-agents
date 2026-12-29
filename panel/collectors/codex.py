"""Codex (`codex`) windows: status, model and idle time from the session rollout — read only.

Window name → session id: `~/.local/state/aimost/adapters/codex-sessions.json` (env `AIA_CODEX_SESSIONS`); rollouts under
`~/.codex/sessions` (env `AIA_CODEX_ROOT`). Nothing here raises: a missing or unreadable source is "no data".
"""
import os
import sys
import threading
import time

from . import _engine  # noqa: F401  (src on sys.path, once)
from . import status as sts

COMMAND = "codex"
COMMANDS = (COMMAND,)
TTL = 2.0
_cache = {}
_lock = threading.Lock()


def map_path():
    return os.environ.get("AIA_CODEX_SESSIONS") or os.path.expanduser("~/.local/state/aimost/adapters/codex-sessions.json")


def sessions_root():
    return os.environ.get("AIA_CODEX_ROOT") or os.path.expanduser("~/.codex/sessions")


def session_id(name, path=None):
    try:
        import json
        with open(path or map_path(), encoding="utf-8") as f:
            v = json.load(f).get(name)
        return v if isinstance(v, str) and v else None
    except (OSError, ValueError, AttributeError):
        return None


def info(name, map_path_arg=None, root=None, now=None):
    out = {"status": None, "idle": None, "model": None, "ctx": None, "tokens": None, "ctx_window": None}
    try:
        sid = session_id(name, path=map_path_arg)
        if not sid:
            out["detail"] = "нет сессии"
            return out
        from aia import codex as acodex
        p = acodex.find_rollout(sid, root or sessions_root())
        if not p:
            out["detail"] = "нет журнала"
            return out
        st = acodex.rollout_status(p, now)
        out["model"] = st.get("model")
        out["tokens"] = st.get("tokens")
        tok, win = st.get("tokens"), st.get("window")
        if isinstance(win, (int, float)) and win > 0:
            out["ctx_window"] = int(win)
            if isinstance(tok, (int, float)):
                out["ctx"] = round(100 * tok / win)
        if st.get("status") == "busy":
            out["status"] = sts.WORKING
        elif st.get("status") == "idle":
            out["status"] = sts.IDLE
            out["idle"] = st.get("idle")
    except Exception:
        pass
    return out


def cached_info(name, wid, ttl=TTL):
    with _lock:
        hit = _cache.get(wid)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = info(name)
    with _lock:
        _cache[wid] = (time.time(), val)
    return val


def forget_except(wids):
    for w in [w for w in _cache if w not in wids]:
        _cache.pop(w, None)


def apply(it, d):
    return sts.put_facts(it, "codex", d)
