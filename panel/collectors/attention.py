"""Что просит внимания: сессии со статусом `waiting_you` («ждёт вас»), непрочитанное в ящиках, последние уведомления рабочего стола (notif-log)."""
import json, os

from . import status as sts

NOTIF = os.path.expanduser("~/.local/state/notif-log/log.jsonl")


def notifications(limit=15, path=None):
    """Последние уведомления GNOME без подряд идущих повторов (одно и то же сообщение — одна строка с числом)."""
    out = []
    try:
        with open(path or NOTIF, "rb") as fh:
            fh.seek(0, 2)
            start = max(0, fh.tell() - 60_000)
            fh.seek(start)
            lines = fh.read().decode("utf-8", "replace").splitlines()
            if start:                                  # чтение началось с середины файла — первая строка неполная
                lines = lines[1:]
    except OSError:
        return out
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        key = (d.get("app"), d.get("title"), d.get("body"))
        if out and out[-1]["key"] == key:
            out[-1]["count"] += 1
            out[-1]["t"] = d.get("t")
            continue
        out.append({"key": key, "t": d.get("t"), "app": d.get("app"), "title": d.get("title"), "body": (d.get("body") or "")[:200], "count": 1})
    for o in out:
        o.pop("key")
    return out[-limit:][::-1]


def readiness(path=None):
    """Роли, чей запуск сейчас не готов (launcher/провайдер/ключ/модель/окно): `{data}/readiness.json`, который пишет
    проход диспетчера `aia dispatch once` (шаг `ready`) или `aia agent check <role>`."""
    p = path or os.path.join(
        os.environ.get("AIA_DATA_DIR") or os.path.join(
            os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "ai-most-agents"),
        "readiness.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    roles = d.get("roles") if isinstance(d, dict) else None
    if not isinstance(roles, dict):
        return []
    return [{"name": n, "lines": [str(x) for x in (v if isinstance(v, list) else [])]}
            for n, v in sorted(roles.items())]


def build(tree, path=None, limits=None, alert_after=3, asks=None, problems=None):
    items = [dict(i, group=g["name"]) for g in tree["groups"] for i in g["items"]]
    wait = [i for i in items if i.get("status") == sts.WAITING_YOU]
    unread = sorted((i for i in items if i.get("unread")), key=lambda i: -i["unread"])
    lim = []
    try:
        after = max(1, int(alert_after or 1))
    except (TypeError, ValueError):
        after = 3
    for r in limits or []:
        if not isinstance(r, dict) or r.get("status") != "error":
            continue
        try:
            n = int(r.get("error_count") or 1)
        except (TypeError, ValueError):
            n = 1
        if n >= after:
            lim.append({"alias": r.get("alias") or "?", "family": r.get("family") or "", "error": r.get("error") or "?",
                        "error_count": n, "last_ok": r.get("last_ok"), "error_since": r.get("error_since")})
    a = asks or {}
    probs = readiness() if problems is None else problems
    return {"waiting": wait, "unread": unread, "notifications": notifications(path=path), "limits": lim, "total": len(items),
            "asks": a.get("asks") or [], "asks_available": bool(a.get("available")), "problems": probs}
