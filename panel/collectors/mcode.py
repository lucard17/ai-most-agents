"""MiniMax Code (`mcode`, tmux command `minimax-code`) windows: status, model, context and idle time — read only.

Model and context come from the pane's bottom line (`✦ <model> · … Context N% left`), the status from the tail of the
session journal `~/.minimax/v2/sessions/<y>/<m>/<d>/<time>-session_<base64url(id)>/messages.jsonl`. Window name → session id:
`~/.local/state/aimost/adapters/mcode-sessions.json`. Nothing here raises: a missing or unreadable source is "no data".
"""
import base64, glob, json, os, re, subprocess, threading, time

COMMAND = "minimax-code"
TAIL = 64 * 1024
TTL = 2.0
STALE = 600
MARK = {"работает": "🔨", "простой": "💤"}
_open = open
_cache = {}
_paths = {}
_lock = threading.Lock()


def map_path():
    return os.environ.get("AIA_MCODE_SESSIONS") or os.path.expanduser("~/.local/state/aimost/adapters/mcode-sessions.json")


def sessions_root():
    return os.environ.get("AIA_MCODE_ROOT") or os.path.expanduser("~/.minimax/v2/sessions")


def parse_pane(text):
    """Model and used context % from the last lines of a pane; None for what is not there."""
    model = ctx = None
    for ln in reversed([l for l in (text or "").splitlines() if l.strip()][-6:]):
        m = re.search(r"Context\s+(\d+)%\s+left", ln)
        if m and ctx is None:
            ctx = max(0, min(100, 100 - int(m.group(1))))
        s = re.search(r"✦\s*(.+?)(?:\s+·|\s*│|$)", ln)
        if s and model is None:
            model = s.group(1).strip() or None
        if ctx is not None and model is not None:
            break
    return {"model": model, "ctx": ctx}


def session_id(name, path=None):
    try:
        with _open(path or map_path()) as f:
            v = json.load(f).get(name)
        return v if isinstance(v, str) and v else None
    except (OSError, ValueError, AttributeError):
        return None


def find_journal(sid, root=None):
    """messages.jsonl of the session dir whose name ends with base64url(session id), else None."""
    if not sid:
        return None
    enc = base64.urlsafe_b64encode(sid.encode()).decode().rstrip("=")
    hits = glob.glob(os.path.join(glob.escape(root or sessions_root()), "*", "*", "*", f"*-session_{glob.escape(enc)}", "messages.jsonl"))
    return max(hits, key=lambda p: os.path.getmtime(p)) if hits else None


def _tail_lines(path, size_cap=1024 * 1024):
    """Lines of the file's tail, growing the window (64 KB up to ~1 MB) until a full line is inside; (lines, mtime)."""
    with _open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        n = TAIL
        while True:
            f.seek(max(0, size - n))
            data = f.read(n)
            lines = data.decode("utf-8", "replace").splitlines()
            if size <= n or n >= size_cap or len(lines) > 1 or (lines and _parse(lines[-1])):
                break
            n *= 2
    return lines, os.path.getmtime(path)


def _parse(ln):
    try:
        v = json.loads(ln)
        return v if isinstance(v, dict) else None
    except ValueError:
        return None


def journal_status(path, now=None):
    """{status, idle} from the tail of a journal. Assistant with any stopReason but toolUse → простой + idle (s), the raw value in `detail`. Anything else last (user, toolResult,
    toolUse, no stopReason) → работает while the file is fresher than STALE seconds, else unknown (the session likely died)."""
    none = {"status": None, "idle": None}
    if not path:
        return none
    try:
        lines, mtime = _tail_lines(path)
    except OSError:
        return none
    age = max(0, int((now if now is not None else time.time()) - mtime))
    for ln in reversed(lines):
        msg = (_parse(ln) or {}).get("message")
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        reason = msg.get("stopReason")
        if role == "assistant" and isinstance(reason, str) and reason and reason != "toolUse":
            return {"status": "простой", "idle": age, "detail": reason[:40]}      # stop, length, error, aborted, unknown: the turn is over
        if role in ("user", "assistant", "toolResult"):
            return {"status": "работает", "idle": None} if age <= STALE else none
    return none


def find_journal_cached(wid, sid, root=None):
    """find_journal, remembered per window and session id (the glob runs once, not on every tree build)."""
    hit = _paths.get(wid)
    if hit and hit[0] == sid and hit[1] and os.path.exists(hit[1]):
        return hit[1]
    p = find_journal(sid, root=root)
    _paths[wid] = (sid, p)
    return p


def forget_except(wids):
    for w in [w for w in _paths if w not in wids]:
        _paths.pop(w, None)
    for w in [w for w in _cache if w not in wids]:
        _cache.pop(w, None)


def info(name, pane_text=None, map_path=None, root=None, now=None, wid=None):
    out = dict(parse_pane(pane_text))
    try:
        sid = session_id(name, path=map_path)
        if not sid:
            out["detail"] = "нет сессии"
        out.update(journal_status(find_journal_cached(wid, sid, root=root) if wid else find_journal(sid, root=root), now=now))
    except Exception:
        out.update(status=None, idle=None)
    out.setdefault("status", None)
    out.setdefault("idle", None)
    res = {"status": out["status"], "idle": out["idle"], "model": out["model"], "ctx": out["ctx"]}
    if out.get("detail"):
        res["detail"] = out["detail"]
    return res


def capture(wid):
    try:
        return subprocess.run(["tmux", "capture-pane", "-p", "-t", wid], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def cached_info(name, wid, ttl=TTL):
    """info() of a window, pane and journal read at most once per `ttl` seconds."""
    with _lock:
        hit = _cache.get(wid)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = info(name, pane_text=capture(wid), wid=wid)
    with _lock:
        _cache[wid] = (time.time(), val)
    return val


def apply(it, d):
    """Put the facts on a tree item: launcher, and what is known of status, model, context, idle."""
    it["launcher"] = "mcode"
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
    return it
