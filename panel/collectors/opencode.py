"""OpenCode V2 (`opencode2`) windows: status, model, context and idle time from the V2 service — read only.

Window name → session id: `~/.local/state/aimost/adapters/opencode-sessions.json` (env `AIA_OPENCODE_SESSIONS`); the
service discovery file `<state>/opencode/service.json` (env `AIA_OPENCODE_SERVICE`). Status: `waiting` — a pending
permission request or open form (`ждёт вас`), `busy` — in `/api/session/active` (`работает`), `idle` (`простой`).
Context: `window.measured` of `GET /api/experimental/session/{id}/context/usage` over `window.limit`. Nothing here
raises: a missing or unreadable source is "no data".
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))

COMMANDS = ("opencode2", "opencode.exe")   # `opencode` on PATH is V1; the V2 npm binary is `opencode2` / `opencode.exe`
TTL = 2.0
MARK = {"работает": "🔨", "простой": "💤", "ждёт вас": "✋"}
_cache = {}
_lock = threading.Lock()


def _aia():
    from aia import opencode
    return opencode


def session_id(name, path=None):
    try:
        return _aia().session_id(name, path)
    except Exception:
        return None


def info(name, now=None):
    out = {"status": None, "idle": None, "model": None, "ctx": None, "tokens": None}
    try:
        oc = _aia()
        sid = oc.session_id(name)
        if not sid:
            out["detail"] = "нет сессии"
            return out
        inf = oc.session_info(None, sid)
        if not isinstance(inf, dict):
            out["detail"] = "сервис не отвечает"
            return out
        u = oc.session_usage(None, sid) or {}
        w = u.get("window") or {}
        m = inf.get("model") or w.get("model") or {}
        if isinstance(m, dict) and m.get("id"):
            out["model"] = ("%s/%s" % (m.get("providerID"), m.get("id"))) if m.get("providerID") else str(m["id"])
        tok, win = w.get("measured"), w.get("limit")
        if isinstance(tok, (int, float)) and isinstance(win, (int, float)) and win > 0:
            out["tokens"] = tok
            out["ctx"] = round(100 * tok / win)
        st, why = oc.status(None, name)
        if st == "waiting":
            out["status"] = "ждёт вас"
            out["detail"] = why
        elif st == "busy":
            out["status"] = "работает"
        elif st == "idle":
            out["status"] = "простой"
            tm = inf.get("time") or {}
            idle_ms = tm.get("idle")
            if isinstance(idle_ms, (int, float)) and idle_ms > 0:
                out["idle"] = max(0, int((now if now is not None else time.time()) - idle_ms / 1000.0))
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
    it["launcher"] = "opencode"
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
