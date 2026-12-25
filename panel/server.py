#!/usr/bin/env python3
"""agents-web — страница «боты и сессии»: слева категории и боты со статусом, справа живой экран выбранных вкладок (MVP, только чтение).

Данные — из tmux (окна сессии agents) и ~/.claude/sessions. Слушает 127.0.0.1:8767 (за nginx — agents.localhost); принимает только Host agents.localhost / localhost / 127.0.0.1 (защита от DNS rebinding).
Чтение — GET; записи: раскладки, категории, действия. Состояние страницы — в URL (#open=имя,имя), перезагрузка его восстанавливает.
Run: python3 agents-web/server.py [порт]   (служба — systemd/agents-web.service)
"""
import glob, json, os, queue, re, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from collectors import agent as agent_card, attention, actions, groups, registry, deepseek as cdeepseek, mcode as cmcode, codex as ccodex, opencode as copencode, models as cmodels, nodes as cnodes, limits as climits, usage_providers as cusageprov, usage_roles as cusageroles, session_mode as csessionmode, inbox_mode as cinboxmode, events as cevents, doc as cdoc
import store
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8767
WEB = os.path.join(HERE, "web")
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
HOSTS = {"agents.localhost", "localhost", "127.0.0.1"}
SHELL_STALE = 600   # как в aia node: статус shell старше — не работа
MARKS = {"🔨": "работает", "✋": "ждёт вас", "💤": "простой", "⏳": "ждёт других"}
DB = None                                             # SQLite of the panel (opened in __main__)
POLL = None                                           # cnodes.Poller of the configured remote nodes (started in __main__); None — no nodes
EVENTS = cevents.Bus()                                # SSE: подписчики /api/events и события изменений
WATCH = None                                          # cevents.Watcher (сторож источников), поднят в __main__
_cache = {}
_lock = threading.Lock()


# Long actions (up, restart, close) run in a thread: a restart takes longer than a reverse proxy waits for an answer
# (nginx: 60 s), so the page gets a job id at once and asks for the result with GET /api/job.
_jobs = {}
LONG_ACTIONS = ("up", "restart", "close")


def start_job(fn):
    now = time.time()
    with _lock:
        for k in [k for k, v in _jobs.items() if v["done"] and now - v["ts"] > 600]:
            del _jobs[k]
        jid = os.urandom(8).hex()
        _jobs[jid] = job = {"done": False, "result": None, "ts": now}

    def work():
        try:
            res = fn()
        except subprocess.TimeoutExpired:
            res = {"rc": 124, "out": "команда не завершилась за 2 минуты"}
        except Exception as e:
            res = {"rc": 1, "out": f"ошибка: {type(e).__name__}"}
        with _lock:
            job["result"], job["done"], job["ts"] = res, True, time.time()
        if isinstance(res, dict) and not res.get("rc"):
            _cache.pop("tree", None)
            EVENTS.publish(["tree"])                 # долгое действие кончилось — страницы узнают сразу
    threading.Thread(target=work, daemon=True).start()
    return jid


def cached(key, ttl, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


def _claude_dirs():
    """All Claude Code config dirs (main `~/.claude` and each provider's own), via the engine's own list."""
    try:
        src = os.path.join(HERE, "..", "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        from aia import claude
        return claude.config_dirs()
    except Exception:
        return [os.path.expanduser("~/.claude")]


def _projects_dirs():
    try:
        src = os.path.join(HERE, "..", "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        from aia import claude
        return claude.projects_dirs()
    except Exception:
        return [os.path.expanduser("~/.claude/projects")]


def sess_index():
    """name -> {status, updated(ms), pid, sid} из `<config dir>/sessions/*.json` всех каталогов Claude Code (главного и
    провайдеров) — живые процессы.

    Sessions with a harness-derived name (`nameSource: derived`: one-shot `claude -p` helpers such as the ai-most wake
    courier, named after their cwd like `wake-3f`) are not agents: they live a moment and must not enter the tree or the
    registry."""
    out = {}
    files = []
    for d in _claude_dirs():
        files.extend(sorted(glob.glob(os.path.join(d, "sessions", "*.json"))))
    for f in files:
        try:
            j = json.load(open(f))
        except (OSError, ValueError):
            continue
        pid = j.get("pid")
        if j.get("name") and j.get("nameSource") != "derived" and pid and os.path.exists(f"/proc/{pid}"):
            out[j["name"]] = {"status": j.get("status"), "updated": j.get("statusUpdatedAt") or j.get("updatedAt"), "pid": pid, "sid": j.get("sessionId"),
                              "agent": bool(j.get("agent"))}
    return out


def proc_info(pid):
    """Модель и обёртка процесса: --model из командной строки, AIA_LAUNCHER из окружения (другие переменные не читаются в ответ)."""
    def f():
        model = launcher = ""
        try:
            argv = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
            if b"--model" in argv:
                model = argv[argv.index(b"--model") + 1].decode()
            for e in open(f"/proc/{pid}/environ", "rb").read().split(b"\0"):
                if e.startswith(b"AIA_LAUNCHER="):
                    launcher = e.split(b"=", 1)[1].decode()
        except (OSError, IndexError):
            pass
        return {"model": model, "launcher": launcher}
    return cached(("pi", pid), 60, f)


def ctx_pct(sid, window=1_000_000):
    """Доля занятого окна контекста: токены последнего ответа (input + cache) из хвоста журнала; окно — число или функция
    от токенов (окно движка `claude.session_window`)."""
    def f():
        paths = []
        for pd in _projects_dirs():
            paths.extend(glob.glob(os.path.join(pd, "*", f"{sid}.jsonl")))
        if not paths:
            return None
        try:
            path = max(paths, key=os.path.getmtime)
        except OSError:
            path = paths[0]
        try:
            with open(path, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 400_000))
                lines = fh.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return None
        for ln in reversed(lines):
            if '"usage"' not in ln:
                continue
            try:
                u = (json.loads(ln).get("message") or {}).get("usage") or {}
            except ValueError:
                continue
            t = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
            if t:
                return round(100 * t / (window(t) if callable(window) else window))
        return None
    return cached(("ctx", sid), 30, f)


def log_model(sid):
    """Модель последнего ответа из хвоста журнала сессии (обёртки-лаунчеры выбирают её сами — в командной строке --model нет)."""
    def f():
        paths = []
        for pd in _projects_dirs():
            paths.extend(glob.glob(os.path.join(pd, "*", f"{sid}.jsonl")))
        if not paths:
            return ""
        try:
            path = max(paths, key=os.path.getmtime)
        except OSError:
            path = paths[0]
        try:
            with open(path, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 400_000))
                lines = fh.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return ""
        for ln in reversed(lines):
            if '"model"' not in ln:
                continue
            try:
                m = (json.loads(ln).get("message") or {}).get("model") or ""
            except ValueError:
                continue
            if m and not m.startswith("<"):
                return short_model(m)
        return ""
    return cached(("lm", sid), 30, f)


def short_model(m):
    """claude-opus-4-7[1m] → opus; чужие модели (qwen, kimi…) — как есть, без даты и суффиксов."""
    for k in ("opus", "sonnet", "haiku", "fable"):
        if k in m.lower():
            return k
    return m.split("/")[-1][:24]


def unread(name):
    """Непрочитанные события ящика: строки журнала минус позиция курсора."""
    def f():
        base = os.path.expanduser(f"~/.local/state/aimost/inbox/{name}")
        try:
            n = sum(1 for _ in open(base + ".jsonl", "rb"))
            cur = int((open(base + ".cursor").read().strip() or 0))
            return max(0, n - cur)
        except (OSError, ValueError):
            return 0
    return cached(("un", name), 5, f)


def _enrich(it, si):
    if si:
        pi = proc_info(si["pid"])
        launcher = pi["launcher"]
        if not launcher and it.get("mux") == "bg":      # a background session's spare has the daemon's environment: no AIA_LAUNCHER
            launcher = actions.recipe_launcher(it["name"])
        it.update(model=pi["model"] or (log_model(si["sid"]) if si.get("sid") else ""), launcher=launcher, ctx=ctx_pct(si["sid"], lambda t, _m=pi["model"] or (log_model(si["sid"]) if si.get("sid") else ""): agent_card.session_window(si["sid"], si["pid"], _m, t)["tokens"]) if si.get("sid") else None,
                  idle=int(time.time() - si["updated"] / 1000) if si.get("updated") else None, unread=unread(it["name"]))
    return it


def _mark_of(si):
    """The mark of a live session from its session journal status."""
    st = si.get("status")                             # shell — идёт команда оболочки (работает), но не дольше SHELL_STALE: дальше это забытая фоновая оболочка
    if st == "shell" and si.get("updated") and time.time() - si["updated"] / 1000 > SHELL_STALE:
        st = "idle"
    return {"busy": "🔨", "shell": "🔨", "idle": "💤", "waiting": "✋"}.get(st, "")   # waiting — ждёт вас


def _mark_name(raw, idx):
    raw = raw.strip()
    mark = raw[:1] if raw[:1] in MARKS else ""
    name = raw[1:].strip() if mark else raw
    si = idx.get(name)
    if not mark and si:                               # метки нет (хук не отработал) — статус из журнала сессии
        mark = _mark_of(si)
    return name, mark, si


def tmux_items(idx):
    """Окна tmux = агенты. Сессии `view-*` — «виды» браузера (tmux-view); окна-оболочки bash/shell — не агенты."""
    try:
        out = subprocess.run(["tmux", "list-windows", "-a", "-F", "#{session_name}\t#{window_id}\t#{window_name}\t#{window_index}\t#{pane_current_command}"],
                             capture_output=True, text=True, timeout=4).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    items = []
    for line in out.splitlines():
        sname, wid, wname, widx, pcmd = (line.split("\t") + ["", "", "", "0", ""])[:5]
        if not sname or sname.startswith("view-"):
            continue
        name, mark, si = _mark_name(wname, idx)
        if not name or name in ("bash", "shell", "zsh") or "@" in name:      # «имя@узел» — имена удалённых агентов; локальное окно с «@» их не заслоняет
            continue
        it = _enrich({"name": name, "mark": mark, "status": MARKS.get(mark, "—"), "mux": "tmux", "kind": "tmux", "tsession": sname, "window": wid}, si)
        if pcmd == cmcode.COMMAND and not si:               # MiniMax Code window: facts from its pane and journal (read only)
            cmcode.apply(it, cmcode.cached_info(name, wid))
        if pcmd == ccodex.COMMAND and not si:               # Codex window: facts from its rollout (read only)
            ccodex.apply(it, ccodex.cached_info(name, wid))
        if pcmd in copencode.COMMANDS and not si:           # OpenCode V2 window: facts from its service (read only)
            copencode.apply(it, copencode.cached_info(name, wid))
        items.append(it)
    return items


def build_tree():
    """Все агенты одним списком (tmux) → группы по метке из groups.json, а не по сессии мультиплексора."""
    idx = sess_index()
    items = {}
    for it in tmux_items(idx):
        items[it["name"]] = it
    for nm, si in idx.items():                        # a live background session (claude --bg) has no tmux window
        if not nm or nm in items:
            continue
        it = {"name": nm, "mark": _mark_of(si), "status": MARKS.get(_mark_of(si), "—"), "mux": "bg", "kind": "bg"}
        items[nm] = _enrich(it, si)
    items = list(items.values())
    HARNESSES = ("mcode", "codex", "opencode")
    live = [i["name"] for i in items if i.get("launcher") not in HARNESSES and (i.get("ctx") is not None or i.get("model") is not None or i["name"] in idx)]   # настоящие агенты (есть процесс claude); mcode/codex/opencode — не агенты Claude, в реестр не попадают
    cmcode.forget_except({i.get("window") for i in items if i.get("launcher") == "mcode"})
    ccodex.forget_except({i.get("window") for i in items if i.get("launcher") == "codex"})
    copencode.forget_except({i.get("window") for i in items if i.get("launcher") == "opencode"})
    registry.touch(DB, live)
    known = registry.agents(DB)                           # вкладка/окно известного агента без живого процесса — это «не запущен», а не живой агент
    items = [i for i in items if i["name"] in idx or i.get("launcher") in HARNESSES or i["name"] not in known]   # a live harness window is shown even if a Claude role once had its name
    d = registry.get_groups(DB)
    if not registry.seeded(DB):                           # первый запуск: категории = где агенты стоят сейчас
        d = groups.seed(items)
        registry.set_groups(DB, d)
    present = {i["name"] for i in items}
    remote, node_state = cnodes.merge(POLL.snapshot() if POLL else [], present)   # remote nodes: last answers only, never a live call
    present |= {i["name"] for i in remote}                # a remote card is a live agent: no "not running" stand-in under its name
    mroles = actions.mcode_roles()                        # mcode-роли моста (wake.list): одна запись на имя, ниже
    croles = actions.codex_roles()                        # Codex-роли моста (wake.list)
    oroles = actions.opencode_roles()                     # OpenCode-роли моста (wake.list)
    eph = actions.ephemeral_names()                       # одноразовые (ephemeral в рецепте): не живёт — из реестра прочь, «не запущен» не висит
    for n in sorted(eph):
        if n not in present and n in known:
            registry.forget(DB, n)
            known.pop(n, None)
    for n, a in sorted(registry.agents(DB).items()):      # известные, но не запущены — с кнопкой ▶; mcode/codex/opencode-роль — следующей петлёй
        if n not in present and n not in mroles and n not in croles and n not in oroles:
            items.append({"name": n, "mark": "", "status": "не запущен", "mux": None, "live": False, "seen": a["seen"]})
    for n, r in sorted(mroles.items()):                   # mcode-роли моста: незапущенная — с ▶, как известный Claude-агент
        if n not in present and not any(x["name"] == n for x in remote):
            items.append({"name": n, "mark": "", "status": "не запущен", "mux": None, "live": False, "launcher": "mcode",
                          "model": r.get("model") or ""})
    for n, r in sorted(croles.items()):                   # Codex-роли моста: так же
        if n not in present and n not in mroles and not any(x["name"] == n for x in remote):
            items.append({"name": n, "mark": "", "status": "не запущен", "mux": None, "live": False, "launcher": "codex",
                          "model": r.get("model") or ""})
    for n, r in sorted(oroles.items()):                   # OpenCode-роли моста: так же
        if n not in present and not any(x["name"] == n for x in remote):
            items.append({"name": n, "mark": "", "status": "не запущен", "mux": None, "live": False, "launcher": "opencode",
                          "model": r.get("model") or ""})
    items += remote
    for it in items:                                      # режим ящика ai-most у каждой локальной роли (вкл. не запущенные)
        if not it.get("remote"):
            si = idx.get(it.get("name"))
            bg = it.get("mux") == "bg" or bool(si and si.get("agent"))
            if si and si.get("agent"):
                it["role_session"] = True                 # started with --agent: the bridge counts it as background
            cinboxmode.attach(it, background=bg)
    d = {"order": d["order"], "assign": d["assign"], "rank": d.get("rank", [])}
    return {"groups": groups.arrange(items, d), "nodes": node_state, "ts": time.time()}


NOTIF_LOG = os.path.expanduser("~/.local/state/notif-log/log.jsonl")
_LIMITS_PROBE = {"t": 0.0, "sig": None}
LIMITS_PROBE_EVERY = 5.0                              # лимиты меняются редко: их отпечаток — не чаще раза в 5 с


def _stat_sig(paths):
    """Отпечаток файлов [mtime_ns, size]; нет файла — null."""
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append([int(st.st_mtime_ns), st.st_size])
        except OSError:
            out.append(None)
    return json.dumps(out, separators=(",", ":"))


def _tree_sig(tree):
    """Отпечаток дерева для события: без тикающих во времени полей (ts, idle, age) — остальное видно глазом."""
    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if k not in ("ts", "idle", "age")}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return json.dumps(clean(tree), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _usage_sig():
    src = os.path.join(HERE, "..", "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from aia import limits, usage
    return _stat_sig([usage.db_path(), limits.history_path()])


def probe():
    """Отпечатки тем для SSE-сторожа (events.Watcher): свежий снимок источников; сбой одного — нет его темы."""
    out = {}
    try:
        out["tree"] = _tree_sig(cached("tree", 2, build_tree)) + "|" + _stat_sig([NOTIF_LOG])
    except Exception:
        pass
    now = time.time()
    if _LIMITS_PROBE["sig"] is None or now - _LIMITS_PROBE["t"] >= LIMITS_PROBE_EVERY:
        try:
            d = dict(climits.data())
            d.pop("at", None)                        # часы вызова, не данные
            _LIMITS_PROBE["sig"] = json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            _LIMITS_PROBE["t"] = now
        except Exception:
            pass
    if _LIMITS_PROBE["sig"] is not None:
        out["limits"] = _LIMITS_PROBE["sig"]
    try:
        root = os.environ.get("AIMOST_INBOX_DIR") or os.path.expanduser("~/.local/state/aimost/inbox")
        out["mode"] = _stat_sig([os.path.join(root, ".global-mode")])
    except Exception:
        pass
    try:
        out["usage"] = _usage_sig()
    except Exception:
        pass
    return out


def on_change(topics):
    """Событие сторожа: сбросить кэши затронутых тем, чтобы страница по событию получила свежий ответ."""
    with _lock:
        for k in list(_cache):
            name = k[0] if isinstance(k, tuple) else k
            if "tree" in topics and name in ("tree", "cfg"):
                _cache.pop(k, None)
            if "limits" in topics and name == "limits":
                _cache.pop(k, None)
            if ("usage" in topics or "limits" in topics) and name in ("ds", "role", "usage-providers", "usage-provider", "usage-roles", "models"):
                _cache.pop(k, None)
            if "mode" in topics and name == "session-mode":
                _cache.pop(k, None)


def remote_item(name):
    """The tree item of a remote agent by its (display) name, else None."""
    for g in cached("tree", 2, build_tree)["groups"]:
        for i in g["items"]:
            if i["name"] == name and i.get("remote"):
                return i
    return None


def read_layouts():
    return registry.get_layouts(DB)


def write_layouts(d):
    registry.set_layouts(DB, d)


DASH = "http://127.0.0.1:8765"


def role_data(name, days):
    """JSON страницы роли дашборда aia (`aia dashboard`, 127.0.0.1:8765, Host usage.localhost). Пусто/ошибка — {}."""
    req = urllib.request.Request(f"{DASH}/api/role?name={name}&days={days}", headers={"Host": "usage.localhost"})
    try:
        return urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
    except Exception:
        return "{}"


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def _events(self):
        """SSE-поток изменений: text/event-stream, события `change` {"topics": [...], "ts": ...}; комментарий-пинг
        раз в HEARTBEAT_S держит соединение живым через nginx (proxy_read_timeout 60 с); X-Accel-Buffering: no —
        прокси не копит поток. Соединение держится, пока клиент не отвалится (ошибка записи)."""
        q = EVENTS.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=cevents.HEARTBEAT_S)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(b"event: change\ndata: " + json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n\n")
                self.wfile.flush()
        except OSError:
            pass
        finally:
            EVENTS.unsubscribe(q)

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in HOSTS:
            return self._send(403, "host not allowed", "text/plain")
        path, _, qs = self.path.partition("?")
        q = dict(x.split("=", 1) for x in qs.split("&") if "=" in x)
        try:
            if path == "/api/events":
                return self._events()
            if not path.startswith("/api/"):                 # страница и её модули — каталог web/
                f = os.path.realpath(os.path.join(WEB, "index.html" if path == "/" else path.lstrip("/")))
                if f.startswith(WEB + os.sep) and os.path.isfile(f):
                    return self._send(200, open(f, "rb").read(), MIME.get(os.path.splitext(f)[1], "application/octet-stream"))
            if path == "/api/tree":
                return self._send(200, json.dumps(cached("tree", 2, build_tree), ensure_ascii=False))
            if path == "/api/role":                        # расход и пробуждения — из дашборда aia (его база, не своя)
                name = unquote(q.get("name", ""))
                if not re.match(r"^[A-Za-z0-9._-]{1,60}\Z", name):
                    return self._send(400, "bad name", "text/plain")
                try:
                    days = int(q.get("days", "3"))
                except ValueError:
                    days = 3
                days = days if 1 <= days <= 365 else (365 if days > 365 else 3)
                return self._send(200, cached(("role", name, days), 15, lambda: role_data(name, days)))
            if path == "/api/deepseek":                     # баланс DeepSeek и расход за 24 ч: по балансу и по нашему счёту; без ключа сеть не трогаем
                def ds():
                    cdeepseek.sample(DB)
                    return json.dumps(cdeepseek.data(DB))
                return self._send(200, cached("ds", 30, ds))
            if path == "/api/limits":                      # лимиты подписок: слой aia limits и его кэш (limits.max_age); ошибка слоя — поле error, не 500
                return self._send(200, cached("limits", 30, lambda: json.dumps(climits.data(), ensure_ascii=False)))
            if path == "/api/session-mode":                # глобальный режим ящика ai-most: `aimost inbox global-mode --json`, кэш 5 с
                return self._send(200, cached("session-mode", 5, lambda: json.dumps(csessionmode.state(), ensure_ascii=False)))
            if path == "/api/usage-providers":              # расход по провайдерам/семействам за период: база расхода aia, только чтение; кэш 60 с
                try:
                    days = min(max(int(q.get("days", "3")), 1), 30)
                except ValueError:
                    return self._send(400, "bad days", "text/plain")
                return self._send(200, cached(("usage-providers", days), 60, lambda: json.dumps(cusageprov.data(days))))
            if path == "/api/usage-provider":               # один провайдер: модели, дни, peak/off-peak — база расхода aia, только чтение
                alias = unquote(q.get("alias", ""))
                if not re.match(r"^[A-Za-z0-9._()-]{1,60}\Z", alias):
                    return self._send(400, "bad alias", "text/plain")
                try:
                    days = min(max(int(q.get("days", "3")), 1), 30)
                except ValueError:
                    return self._send(400, "bad days", "text/plain")
                return self._send(200, cached(("usage-provider", alias, days), 60,
                                              lambda: json.dumps(cusageprov.provider(alias, days))))
            if path == "/api/usage-roles":                  # расход ролей за период: $ и % от подписки — те же числа, что aia usage report
                try:
                    days = min(max(int(q.get("days", "3")), 1), 30)
                except ValueError:
                    return self._send(400, "bad days", "text/plain")
                return self._send(200, cached(("usage-roles", days), 60, lambda: json.dumps(cusageroles.data(days), ensure_ascii=False)))
            if path == "/api/models":                       # расход всех ролей по моделям: база расхода aia, только чтение; кэш 60 с
                try:
                    days = min(max(int(q.get("days", "3")), 1), 30)
                except ValueError:
                    return self._send(400, "bad days", "text/plain")
                return self._send(200, cached(("models", days), 60, lambda: json.dumps(cmodels.data(days))))
            if path == "/api/providers":                    # алиасы для кнопок «поднять / перезапустить на …»
                return self._send(200, json.dumps(actions.providers()))
            if path == "/api/provider-sessions":            # {алиас: [имена]} — живые сессии, стоящие на провайдере сейчас
                return self._send(200, json.dumps(actions.provider_sessions(cached("tree", 2, build_tree)), ensure_ascii=False))
            if path == "/api/identities":                   # имена учёток-обёрток для выпадающих списков
                return self._send(200, json.dumps(actions.identities()))
            if path == "/api/identity-check":               # контракт обёртки (AIA_INNER) по имени учётки: {ok, missing}
                try:
                    return self._send(200, json.dumps(actions.identity_check(q.get("name", "")), ensure_ascii=False))
                except ValueError as e:
                    return self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
            if path == "/api/provider-models":              # {алиас: [модель, …]} из профилей провайдеров
                return self._send(200, json.dumps(actions.provider_models()))
            if path == "/api/provider-defaults":            # {алиас: модель по умолчанию} — профиль / объект конфига / sonnet
                return self._send(200, json.dumps(actions.provider_defaults()))
            if path == "/api/roles":                        # roles for the «new agent» form: *.md of the aia tab.agent_dirs
                return self._send(200, json.dumps(actions.list_roles(), ensure_ascii=False))
            if path == "/api/doc":                          # документ вкладки: текст из домашнего каталога, без кэша
                return self._send(200, json.dumps(cdoc.read(unquote(q.get("path", ""))), ensure_ascii=False))
            if path == "/api/actions":                      # журнал действий панели
                return self._send(200, json.dumps({"actions": registry.recent(DB, 50)}, ensure_ascii=False))
            if path == "/api/agents":                       # для агентов: кто жив, где, в каком статусе (только чтение)
                return self._send(200, json.dumps({"agents": agent_card.flat(cached("tree", 2, build_tree))}, ensure_ascii=False))
            if path == "/api/groups":
                cached("tree", 2, build_tree)                 # первый запуск заводит файл групп
                return self._send(200, json.dumps(registry.get_groups(DB), ensure_ascii=False))
            if path == "/api/attention":
                lim = cached("limits", 30, climits.data)
                return self._send(200, json.dumps(attention.build(cached("tree", 2, build_tree),
                                                                  limits=lim.get("subscriptions") or [],
                                                                  alert_after=climits.alert_after()), ensure_ascii=False))
            if path == "/api/agent":
                name = unquote(q.get("name", ""))
                known = {i["name"] for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]}
                if name not in known:
                    return self._send(404, "no such agent", "text/plain")
                if remote_item(name):
                    return self._send(200, json.dumps(agent_card.remote_card(remote_item(name)), ensure_ascii=False))
                it = next((i for g in cached("tree", 2, build_tree)["groups"] for i in g["items"] if i["name"] == name), {})
                mc = None
                if it.get("launcher") == "mcode":
                    sid = cmcode.session_id(name)
                    mc = {"sid": sid, "journal": cmcode.find_journal_cached(it.get("window") or ("name:" + name), sid) if sid else None}
                return self._send(200, json.dumps(agent_card.card(name, it, mc), ensure_ascii=False))
            if path == "/api/job":                          # result of a long action started by POST /api/action ({"job": id})
                with _lock:
                    job = _jobs.get(q.get("id", ""))
                    out = None if job is None else ({"done": True, **job["result"]} if job["done"] else {"done": False})
                if out is None:
                    return self._send(404, json.dumps({"error": "такой задачи нет"}, ensure_ascii=False))
                return self._send(200, json.dumps(out, ensure_ascii=False))
            if path == "/api/session-config":               # the configuration form of one local session: `aia session show` in process, cached 3 s
                name = unquote(q.get("name", ""))
                if not actions.NAME.match(name):
                    return self._send(400, json.dumps({"error": "неверное имя"}, ensure_ascii=False))
                items = [i for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]]
                it = next((i for i in items if i["name"] == name), None)
                if it is None:
                    return self._send(404, json.dumps({"error": "такого агента нет"}, ensure_ascii=False))
                if it.get("remote"):
                    return self._send(400, json.dumps({"error": "удалённый агент: настройки его сессии здесь не меняются"}, ensure_ascii=False))
                if it.get("launcher") in ("mcode", "codex", "opencode"):
                    return self._send(400, json.dumps({"error": "%s не сессия Claude: настроек сессии у неё нет" % it.get("launcher")}, ensure_ascii=False))
                try:
                    return self._send(200, json.dumps(cached(("cfg", name), 3, lambda: actions.session_show(name)), ensure_ascii=False))
                except LookupError:
                    return self._send(404, json.dumps({"error": "у сессии ещё нет рецепта — он появляется при первом запуске"}, ensure_ascii=False))
            if path == "/api/layouts":
                return self._send(200, json.dumps(read_layouts(), ensure_ascii=False))
        except Exception as e:                           # сервер не падает от одного запроса
            return self._send(500, f"error: {type(e).__name__}", "text/plain")
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin") or ""
        if host not in HOSTS or (origin and re.sub(r"^https?://", "", origin).split(":")[0] not in HOSTS):
            return self._send(403, "not allowed", "text/plain")
        if self.path == "/api/session-mode":           # глобальный режим ящика: `aimost inbox global-mode <value>`
            try:
                b = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4000)) or b"{}")
                value = str(b.get("value") or "")
                if value not in csessionmode.VALUES:
                    return self._send(400, json.dumps({"error": "режим: off, cli, auto или chat"}, ensure_ascii=False))
                r = csessionmode.set_value(value)
                _cache.pop("session-mode", None)
                _cache.pop("tree", None)
                EVENTS.publish(["mode", "tree"])
                return self._send(200, json.dumps(r, ensure_ascii=False))
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
            except Exception as e:
                return self._send(500, f"error: {type(e).__name__}", "text/plain")
        if self.path == "/api/groups":
            try:
                registry.set_groups(DB, json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100_000)) or b"{}"),
                                    {i["name"] for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]})
                _cache.pop("tree", None)
                EVENTS.publish(["tree"])
                return self._send(200, "{}")
            except ValueError as e:
                return self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
            except Exception as e:
                return self._send(500, f"error: {type(e).__name__}", "text/plain")
        if self.path == "/api/agent/new":
            try:
                b = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4000)) or b"{}")
                idx = sess_index()
                taken = {i["name"] for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]} | set(idx) | {i["name"] for i in tmux_items(idx)}
                try:
                    r = actions.run_new(str(b.get("kind")), str(b.get("name") or ""), str(b.get("role") or ""), str(b.get("dir") or ""), str(b.get("provider") or ""),
                                        b.get("dry") is not False, taken, DB, model=str(b.get("model") or ""), identity=str(b.get("identity") or ""))
                    _cache.pop("tree", None)
                    if b.get("dry") is False:
                        EVENTS.publish(["tree"])
                except ValueError as e:
                    return self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
                return self._send(200, json.dumps(r, ensure_ascii=False))
            except subprocess.TimeoutExpired:
                return self._send(504, json.dumps({"error": "команда не завершилась за 2 минуты"}, ensure_ascii=False))
            except Exception as e:
                return self._send(500, f"error: {type(e).__name__}", "text/plain")
        if self.path == "/api/action":
            try:
                b = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 12000)) or b"{}")
                try:
                    model = str(b.get("model") or "")
                    changes = b.get("changes")                       # {key: value} of the session configuration form (action `config`)
                    force = b.get("force", False)
                    if not isinstance(force, bool):
                        raise ValueError("force: true или false")
                    it = remote_item(str(b.get("name")))
                    if it:                                           # remote agent: only the operator's configured `actions`, else read-only
                        r = actions.run_remote(str(b.get("action")), it, (POLL.nodes if POLL else {}).get(it["node"]), str(b.get("provider") or ""), b.get("dry") is not False, DB, model=model, changes=changes, force=force)
                        _cache.pop("tree", None)
                        if b.get("dry") is False:
                            EVENTS.publish(["tree"])
                        return self._send(200, json.dumps(r, ensure_ascii=False))
                    items = [i for g in cached("tree", 2, build_tree)["groups"] for i in g["items"]]
                    names = {i["name"] for i in items}
                    to = str(b.get("to") or "")
                    mcode_item = next((i for i in items if i["name"] == b.get("name") and i.get("launcher") == "mcode"), None)
                    if mcode_item:                               # mcode-роль: поднять, перезапустить, закрыть; без настроек/копии/модели/провайдера
                        act = str(b.get("action"))
                        if act not in ("up", "restart", "close"):
                            raise ValueError("mcode: доступны только поднять, перезапустить и закрыть")
                        if b.get("provider") or model or changes is not None:
                            raise ValueError("mcode не сессия Claude: провайдер, модель и настройки для неё не применяются")
                        if force and act not in ("restart", "close"):
                            raise ValueError("mcode: force — только для «перезапустить» и «закрыть»")
                    codex_item = next((i for i in items if i["name"] == b.get("name") and i.get("launcher") == "codex"), None)
                    if codex_item:                               # Codex-роль: те же три действия и те же запреты
                        act = str(b.get("action"))
                        if act not in ("up", "restart", "close"):
                            raise ValueError("codex: доступны только поднять, перезапустить и закрыть")
                        if b.get("provider") or model or changes is not None:
                            raise ValueError("codex не сессия Claude: провайдер, модель и настройки для неё не применяются")
                        if force and act not in ("restart", "close"):
                            raise ValueError("codex: force — только для «перезапустить» и «закрыть»")
                    opencode_item = next((i for i in items if i["name"] == b.get("name") and i.get("launcher") == "opencode"), None)
                    if opencode_item:                             # OpenCode-роль: те же три действия и те же запреты
                        act = str(b.get("action"))
                        if act not in ("up", "restart", "close"):
                            raise ValueError("opencode: доступны только поднять, перезапустить и закрыть")
                        if b.get("provider") or model or changes is not None:
                            raise ValueError("opencode не сессия Claude: провайдер, модель и настройки для неё не применяются")
                        if force and act not in ("restart", "close"):
                            raise ValueError("opencode: force — только для «перезапустить» и «закрыть»")
                    live_names = set(sess_index()) | {i["name"] for i in items if i.get("launcher") in ("mcode", "codex", "opencode") and i.get("live") is not False}
                    args = (str(b.get("action")), str(b.get("name")), str(b.get("provider") or ""), b.get("dry") is not False, names, DB, live_names)
                    if not args[3] and args[0] in LONG_ACTIONS:
                        actions.build(args[0], args[1], args[2], False, args[4], model, changes, force, to)      # a bad request is a 400 now, not a failed job
                        try:
                            actions.claim(args[1], args[0])                  # a double click: the second identical request is a 409
                        except actions.AlreadyRunning as e:
                            return self._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))

                        def job_run():
                            try:
                                return actions.run(*args, model=model, changes=changes, force=force, to=to)
                            finally:
                                actions.release(args[1], args[0])
                        try:
                            jid = start_job(job_run)
                        except BaseException:
                            actions.release(args[1], args[0])
                            raise
                        _cache.pop("tree", None)
                        return self._send(200, json.dumps({"job": jid}, ensure_ascii=False))
                    if not args[3]:
                        try:
                            actions.claim(args[1], args[0])
                        except actions.AlreadyRunning as e:
                            return self._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))
                    try:
                        r = actions.run(*args, model=model, changes=changes, force=force, to=to)
                    finally:
                        if not args[3]:
                            actions.release(args[1], args[0])
                    _cache.pop("tree", None)
                    _cache.pop(("cfg", str(b.get("name"))), None)
                    if b.get("dry") is False:
                        EVENTS.publish(["tree"])
                except ValueError as e:
                    return self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False))
                return self._send(200, json.dumps(r, ensure_ascii=False))
            except subprocess.TimeoutExpired:
                return self._send(504, json.dumps({"error": "команда не завершилась за 2 минуты"}, ensure_ascii=False))
            except Exception as e:
                return self._send(500, f"error: {type(e).__name__}", "text/plain")
        if self.path != "/api/layouts":
            return self._send(404, "not found", "text/plain")
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100_000)) or b"{}")
            def valid(v):
                if isinstance(v, list):
                    return len(v) <= 12 and all(isinstance(x, str) for x in v)
                return isinstance(v, dict) and isinstance(v.get("scheme"), str) and valid(v.get("slots"))
            ok = isinstance(body, dict) and len(body) <= 50 and all(isinstance(k, str) and valid(v) for k, v in body.items())
            if not ok:
                return self._send(400, "bad layouts", "text/plain")
            write_layouts(body)
            EVENTS.publish(["layouts"])
            return self._send(200, "{}")
        except Exception as e:
            return self._send(500, f"error: {type(e).__name__}", "text/plain")

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    DB = store.connect()
    registry.init(DB)
    POLL = cnodes.Poller(cnodes.load_config())
    POLL.start()
    cdeepseek.init(DB)
    WATCH = cevents.Watcher(probe, EVENTS, on_change=on_change)
    WATCH.start()

    def _ds_loop():                                        # замер баланса раз в 10 минут, пока панель жива (без ключа — ничего)
        while True:
            try:
                cdeepseek.sample(DB)
            except Exception:
                pass
            time.sleep(cdeepseek.EVERY)
    threading.Thread(target=_ds_loop, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
