"""Карточка одного агента: сессия (pid, версия, когда запущена, статус), лента ящика (от кого, когда, непрочитанное).
Расход и пробуждения — не здесь: их даёт дашборд aia (server.py, /api/role)."""
from collectors import window
import glob, json, os, time

INBOX = os.path.expanduser("~/.local/state/aimost/inbox")


def inbox_events(name, limit=40):
    """Последние события ящика + сколько из них не прочитано (по курсору: строк − курсор)."""
    base = os.path.join(INBOX, name)
    evs = []
    try:
        lines = open(base + ".jsonl", "rb").read().decode("utf-8", "replace").splitlines()
    except OSError:
        return {"events": [], "total": 0, "unread": 0}
    try:
        cur = int((open(base + ".cursor").read().strip() or 0))
    except (OSError, ValueError):
        cur = 0
    total = len([ln for ln in lines if ln.strip()])
    for n, ln in enumerate(lines[-limit:], start=len(lines) - min(limit, len(lines))):
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        evs.append({"at": d.get("at"), "from": d.get("from"), "kind": d.get("kind"), "text": (d.get("text") or "")[:300],
                    "read": n < cur})
    return {"events": evs[::-1], "total": total, "unread": max(0, len(lines) - cur)}


def session_json(name):
    for f in glob.glob(os.path.expanduser("~/.claude/sessions/*.json")):
        try:
            j = json.load(open(f))
        except (OSError, ValueError):
            continue
        if j.get("name") == name and os.path.exists(f"/proc/{j.get('pid')}"):
            return j
    return None


def card(name):
    j = session_json(name)
    out = {"name": name, "live": bool(j), "inbox": inbox_events(name)}
    if j:
        now = time.time()
        out.update(pid=j.get("pid"), sid=j.get("sessionId"), cwd=j.get("cwd"), version=j.get("version"), status=j.get("status"),
                   started_ago=int(now - j["startedAt"] / 1000) if j.get("startedAt") else None,
                   status_ago=int(now - j["statusUpdatedAt"] / 1000) if j.get("statusUpdatedAt") else None,
                   window=window.context_window(j.get("pid")))
    return out


def remote_card(it):
    """Card of an agent on another node (read-only): what the node's tree says, no usage, no inbox, no process data."""
    keys = ("name", "remote_name", "node", "status", "mark", "model", "ctx", "idle", "unread", "cwd", "launcher", "stale", "down")
    return dict({k: it.get(k) for k in keys}, remote=True, live=True)


def flat(tree):
    """Плоский список для API агентов: имя, группа, где живёт (mux), статус, ctx %, модель, непрочитанное, простой (с) — без путей и панелей."""
    keys = ("name", "status", "mux", "ctx", "model", "launcher", "unread", "idle", "node", "remote")
    return [dict({k: i.get(k) for k in keys}, group=g["name"]) for g in tree["groups"] for i in g["items"]]
