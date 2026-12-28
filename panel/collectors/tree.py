"""The agent tree of the panel: live Claude sessions (`sessions/*.json`), tmux windows, transcripts' tails (model, context
share), the registry and remote nodes merged into the categories shown by `/api/tree`. Read-only; the panel database and
the node poller are passed in by `server`."""
import glob, json, os, subprocess, time

from . import _engine  # noqa: F401
from . import actions, adapters, groups, registry, nodes as cnodes, inbox_mode as cinboxmode, status as sts
from . import agent as agent_card
from .cache import cached

SHELL_STALE = 600   # как в aia node: статус shell старше — не работа
MARKS = sts.OF_MARK                                   # window-name mark -> status code (Russian text only in the view, `status.TEXT`)


def _claude_dirs():
    """All Claude Code config dirs (main `~/.claude` and each provider's own), via the engine's own list."""
    try:
        from aia import claude
        return claude.config_dirs()
    except Exception:
        return [os.path.expanduser("~/.claude")]


def _projects_dirs():
    try:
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
                              "agent": bool(j.get("agent")), "cwd": j.get("cwd")}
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
    """Непрочитанные события ящика: строки журнала минус позиция курсора (каталог — как у моста, `inbox_mode`)."""
    return cached(("un", name), 5, lambda: cinboxmode.unread_count(name))


def _enrich(it, si):
    if si:
        pi = proc_info(si["pid"])
        launcher = pi["launcher"]
        if not launcher and it.get("mux") == "bg":      # a background session's spare has the daemon's environment: no AIA_LAUNCHER
            launcher = actions.recipe_launcher(it["name"])
        # what the session last answered with beats the launcher flag: a provider wrapper maps a --model alias (opus on go-c)
        # to its own model, and the flag would name the alias, not the model that really answered
        model = (log_model(si["sid"]) if si.get("sid") else "") or pi["model"]
        it.update(model=model, launcher=launcher, ctx=ctx_pct(si["sid"], lambda t, _m=model: agent_card.session_window(si["sid"], si["pid"], _m, t)["tokens"]) if si.get("sid") else None,
                  idle=int(time.time() - si["updated"] / 1000) if si.get("updated") else None, unread=unread(it["name"]), cwd=si.get("cwd") or "")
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
        it = _enrich({"name": name, "mark": mark, "status": sts.of_mark(mark), "mux": "tmux", "kind": "tmux", "tsession": sname, "window": wid}, si)
        if not si:                                          # a window of mcode / codex / opencode: facts from its pane, rollout or service (read only)
            adapters.apply_window(it, pcmd, name, wid)
        items.append(it)
    return items


def build_tree(DB, POLL, sess_index, tmux_items):
    """Все агенты одним списком (tmux) → группы по метке из groups.json, а не по сессии мультиплексора.
    `DB`/`POLL` — база и опрос узлов панели; `sess_index`/`tmux_items` — читатели (`sess_index`, `tmux_items` этого модуля или подмена сервера)."""
    idx = sess_index()
    items = {}
    for it in tmux_items(idx):
        items[it["name"]] = it
    for nm, si in idx.items():                        # a live background session (claude --bg) has no tmux window
        if not nm or nm in items:
            continue
        it = {"name": nm, "mark": _mark_of(si), "status": sts.of_mark(_mark_of(si)), "mux": "bg", "kind": "bg"}
        items[nm] = _enrich(it, si)
    items = list(items.values())
    HARNESSES = adapters.NAMES
    live = [i["name"] for i in items if i.get("launcher") not in HARNESSES and (i.get("ctx") is not None or i.get("model") is not None or i["name"] in idx)]   # настоящие агенты (есть процесс claude); mcode/codex/opencode — не агенты Claude, в реестр не попадают
    adapters.forget_except(items)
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
    aroles = adapters.roles()                             # roles of mcode / codex / opencode from the bridge's wake lists: one entry per name (the core's order wins ties)
    eph = actions.ephemeral_names()                       # одноразовые (ephemeral в рецепте): не живёт — из реестра прочь, «не запущен» не висит
    for n in sorted(eph):
        if n not in present and n in known:
            registry.forget(DB, n)
            known.pop(n, None)
    for n, a in sorted(registry.agents(DB).items()):      # известные, но не запущены — с кнопкой ▶; роль mcode/codex/opencode — следующей петлёй
        if n not in present and n not in aroles:
            items.append({"name": n, "mark": "", "status": sts.STOPPED, "mux": None, "live": False, "seen": a["seen"]})
    for n, (h, r) in sorted(aroles.items()):              # роли других харнессов: незапущенная — с ▶, как известный Claude-агент
        if n not in present:
            items.append(adapters.stopped_item(n, h, r))
    items += remote
    for it in items:                                      # режим ящика ai-most у каждой локальной роли (вкл. не запущенные)
        if not it.get("remote"):
            si = idx.get(it.get("name"))
            bg = it.get("mux") == "bg" or bool(si and si.get("agent"))
            if si and si.get("agent"):
                it["role_session"] = True                 # started with --agent: the bridge counts it as background
            cinboxmode.attach(it, background=bg)
    d = {"order": d["order"], "assign": d["assign"], "rank": d.get("rank", [])}
    for it in items:
        sts.decorate(it)                                  # `status` is a code, `status_text` its Russian label (one release of both)
    return {"groups": groups.arrange(items, d), "nodes": node_state, "ts": time.time()}
