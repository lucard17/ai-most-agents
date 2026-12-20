"""Codex (`codex`) windows: status, model and idle time from the session rollout — read only.

Window name → session id: `~/.local/state/aimost/adapters/codex-sessions.json` (env `AIA_CODEX_SESSIONS`); rollouts under
`~/.codex/sessions` (env `AIA_CODEX_ROOT`). Nothing here raises: a missing or unreadable source is "no data".
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))

COMMAND = "codex"
TTL = 2.0
MARK = {"работает": "🔨", "простой": "💤"}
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
    out = {"status": None, "idle": None, "model": None, "ctx": None, "tokens": None}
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
        if isinstance(tok, (int, float)) and isinstance(win, (int, float)) and win > 0:
            out["ctx"] = round(100 * tok / win)
        if st.get("status") == "busy":
            out["status"] = "работает"
        elif st.get("status") == "idle":
            out["status"] = "простой"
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
    it["launcher"] = "codex"
    if d.get("status"):
        it["status"] = d["status"]
        it["mark"] = MARK.get(d["status"], it.get("mark", ""))
    if d.get("model"):
        it["model"] = d["model"]
    if d.get("ctx") is not None:
        it["ctx"] = d["ctx"]
    if d.get("detail"):
        it["detail"] = d["detail"]
    if d.get("idle") is not None:
        it["idle"] = d["idle"]
    if d.get("tokens") is not None:
        it["tokens"] = d["tokens"]
    return it
