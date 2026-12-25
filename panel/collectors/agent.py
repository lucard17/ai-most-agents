"""Карточка одного агента: сессия (pid, версия, когда запущена, статус), лента ящика (от кого, когда, непрочитанное).
Расход и пробуждения — не здесь: их даёт дашборд aia (server.py, /api/role)."""
from collectors import params, inbox_mode
import glob, json, os, sys, time

_SRC = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src")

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


def _claude_dirs():
    """Все каталоги Claude Code: главный `~/.claude` и свои каталоги провайдеров (список движка)."""
    try:
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from aia import claude
        return claude.config_dirs()
    except Exception:
        return [os.path.expanduser("~/.claude")]


def session_window(sid, pid, model="", tokens=None):
    """The context window of a session as {"tokens", "source"} — the core's `claude.session_window`, the one rule for the
    tree, the chart line and the card. `tokens` — the last answer's context (None: read from the transcript)."""
    try:
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from aia import claude, config
        if tokens is None:
            path = claude.transcript(sid) if sid else None
            tokens = (claude.last_usage(path).get("tokens") or 0) if path else 0
        n, src = claude.session_window(config.load(), sid or "", pid, tokens, model or "")
        return {"tokens": n, "source": src}
    except Exception:
        return {"tokens": 1_000_000, "source": "default"}


def session_json(name):
    files = []
    for d in _claude_dirs():
        files.extend(sorted(glob.glob(os.path.join(d, "sessions", "*.json"))))
    for f in files:
        try:
            j = json.load(open(f))
        except (OSError, ValueError):
            continue
        if j.get("name") == name and os.path.exists(f"/proc/{j.get('pid')}"):
            return j
    return None


def _params(name, item, sess, mcode, win):
    """`params` of the card; a failure here must not break the card."""
    try:
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from aia import recipe, procs
        argv = env = None
        if sess:
            argv = procs.cmdline(sess["pid"])
            env = dict(params.settings_env(argv), **procs.environ(sess["pid"]))
        rec = recipe.read(name)
        ex = params.extras_for(name, (sess or {}).get("sid") or (rec or {}).get("session_id"))
        if win and win.get("tokens"):
            ex["window"] = "%s (%s)" % (format(win["tokens"], ","), win.get("source"))
        from aia import config, providers
        cdir = providers.claude_dir_for(config.load(), (rec or {}).get("launcher") or "claude")
        files = params.read_settings_files(params.settings_paths(argv, (sess or {}).get("cwd") or (rec or {}).get("cwd"), cdir))
        return params.build(name, item, sess, argv, env, rec, files, ex, mcode)
    except Exception as e:
        return {"source": "none", "by_recipe": False, "groups": [], "error": type(e).__name__}


def _identity(name):
    """The name of the session's account wrapper (the recipe's `identity`), or None; a name only — never the wrapper's contents."""
    try:
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from aia import recipe
        v = (recipe.read(name) or {}).get("identity")
        return v[:60] if isinstance(v, str) and v else None
    except Exception:
        return None


def _focus(name, sid=None):
    """The home's `focus.md` (bounded): what the session is doing now and what is next; None when there is none."""
    try:
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from aia import config, home, recipe
        cfg = config.load()
        s = sid or ((recipe.read(name) or {}).get("session_id") or "")
        h = home.home_of(cfg, s) if s else None
        if not h:
            return None
        with open(home.focus_path(h), encoding="utf-8") as f:
            t = f.read(2000).strip()
        return t or None
    except Exception:
        return None


def card(name, item=None, mcode=None):
    """The agent card. `item` — the agent's tree item (model, tmux session), `mcode` — {"sid", "journal"} of a MiniMax Code window."""
    j = session_json(name)
    out = {"name": name, "live": bool(j), "inbox": inbox_events(name)}
    sess = None
    if j:
        now = time.time()
        out.update(pid=j.get("pid"), sid=j.get("sessionId"), cwd=j.get("cwd"), version=j.get("version"), status=j.get("status"),
                   started_ago=int(now - j["startedAt"] / 1000) if j.get("startedAt") else None,
                   status_ago=int(now - j["statusUpdatedAt"] / 1000) if j.get("statusUpdatedAt") else None,
                   window=session_window(j.get("sessionId"), j.get("pid"), (item or {}).get("model") or ""))
        sess = {k: out[k] for k in ("pid", "sid", "cwd", "version", "started_ago", "status_ago")}
    out["params"] = _params(name, item, sess, mcode, out.get("window"))
    out["identity"] = _identity(name)
    out["focus"] = _focus(name, out.get("sid"))
    out["inbox_mode"] = inbox_mode.state(name, background=bool(item and (item.get("mux") == "bg" or item.get("role_session"))))
    return out


def remote_card(it):
    """Card of an agent on another node (read-only): what the node's tree says, no usage, no inbox, no process data."""
    keys = ("name", "remote_name", "node", "status", "mark", "model", "ctx", "idle", "unread", "cwd", "launcher", "stale", "down")
    return dict({k: it.get(k) for k in keys}, remote=True, live=True)


def flat(tree):
    """Плоский список для API агентов: имя, группа, где живёт (mux), статус, ctx %, модель, непрочитанное, простой (с) — без путей и панелей."""
    keys = ("name", "status", "mux", "ctx", "model", "launcher", "unread", "idle", "node", "remote", "inbox_mode")
    return [dict({k: i.get(k) for k in keys}, group=g["name"]) for g in tree["groups"] for i in g["items"]]
