"""Questions of agents to the owner, as the panel shows them: a thin caller of ai-most's `aimost ask ls|show|answer`
(`docs/node-and-panel.md`, "Questions"). The registry is ai-most's — the panel keeps no copy: every read is a call
(cached a few seconds by the server), every answer is `aimost ask answer … --where panel`, and ai-most decides
(accepted / already / refused). No aimost, or one that has no `ask` command yet, is `available: false` with nothing
else — the sections of this feature stay hidden, no error noise."""
import json, os, re, shutil, subprocess, threading, time

from . import actions

TIMEOUT = 40
Q_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TEXT_MAX = 2000
EMPTY = {"available": False, "asks": [], "by_role": {}}


def _aimost():
    """Path of the ai-most CLI, "" when none (`AIA_AIMOST=-` means "no bridge", as in the core's `deliver.aimost`)."""
    v = os.environ.get("AIA_AIMOST")
    if v == "-":
        return ""
    return v or shutil.which("aimost", path=actions.ENV_PATH + ":" + os.environ.get("PATH", "")) or ""


def _run(args):
    """(rc, stdout, stderr); rc None when aimost is missing, did not start or did not answer in time."""
    exe = _aimost()
    if not exe:
        return None, "", "no aimost"
    try:
        r = subprocess.run([exe, "ask"] + list(args), capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, PATH=actions.ENV_PATH + ":" + os.environ.get("PATH", "")))
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, "", type(e).__name__
    return r.returncode, r.stdout or "", r.stderr or ""


def _obj(out):
    try:
        d = json.loads(out)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def row(r):
    """One question as the page needs it: the registry's fields plus `answerable` (no card in chat — the panel may answer)."""
    spec = r.get("spec") if isinstance(r.get("spec"), dict) else None
    return {"q": r.get("q"), "role": r.get("role") or "", "asked": r.get("asked") or "chat", "title": r.get("title") or "",
            "spec": spec, "to": r.get("to") or [], "at": r.get("at"), "state": r.get("state") or "open", "post": r.get("post") or None,
            "link": r.get("link") or None, "mirror": r.get("mirror") or None, "session": r.get("session") or None,
            "where": r.get("where"), "answer": r.get("answer"), "by": r.get("by"), "answerable": not r.get("post")}


def data():
    """{"available", "asks": [open questions, oldest first], "by_role": {role: n}} from `aimost ask ls --open --json`."""
    rc, out, _ = _run(["ls", "--open", "--json"])
    d = _obj(out) if rc == 0 else None
    if d is None or not isinstance(d.get("questions"), list):
        return dict(EMPTY, asks=[], by_role={})
    asks = [row(r) for r in d["questions"] if isinstance(r, dict) and r.get("q") and (r.get("state") or "open") == "open"]
    asks.sort(key=lambda a: a["at"] or 0)
    by_role = {}
    for a in asks:
        by_role[a["role"]] = by_role.get(a["role"], 0) + 1
    return {"available": True, "asks": asks, "by_role": by_role}


def show(q):
    """One question (`aimost ask show <q> --json`) or None."""
    if not Q_RE.match(q or ""):
        return None
    rc, out, _ = _run(["show", q, "--json"])
    d = _obj(out) if rc == 0 else None
    return row(d) if d and d.get("q") else None


def for_item(asks, name, sid=None):
    """Open questions of one session: by role name; a terminal question also by the session id when the card knows it."""
    return [a for a in asks if a["role"] == name or (sid and a["asked"] == "terminal" and a.get("session") == sid)]


def attach(items, asks, sid_of=None):
    """Write `asks` (the number of open questions) into the tree items that have some."""
    for it in items:
        sid = sid_of(it.get("name")) if sid_of else None
        n = len(for_item(asks, it.get("name"), sid))
        if n:
            it["asks"] = n
    return items


def answer(q, part=1, option=None, text=None):
    """`aimost ask answer <q> --part N (--option n | --text t) --where panel --json` → ai-most's result object
    ({"result": accepted|already|refused, "where", "by", "answer", "why", "link"}). ValueError on a bad request —
    it never reaches aimost. Exit codes 0/1/2 all carry the result object; without one the result is `refused`."""
    if not Q_RE.match(str(q or "")):
        raise ValueError("нужен номер вопроса q")
    try:
        part = int(1 if part is None else part)
    except (TypeError, ValueError):
        raise ValueError("part: число")
    if not 1 <= part <= 50:
        raise ValueError("part: 1…50")
    if (option is None) == (text is None):
        raise ValueError("нужно одно из option или text")
    if option is not None:
        if isinstance(option, bool) or not isinstance(option, int) or not 1 <= option <= 99:
            raise ValueError("option: номер варианта")
        tail = ["--option", str(option)]
    else:
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
            raise ValueError("text: непустой, до %d знаков" % TEXT_MAX)
        tail = ["--text", text]
    rc, out, err = _run(["answer", str(q), "--part", str(part)] + tail + ["--where", "panel", "--json"])
    d = _obj(out)
    if d and d.get("result") in ("accepted", "already", "refused"):
        return d
    why = " ".join((err or out or "").split())[:200] or "aimost не ответил"
    return {"result": "refused", "why": why}


_state = {"val": None, "t": 0.0, "busy": False}
_lock = threading.Lock()
FRESH = 10                                             # seconds a read stays fresh; `ask ls` asks the chat server per card and can take ~15 s


def latest():
    """The last `data()` without waiting: a stale read is returned at once and refreshed in a thread (the tree and the
    Attention window must never block on a slow `ask ls`). Before the first read it is the empty "unavailable" answer."""
    with _lock:
        val, stale = _state["val"], time.time() - _state["t"] > FRESH
        start = stale and not _state["busy"]
        if start:
            _state["busy"] = True
    if start:
        def work():
            try:
                v = data()
            except Exception:
                v = dict(EMPTY, asks=[], by_role={})
            with _lock:
                _state.update(val=v, t=time.time(), busy=False)
        threading.Thread(target=work, daemon=True).start()
    return val or dict(EMPTY, asks=[], by_role={})


def invalidate():
    """Make the next `latest()` refresh (after an answer)."""
    with _lock:
        _state["t"] = 0.0
