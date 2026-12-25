"""Session parameters for the agent card: what the session RUNS with, read only.

Everything here is a pure function over what the caller has read (argv list, environment dict, recipe dict, settings dicts),
except `read_settings_files` (a few small JSON files, cached ~5 s) and `extras_for` (home pin, tiers, reminders).
Secrets never leave: env names go through an allowlist AND a deny rule (KEY, TOKEN, SECRET, PASSWORD, AUTH, COOKIE …
as a name segment), values are cut to 80 characters, inline JSON becomes «inline JSON», token-like strings become «скрыто»,
ANTHROPIC_BASE_URL is reduced to its host, settings files are named, never shown.

The result is data-driven: `{"source": live|recipe|mcode|none, "by_recipe": bool, "groups": [{"title", "rows": [{"label", "value"}]}]}`
where value is a string, a list of strings or None («не задано»). A new parameter is one more row in `build`."""
import json, os, re, shlex, sys, time
from urllib.parse import urlparse

LIMIT = 80
TTL = 5.0
UNSET = None

ENV_MAIN = ("CLAUDE_CODE_MAX_CONTEXT_TOKENS", "AIA_CONTEXT_TIERS", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", "AIA_LAUNCHER", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL")
# explicit names only: an unknown variable is never shown, whatever its prefix
ENV_ALLOW = frozenset(ENV_MAIN) | {"AIA_CONTEXT_WINDOW", "ANTHROPIC_SMALL_FAST_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                                   "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL", "DEEPSEEK_MODEL", "DEEPSEEK_SUBAGENT_MODEL", "MP_DIR",
                                   "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_AUTOUPDATER"}
# second layer, wins over the allowlist: whole name segments, and substrings anywhere in the name
DENY_SEGMENTS = {"TOKEN", "AUTH", "COOKIE", "COOKIES", "PW", "JWT", "DSN", "WEBHOOK", "HEADERS", "BEARER"}
DENY_SUBSTR = ("KEY", "PASS", "PRIV", "CRED", "SECRET", "OAUTH")
PROMPT_FLAGS = ("-p", "--print", "--system-prompt", "--append-system-prompt")

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SECRETLIKE = re.compile(r"(sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_\-]{12,}|xox[abp]-[A-Za-z0-9\-]{10,}|Bearer\s+\S{8,}|eyJ[A-Za-z0-9_\-]{10,}\.)")
_TOKENISH = re.compile(r"[A-Za-z0-9_\-]{32,}$")

# flag -> key; "one": takes one value (repeatable), "many": takes values until the next flag
VALUE_FLAGS = {"--model": ("model", "one"), "--effort": ("effort", "one"), "--agent": ("agent", "one"), "-n": ("name", "one"), "--name": ("name", "one"),
               "--resume": ("resume", "one"), "-r": ("resume", "one"), "--permission-mode": ("permission_mode", "one"),
               "--allowedTools": ("allowed_tools", "many"), "--allowed-tools": ("allowed_tools", "many"),
               "--disallowedTools": ("disallowed_tools", "many"), "--disallowed-tools": ("disallowed_tools", "many"),
               "--add-dir": ("add_dir", "many"), "--plugin-dir": ("plugin_dir", "one"), "--settings": ("settings", "one"),
               "--mcp-config": ("mcp_config", "many")}


# ---------- values ----------

def clean(v, limit=LIMIT):
    """A value fit to show: inline JSON → «inline JSON», token-like → «скрыто», else cut to `limit` characters."""
    s = str(v)
    t = s.strip()
    if t[:1] in "{[" and len(t) > 1:
        return "inline JSON"
    if "://" in s:
        return host_of(s)
    if _SECRETLIKE.search(s):
        return "скрыто"
    if _TOKENISH.match(s) and re.search(r"\d", s) and re.search(r"[A-Za-z]", s) and not _UUID.match(s):
        return "скрыто"
    return s if len(s) <= limit else s[:limit - 1] + "…"


def trunc(v, limit=LIMIT):
    """An identifier (session id, directory name): only cut, never masked."""
    s = str(v)
    return s if len(s) <= limit else s[:limit - 1] + "…"


def _fname(v):
    """A settings/mcp value: inline JSON or the file's base name (never contents, never the directory)."""
    return "inline JSON" if str(v).strip()[:1] in "{[" else clean(os.path.basename(str(v).rstrip("/")) or str(v))


def host_of(v):
    """Host only of a URL (no scheme, port, user, path, query); «скрыто» when it does not look like a host."""
    s = str(v).strip()
    try:
        h = urlparse(s if "//" in s else "//" + s).hostname
    except ValueError:
        h = None
    if h and ("." in h or h == "localhost" or ":" in h):
        return h
    return "скрыто"


def ago(s):
    if s is None:
        return None
    s = max(0, int(s))
    return (f"{s} с" if s < 90 else f"{round(s / 60)} мин" if s < 5400 else f"{s / 3600:.1f} ч") + " назад"


# ---------- argv ----------

def _flag_denied(flag):
    return _denied(flag.lstrip("-").replace("-", "_"))


def flag_value(flag, value):
    """What to show of `value` of `flag`: «скрыто» for a secret-named flag, only the length for prompts, else the cleaned value."""
    if _flag_denied(flag):
        return "скрыто"
    if flag in PROMPT_FLAGS:
        return "<%d знаков>" % len(value)
    return clean(value)


def _looks_like(key, v):
    """A value that may belong to a variadic flag (not a positional prompt that follows it)."""
    pathy = v[:1] in "/~." or ("/" in v and " " not in v)
    if key == "add_dir":
        return pathy
    if key == "mcp_config":
        return pathy or v.strip()[:1] in "{[" or v.endswith(".json")
    return True

def parse_argv(argv):
    """argv of a claude process → known fields (secrets-free) and `other` (the rest as raw `--flag value` strings)."""
    argv = list(argv or [])
    out = {"program": os.path.basename(argv[0]) if argv else None, "permission_mode": None, "model": None, "effort": None, "agent": None,
           "name": None, "resume": None, "allowed_tools": [], "disallowed_tools": [], "add_dir": [], "plugin_dir": [], "settings": [],
           "mcp_config": [], "other": []}
    i, rest = 1, argv
    while i < len(rest):
        a = rest[i]
        flag, eq = (a.split("=", 1) + [None])[:2] if a.startswith("--") else (a, None)
        if a == "--dangerously-skip-permissions":
            out["permission_mode"] = "bypass"
        elif flag in VALUE_FLAGS:
            key, kind = VALUE_FLAGS[flag]
            vals = []
            if eq is not None:
                vals = [eq]
            elif kind == "many":
                while i + 1 < len(rest) and not rest[i + 1].startswith("-") and _looks_like(key, rest[i + 1]):
                    i += 1
                    vals.append(rest[i])
            elif i + 1 < len(rest) and not (rest[i + 1].startswith("-") and flag not in ("-n", "--name")):
                i += 1
                vals = [rest[i]]
            for v in vals:
                if key in ("settings", "mcp_config"):
                    out[key].append(_fname(v))
                elif key == "plugin_dir":
                    out[key].append(clean(v))
                elif isinstance(out[key], list):
                    out[key].append(clean(v))
                else:
                    out[key] = clean(v)
        elif a.startswith("-"):
            if eq is not None:
                out["other"].append(clean(flag + "=" + flag_value(flag, eq), 100))
            elif i + 1 < len(rest) and not rest[i + 1].startswith("-"):
                i += 1
                out["other"].append(clean(a + " " + flag_value(a, rest[i]), 100))
            else:
                out["other"].append(clean(a, 100))
        else:
            out["other"].append("<%d знаков>" % len(a))
        i += 1
    return out


def settings_env(argv):
    """The `env` of every `--settings` (inline JSON or a file) of the command line — that is how tiers reach a session; raw, for `env_view`."""
    env = {}
    argv = list(argv or [])
    for i, a in enumerate(argv):
        v = argv[i + 1] if a == "--settings" and i + 1 < len(argv) else a[11:] if a.startswith("--settings=") else None
        if not v:
            continue
        if v.strip()[:1] == "{":
            try:
                d = json.loads(v)
            except ValueError:
                continue
        else:
            fs = read_settings_files([os.path.expanduser(v)])
            d = fs[0] if fs else {}
        e = d.get("env") if isinstance(d, dict) else None
        if isinstance(e, dict):
            env.update({str(k): str(x) for k, x in e.items()})
    return env


# ---------- environment ----------

def _denied(name):
    u = name.upper()
    return any(seg in DENY_SEGMENTS for seg in u.split("_")) or any(s in u for s in DENY_SUBSTR)


def env_view(env):
    """Allowlisted, non-secret variables of `env`; everything else is dropped. ANTHROPIC_BASE_URL → host only."""
    out = {}
    for k in sorted(env or {}):
        if k not in ENV_ALLOW or _denied(k):
            continue
        v = env[k]
        out[k] = host_of(v) if k == "ANTHROPIC_BASE_URL" else clean(v)
    return out


def provider(env, program, recipe):
    """Which provider the process environment implies: the wrapper program (AIA_LAUNCHER / recipe) and the API host; plain Anthropic otherwise."""
    env = env or {}
    launcher = env.get("AIA_LAUNCHER") or (recipe or {}).get("launcher") or program or "claude"
    parts = []
    if launcher != "claude":
        parts.append(clean(launcher))
    if env.get("ANTHROPIC_BASE_URL"):
        parts.append(host_of(env["ANTHROPIC_BASE_URL"]))
    return " · ".join(parts) or "Anthropic"


# ---------- settings ----------

_file_cache = {}


def read_settings_files(paths):
    """Parsed JSON dicts of the existing files among `paths` (in order); each file read at most once per TTL."""
    out = []
    now = time.time()
    for p in paths:
        hit = _file_cache.get(p)
        if hit and now - hit[0] < TTL:
            d = hit[1]
        else:
            try:
                with open(p, encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                d = None
            _file_cache[p] = (now, d)
        if isinstance(d, dict):
            out.append(d)
    return out


def settings_paths(argv, cwd, claude_dir=None):
    """Settings files in the order Claude Code reads them; `claude_dir` — the session's own CLAUDE_CONFIG_DIR (a provider's
    `claude/` folder), else the main `~/.claude`."""
    ps = [os.path.join(os.path.expanduser(claude_dir or "~/.claude"), "settings.json")]
    if cwd:
        ps += [os.path.join(cwd, ".claude", "settings.json"), os.path.join(cwd, ".claude", "settings.local.json")]
    argv = list(argv or [])
    for i, a in enumerate(argv):
        v = argv[i + 1] if a == "--settings" and i + 1 < len(argv) else a[11:] if a.startswith("--settings=") else None
        if v and v.strip()[:1] != "{":
            ps.append(os.path.expanduser(v))
    ps.append("/etc/claude-code/managed-settings.json")
    return ps


def settings_view(dicts):
    """Effective values over settings dicts (later wins): default permission mode, status line command NAME, hooks count, enabled plugins (names)."""
    mode = status = None
    hooks, plugins = 0, set()
    for d in dicts or []:
        if not isinstance(d, dict):
            continue
        p = d.get("permissions")
        if isinstance(p, dict) and isinstance(p.get("defaultMode"), str):
            mode = clean(p["defaultMode"])
        sl = d.get("statusLine")
        if isinstance(sl, dict) and isinstance(sl.get("command"), str):
            try:
                toks = shlex.split(sl["command"])
            except ValueError:
                toks = sl["command"].split()
            prog = [t for t in toks if not t.startswith("-")]
            names = [os.path.basename(t) for t in prog if "/" in t or "." in t] or prog[:1]
            status = clean(names[0]) if names else None
        h = d.get("hooks")
        if isinstance(h, dict):
            hooks += sum(len(v) for v in h.values() if isinstance(v, list))
        ep = d.get("enabledPlugins")
        if isinstance(ep, dict):
            plugins |= {clean(k) for k, v in ep.items() if v}
    return {"default_mode": mode, "status_line": status, "hooks": hooks, "plugins": sorted(plugins)}


# ---------- recipe ----------

def safe_command(cmd):
    """The recorded command line with every token passed through `clean` (inline settings JSON, secrets); unchanged when nothing needed it."""
    if not cmd:
        return None
    try:
        toks = shlex.split(cmd)
    except ValueError:
        return clean(cmd, 300)
    out, prev = [], None
    for t in toks:
        if prev is not None:
            v = flag_value(prev, t)
            prev = None
        elif t.startswith("-") and "=" in t:
            f, _, val = t.partition("=")
            v = f + "=" + flag_value(f, val)
        elif t.startswith("-") and (_flag_denied(t) or t in PROMPT_FLAGS):
            prev, v = t, t
        else:
            v = t if t in ("&&", "||", ";") else clean(t)
        out.append(v)
    if out == toks:
        return cmd
    return " ".join(t if t in ("&&", "||", ";") else shlex.quote(t) for t in out)


def recipe_argv(rec):
    argv = [rec.get("launcher") or "claude"] + [str(a) for a in rec.get("args") or []]
    if rec.get("agent"):
        argv += ["--agent", rec["agent"]]
    if rec.get("name"):
        argv += ["-n", rec["name"]]
    if rec.get("session_id"):
        argv += ["--resume", rec["session_id"]]
    return argv


# ---------- build ----------

_LAYER_LABELS = {"provider": "Провайдер", "model": "Модель", "window": "Окно контекста", "thresholds": "Пороги", "bypass": "Без вопросов о правах"}


def _launch_rows(extras):
    """From the launch builder: «value (layer)» per known key, then its warnings and errors. Unknown keys are never shown."""
    rows = []
    for key, label in _LAYER_LABELS.items():
        for l in extras.get("layers") or []:
            if isinstance(l, dict) and l.get("key") == key:
                rows.append((label, "%s (%s)" % (clean(l.get("value")), clean(l.get("layer")))))
    if extras.get("launch_warnings"):
        rows.append(("Предупреждения", [clean(w, 200) for w in extras["launch_warnings"]]))
    if extras.get("launch_errors"):
        rows.append(("Ошибки", [clean(w, 200) for w in extras["launch_errors"]]))
    return rows


def _lst(v):
    return list(v) if v else None


def _grp(title, rows):
    return {"title": title, "rows": [{"label": k, "value": v} for k, v in rows]}


def _mcode(name, item, mc):
    j = (mc or {}).get("journal")
    rows = [("Модель", item.get("model")), ("Контекст занят, %", None if item.get("ctx") is None else str(item["ctx"])), ("Статус", item.get("status")),
            ("Простой", ago(item.get("idle"))), ("Сессия журнала", trunc((mc or {}).get("sid")) if (mc or {}).get("sid") else None),
            ("Каталог журнала", trunc(os.path.basename(os.path.dirname(j))) if j else None), ("Программа", "minimax-code"),
            ("tmux", f"{item['tsession']}:{name}" if item.get("tsession") else None)]
    return {"source": "mcode", "by_recipe": False, "groups": [_grp("MiniMax Code", rows)]}


def _codex(name, item):
    rows = [("Модель", item.get("model")), ("Контекст занят, %", None if item.get("ctx") is None else str(item["ctx"])),
            ("Статус", item.get("status")), ("Простой", ago(item.get("idle"))),
            ("Токенов в контексте", item.get("tokens")), ("Программа", "codex"),
            ("tmux", f"{item['tsession']}:{name}" if item.get("tsession") else None)]
    return {"source": "codex", "by_recipe": False, "groups": [_grp("Codex", rows)]}


def _opencode(name, item):
    rows = [("Модель", item.get("model")), ("Контекст занят, %", None if item.get("ctx") is None else str(item["ctx"])),
            ("Статус", item.get("status")), ("Простой", ago(item.get("idle"))),
            ("Токенов в контексте", item.get("tokens")), ("Программа", "opencode2"),
            ("tmux", f"{item['tsession']}:{name}" if item.get("tsession") else None)]
    return {"source": "opencode", "by_recipe": False, "groups": [_grp("OpenCode", rows)]}


def build(name, item, sess, argv, env, recipe, settings, extras, mcode=None):
    """The `params` object of the agent card. `sess` — the live session record (None: stopped), `argv`/`env` — of its process (env already
    merged with the `--settings` env), `recipe` — `aia recipe` dict, `settings` — parsed settings dicts, `extras` — home/tiers/reminders/window."""
    item, extras = item or {}, extras or {}
    if item.get("launcher") == "mcode":
        return _mcode(name, item, mcode)
    if item.get("launcher") == "codex":
        return _codex(name, item)
    if item.get("launcher") == "opencode":
        return _opencode(name, item)
    live = bool(sess)
    if not live:
        if not recipe:
            return {"source": "none", "by_recipe": True, "groups": []}
        argv = recipe_argv(recipe)
    a = parse_argv(argv)
    st = settings_view(settings)
    e = env_view(env) if live and env is not None else {}
    rec = recipe or {}
    sess = sess or {}
    wrapper = ((env or {}).get("AIA_LAUNCHER") if live else None) or rec.get("launcher") or item.get("launcher") or None
    launch = [("Программа", a["program"]), ("Обёртка (launcher)", clean(wrapper) if wrapper else None), ("Роль (--agent)", a["agent"] or rec.get("agent")),
              ("Имя (-n)", a["name"] or rec.get("name") or name), ("Сессия (id)", trunc(sess.get("sid") or a["resume"] or rec.get("session_id") or "") or None),
              ("Каталог", sess.get("cwd") or rec.get("cwd")), ("Тип", rec.get("kind"))]
    if live:
        launch += [("pid", None if sess.get("pid") is None else str(sess["pid"])), ("Версия Claude Code", sess.get("version")),
                   ("tmux", f"{item['tsession']}:{name}" if item.get("tsession") else None), ("Запущена", ago(sess.get("started_ago"))),
                   ("Статус сменился", ago(sess.get("status_ago") if sess.get("status_ago") is not None else item.get("idle")))]
    mode = a["permission_mode"] or ("по настройкам: " + st["default_mode"] if st["default_mode"] else "по настройкам")
    model = (item.get("model") if live else None) or a["model"]
    groups = [_grp("Запуск", launch),
              _grp("Модель", [("Модель", model), ("--model", a["model"]), ("Effort", a["effort"]), ("Окно контекста", extras.get("window"))]),
              _grp("Права", [("Режим", mode), ("Разрешённые инструменты", _lst(a["allowed_tools"])), ("Запрещённые инструменты", _lst(a["disallowed_tools"])),
                             ("Доп. каталоги (--add-dir)", _lst(a["add_dir"]))]),
              _grp("Настройки и плагины", [("--settings", _lst(a["settings"])), ("--mcp-config", _lst(a["mcp_config"])), ("--plugin-dir", _lst(a["plugin_dir"])),
                                           ("statusLine", st["status_line"]), ("Хуков в настройках", str(st["hooks"]) if live or settings else None),
                                           ("Плагины включены", _lst(st["plugins"])), ("Прочие флаги", _lst(a["other"]))])]
    if live:
        envrows = [(k, e.get(k)) for k in ENV_MAIN] + [(k, v) for k, v in e.items() if k not in ENV_MAIN]
        groups.append(_grp("Окружение", [("Провайдер", provider(env, a["program"], rec))] + envrows))
    flags = [k for k in ("env_read", "launcher_unknown") if rec.get(k)] + (["provider_vars: " + ", ".join(clean(x) for x in rec["provider_vars"])] if rec.get("provider_vars") else [])
    groups.append(_grp("Рецепт", [("Команда", safe_command(rec.get("command"))), ("Программа (launcher)", clean(rec["launcher"]) if rec.get("launcher") else None),
                                  ("Учётка (identity)", clean(rec["identity"]) if rec.get("identity") else None),
                                  ("Заданы вручную", _lst(rec.get("user_set"))), ("Окружение прочитано", {True: "да", False: "нет"}.get(rec.get("env_read"))),
                                  ("Обновлён", rec.get("updated"))]))
    ln = _launch_rows(extras)
    if ln:
        groups.append(_grp("Сборка запуска", ln))
    groups.append(_grp("Прочее", [("Дом (pin)", extras.get("home")), ("Пороги контекста", extras.get("tiers")),
                                  ("Пинг", extras.get("ping")),
                                  ("Напоминаний", None if extras.get("reminders") is None else str(extras["reminders"])), ("Флаги рецепта", _lst(flags))]))
    return {"source": "live" if live else "recipe", "by_recipe": not live, "groups": groups}


# ---------- reads for the server (cheap, no subprocess) ----------

_SRC = os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src")


def extras_for(name, sid):
    """home pin, context tiers of this name, reminders count, context window — each source optional, never raises."""
    out = {}
    try:
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from aia import claude, config, effective, home, idle, launch, recipe, session_settings
        cfg = config.load()
        rec = recipe.read(name) or {}
        built = launch.build(cfg, name, rec.get("launcher") or "claude", bypass=launch.real_bypass(cfg, rec),
                             settings=session_settings.of(name))
        out["layers"], out["launch_warnings"], out["launch_errors"] = built.layers, built.warnings, built.errors
        if sid:
            out["home"] = home.home_of(cfg, sid)
        t, tsrc = effective.tiers(cfg, name, env=False)      # the core's one order: session > role > config
        nums = " ".join(map(str, (t if t[2] else t[:2]))) if t else ""
        out["tiers"] = (nums if tsrc in ("session", "role") else "по умолчанию: " + nums) if t else None
        p = session_settings.ping_of(name)
        row = dict(claude.by_sid(sid) or {}) if sid else {}
        row.setdefault("name", name)
        if rec.get("agent") and not row.get("agent"):
            row["agent"] = rec.get("agent")
        mode, src = idle.mode_of(cfg, row, idle._load("marks.json"))
        keys = [k for k in ("pct", "tokens", "lead", "growth", "period") if k in p]
        out["ping"] = "%s (%s)" % (mode, src) + (", " + ", ".join("%s %s" % (k, p[k]) for k in keys) if keys else "")
    except Exception:
        pass
    try:
        with open(os.path.expanduser(f"~/.local/state/aimost/reminders/{name}.json"), encoding="utf-8") as f:
            out["reminders"] = len((json.load(f) or {}).get("items") or [])
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return out
