"""Действия над агентами из панели — через те же команды, что у человека (`aia up|restart run|close` этого репозитория, `aimost inbox put`), белый список и журнал.

Два шага: dry=True показывает, что будет сделано; dry=False выполняет. Имя — из дерева панели (живые и известные), провайдер — из списка.
Журнал — таблица actions в panel.db (время, действие, имя, код возврата; вывод команд и тексты не пишутся).
Действие `config` меняет настройки сессии через `aia session set` (движок — `aia.session_edit`); в журнал идут только ИМЕНА ключей, не значения.
Действие `copy` (`name` — откуда, `to` — новое имя) делает новую именованную сессию из рецепта этой через `aia session copy`; в журнал — только имена.
"""
import json, os, re, shlex, shutil, subprocess, sys, threading

from . import nodes, registry

HOME = os.path.expanduser("~")
AIA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "bin", "aia")   # aia ЭТОГО репозитория: <repo>/bin/aia
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src")


def providers():
    """Алиасы провайдеров — ключ `providers` конфига aia (по умолчанию только claude)."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import config
        return list(config.load().get("providers") or ["claude"])
    except Exception:
        return ["claude"]


def provider_sessions(tree):
    """{алиас: [имя, …]} — какие живые сессии стоят сейчас на каждом провайдере: лаунчер сессии равен лаунчеру
    провайдера (`providers` конфига aia; у алиаса без записи — он сам, напр. codex). Остановленные (`live: False`)
    не считаются; лаунчер без алиаса (mcode, обёртка-учётка) идёт своим ключом — карточки у него может и не быть."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import config, providers as aia_providers
        cfg = config.load()
    except Exception:
        return {}
    by_launcher = {}
    for alias in providers():
        try:
            l = aia_providers.resolve(cfg, alias) or alias
        except Exception:
            l = alias
        by_launcher.setdefault(l, []).append(alias)
    out = {}
    for g in (tree or {}).get("groups", []):
        for it in g.get("items", []):
            if it.get("live") is False or it.get("status") == "не запущен":
                continue
            l, nm = it.get("launcher") or "", it.get("name")
            if not l or not nm:
                continue
            for alias in by_launcher.get(l, [l]):
                out.setdefault(alias, []).append(nm)
    return out


def identities():
    """Имена учёток-обёрток — `aia.providers.identities` (исполняемые файлы в PATH с защищённым префиксом + список `identities` конфига);
    только имена, содержимое обёрток не читается."""
    try:
        _ensure_path()                                 # the same PATH the aia subprocesses see (the service's own is bare)
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import config, providers as aia_providers
        return aia_providers.identities(config.load())
    except Exception:
        return []


def provider_models():
    """{алиас: [модель, …]} из профилей провайдеров — `aia.providers.models`; нет профиля — моделей нет, без исключения;
    секреты не отдаются (только имена моделей)."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import config, providers as aia_providers
        return aia_providers.models(config.load())
    except Exception:
        return {}


def provider_defaults():
    """{алиас: модель} — модель провайдера по умолчанию: `model` (или `ANTHROPIC_MODEL`) его профиля, для
    конфиг-драйвового лаунчера — из объекта в конфиге; у простого claude — `sonnet`. Только имена, без секретов."""
    try:
        _ensure_path()
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import config, providers as aia_providers
        cfg = config.load()
        out = {}
        for alias in providers():
            launcher = aia_providers.resolve(cfg, alias)
            if not launcher:
                continue
            prof = aia_providers.profile_for(launcher, cfg) or {}
            env = prof.get("env") if isinstance(prof.get("env"), dict) else {}
            m = prof.get("model") or env.get("ANTHROPIC_MODEL") or ""
            if not m and os.path.basename(launcher) == "claude":
                m = "sonnet"
            if isinstance(m, str) and m:
                out[alias] = m
        return out
    except Exception:
        return {}


def recipe_launcher(name: str) -> str:
    """The launcher recorded in the session's recipe ("" — none) — `session.get(name).recipe`. A background session's
    process is the daemon's spare: its environment has no AIA_LAUNCHER, so the recipe is the one place the provider is
    known for it."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import session
        launcher = session.get(name).recipe.get("launcher")
        return launcher if isinstance(launcher, str) else ""
    except Exception:
        return ""


def mcode_roles():
    """mcode-роли, известные мосту (записи wake.list с `adapter = "mcode"`): {имя: {cwd, model, args, tui}} —
    `session.roles("mcode")` (по env `AIA_MCODE_WAKE_LIST` или конфигу). Пусто при любой ошибке — без ролей."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import session
        return session.roles("mcode")
    except Exception:
        return {}


def codex_roles():
    """Codex-роли моста (записи wake.list с `adapter = "codex"`): `session.roles("codex")`. Пусто при любой ошибке."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import session
        return session.roles("codex")
    except Exception:
        return {}


def opencode_roles():
    """OpenCode V2-роли моста (записи wake.list с `adapter = "opencode"`): `session.roles("opencode")`. Пусто при любой ошибке."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import session
        return session.roles("opencode")
    except Exception:
        return {}


def _ensure_path():
    """The panel's service has a bare PATH without `claude` (a mise shim): in process, `claude agents --json` then fails and
    every session looks stopped. The directories `_run` already adds for the commands it starts are added once here too."""
    have = os.environ.get("PATH", "").split(":")
    missing = [d for d in ENV_PATH.split(":") if d not in have]
    if missing:
        os.environ["PATH"] = ":".join(missing + [x for x in have if x])


def session_show(name):
    """The session's form data (`session.get(name).show()`), in process; LookupError when the name has no recipe."""
    _ensure_path()
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    from aia import session
    return session.get(name).show()


def edit_keys():
    """The editable settings — the engine's own list (the one whitelist)."""
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    from aia import session_edit
    return tuple(session_edit.KEYS)


NAME = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")
MODEL_RE = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._/~:@+\[\]-]{0,100}\Z")
ENV_PATH = ":".join([HOME + "/.local/bin", HOME + "/.local/share/mise/shims", "/usr/local/bin", "/usr/bin", "/bin"])
SENDER = os.environ.get("AIA_PANEL_USER") or "user"      # от чьего имени панель кладёт сообщение в ящик
ACTIONS = ("up", "restart", "compact", "close", "forget", "config", "copy", "identity-fix", "identity-undo")
IDENTITY_ACTIONS = ("identity-fix", "identity-undo")
CONFIG_MAX_VALUE = 300
COMPACT_TEXT = "панель → {n}: пожалуйста, сожмись (/self-compact) на ближайшей границе шага; если сейчас нельзя — скажи почему."


def _run(argv, timeout):
    env = dict(os.environ, PATH=ENV_PATH + ":" + os.environ.get("PATH", ""))
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    return p.returncode, ((p.stdout or "") + (p.stderr or ""))[-4000:]


def _config_args(changes):
    """`key=value` arguments of `aia session set` from the form's changes, or ValueError. Whitelisted keys; a value is a string
    (a whole number is taken as text), None clears (`default`); no empty value, NUL or line break, at most CONFIG_MAX_VALUE characters."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("нет изменений: нужен непустой набор «ключ: значение»")
    allowed = edit_keys()
    out = []
    for k, v in changes.items():
        if k not in allowed:
            raise ValueError("настройка «%s» не из списка" % k)
        if v is None:
            v = "default"
        if isinstance(v, bool) or not isinstance(v, (str, int)):
            raise ValueError("значение «%s»: строка или число" % k)
        v = str(v)
        if not v.strip():
            raise ValueError("значение «%s» пустое: чтобы сбросить, нужно «по умолчанию»" % k)
        if "\0" in v or "\n" in v or "\r" in v or len(v) > CONFIG_MAX_VALUE:
            raise ValueError("значение «%s»: одна строка не длиннее %d знаков" % (k, CONFIG_MAX_VALUE))
        out.append("%s=%s" % (k, v.strip()))
    return out


def identity_check(name):
    """{ok, missing} — статическая проверка контракта обёртки движком (`aia identity check --json`); ValueError, если имени нет в списке учёток."""
    if not NAME.match(name or "") or name not in identities():
        raise ValueError("обёртки с таким именем нет в списке учёток")
    rc, out = _run([AIA, "identity", "check", name, "--json"], 30)
    try:
        d = json.loads(out)
        return {"ok": bool(d["ok"]), "missing": str(d.get("missing") or "")}
    except (ValueError, KeyError, TypeError):
        return {"ok": False, "missing": out.strip()[-300:] or "проверка не удалась"}


def recipe_names():
    """Имена сессий, у которых есть рецепт (в том числе ещё не запускавшихся копий): «Поднять» работает и для них —
    `session.recipe_names()`."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import session
        return session.recipe_names()
    except Exception:
        return set()


def ephemeral_names():
    """Имена одноразовых сессий — рецепт с `"ephemeral": true` (`aia up|tab open|bg --ephemeral`, review-сессии, воркеры).
    Такие панель не держит в дереве после остановки: `build_tree` забывает их запись реестра (рецепт, транскрипт и расход
    остаются). `session.ephemeral_names()`; ошибка чтения — пустое множество, не исключение."""
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import session
        return session.ephemeral_names()
    except Exception:
        return set()


def build(action, name, provider="", dry=True, names=(), model="", changes=None, force=False, to=""):
    """argv команды (None — действие внутреннее) или ValueError с причиной отказа."""
    if action not in ACTIONS:
        raise ValueError("действие не из списка")
    if action in IDENTITY_ACTIONS:                    # `name` is an identity wrapper (a discovered one), not a session
        if provider or model or force or to or changes is not None:
            raise ValueError("для обёртки других параметров нет")
        if not NAME.match(name or "") or name not in identities():
            raise ValueError("обёртки с таким именем нет в списке учёток")
        if action == "identity-undo":
            return None if dry else [AIA, "identity", "undo", name]
        return [AIA, "identity", "fix", name, "--dry" if dry else "--yes"]
    if not NAME.match(name or "") or (name not in names and not (action == "up" and name in recipe_names())):   # «Поднять» и для копии, у которой есть рецепт, но ещё нет окна
        raise ValueError("неизвестное имя")
    if provider and provider not in providers():
        raise ValueError("провайдер не из списка")
    if provider and action not in ("up", "restart"):
        raise ValueError("провайдер — только для «поднять» и «перезапустить»")
    if model and action not in ("up", "restart"):
        raise ValueError("модель — только для «поднять» и «перезапустить»")
    if model and not MODEL_RE.match(model):
        raise ValueError("модель: латинские буквы (в любом регистре), цифры и . _ / ~ : @ + [ ] -, начинается с буквы, цифры или ~, не длиннее 101 знака")
    if force and action not in ("restart", "close"):
        raise ValueError("force — только для «перезапустить» и «закрыть»")
    if changes is not None and action != "config":
        raise ValueError("changes — только для настроек сессии")
    if to and action != "copy":
        raise ValueError("to — только для «копии»")
    if action == "copy":
        if provider or model or force or changes is not None:
            raise ValueError("копия берёт провайдер, модель и настройки из рецепта: их не задают")
        if not NEW_NAME.match(to or ""):
            raise ValueError("новое имя: строчные латинские буквы, цифры и дефис, не длиннее 60 знаков, начинается с буквы или цифры")
        if to == name or to in names or to in recipe_names():
            raise ValueError("имя «%s» занято: такая сессия уже есть" % to)
        return [AIA, "session", "copy", name, to, "--json"] + (["--dry"] if dry else [])
    if action == "config":
        if provider or model:
            raise ValueError("провайдер и модель настроек сессии задаются в changes")
        return [AIA, "session", "set", name] + _config_args(changes) + ["--json"] + (["--dry"] if dry else [])
    if action == "forget":
        return None
    if action == "close":
        return [AIA, "close", name] + ([] if dry else ["--yes"]) + (["--force"] if force else [])
    if action == "compact":
        if dry:
            return None
        return [shutil.which("aimost", path=ENV_PATH + ":" + os.environ.get("PATH", "")) or "aimost", "inbox", "put", name,
                COMPACT_TEXT.format(n=name), "--from", SENDER, "--kind", "message"]
    argv = [AIA, "up", name] if action == "up" else [AIA, "restart", "run", name]
    if provider:
        argv += ["--provider", provider]
    if model:
        argv += ["--model", model]
    if force:
        argv.append("--force")
    if dry:
        argv.append("--dry")
    return argv


_inflight = set()
_inflight_lock = threading.Lock()


class AlreadyRunning(Exception):
    """The same action on the same name is already in flight in this server (a double click, a second tab)."""


def claim(name, action):
    """One in-flight action per (name, action): a second identical one is refused until `release`."""
    with _inflight_lock:
        if (name, action) in _inflight:
            raise AlreadyRunning(f"{action} {name}: уже выполняется (already running)")
        _inflight.add((name, action))


def release(name, action):
    with _inflight_lock:
        _inflight.discard((name, action))


def _clear_stale(name):
    """Перед «Поднять»: убрать осиротевшее окно tmux с этим именем (процесса в них уже нет) — иначе `aia` откажется открывать новое.
    Под замком сессии (движок `aia.locks`): если с ней сейчас работает другое действие (перезапуск, закрытие), её окно не трогаем —
    это может быть окно, которое оно только что открыло; `aia up` сам скажет, что занято."""
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    from aia import locks
    try:
        with locks.session(name, wait=0, what="panel: clear stale window"):
            _kill_stale_windows(name)
    except locks.Busy:
        pass


def _kill_stale_windows(name):
    out = subprocess.run(["tmux", "list-windows", "-a", "-F", "#{session_name}\t#{window_id}\t#{window_name}"], capture_output=True, text=True).stdout
    for ln in out.splitlines():
        p = ln.split("\t")
        if len(p) == 3 and not p[0].startswith("view-") and p[2] == name:
            subprocess.run(["tmux", "kill-window", "-t", p[1]], capture_output=True)


def _ask(action: str, rc: int, out: str) -> str:
    """A refusal the panel turns into a question to the person instead of a dead end: `force` — the session is busy
    (an agreed busy close/restart is allowed with --force); `restart` — the session is already live (an agreed start
    becomes a restart). `""` — a plain refusal. (The phrases are the CLI's own, kept by its tests.)"""
    if rc != 1 or not out:
        return ""
    if action in ("close", "restart") and "not idle" in out:
        return "force"
    if action == "up" and "already live" in out:
        return "restart"
    return ""


def run(action, name, provider="", dry=True, names=(), db=None, live=(), model="", changes=None, force=False, to=""):
    argv = build(action, name, provider, dry, names, model, changes, force, to)
    if argv is None and action == "identity-undo":    # показ без команды: откат только по «Откатить»
        return {"cmd": f"aia identity undo {name}", "rc": 0, "out": f"Вернётся последняя копия обёртки {name} (файл .aia-bak-… рядом с ней)."}
    if argv is None:                                  # внутреннее действие или показ без команды
        if action == "forget" and not dry:
            ok = registry.forget(db, name) if db is not None else False
            registry.log(db, action, name, "убран из списка" if ok else "его не было", 0) if db is not None else None
            return {"cmd": f"forget {name}", "rc": 0, "out": "убран из списка известных агентов" if ok else "в списке его не было"}
        if action == "compact":
            return {"cmd": f"aimost inbox put {name}", "rc": 0, "out": f"Агенту {name} уйдёт просьба в ящик:\n" + COMPACT_TEXT.format(n=name)}
        return {"cmd": f"forget {name}", "rc": 0, "out": f"{name} уберётся из списка известных агентов; процесс не затрагивается."}
    if action == "up" and not dry and name not in live:
        _clear_stale(name)
    if action == "compact" and not dry and not shutil.which("aimost", path=ENV_PATH + ":" + os.environ.get("PATH", "")):
        return {"cmd": "aimost inbox put", "rc": 127, "out": "aimost не найден в PATH — просьба в ящик не отправлена (мост ai-most не установлен)"}
    rc, out = _run(argv, 120)
    if rc == 3 and "busy" in out:                     # a refusal of the engine's lock (restart/up/close): say it plainly, not a crash
        out = "Занято: с этой сессией сейчас работает другое действие. " + out.strip()
    shown = " ".join(["aia" if argv[0] == AIA else os.path.basename(argv[0])] + [a if a != COMPACT_TEXT.format(n=name) else "<просьба>" for a in argv[1:]])
    if action == "config":                            # key NAMES only: values may be paths and never go to the journal
        if not dry and db is not None:
            registry.log(db, action, name, "keys=" + ",".join(sorted(changes)), rc)
        try:
            result = json.loads(out)
        except ValueError:
            result = None
        return {"cmd": shown, "rc": rc, "out": out, "result": result if isinstance(result, dict) else None}
    if action in IDENTITY_ACTIONS:                    # names only: the output (a diff of the wrapper) is shown to the person, never kept
        if not dry and db is not None:
            registry.log(db, action, name, "identity=" + name, rc)
        return {"cmd": shown, "rc": rc, "out": out}
    if action == "copy":                              # names only: no flags, settings or paths of the recipe
        if not dry and db is not None:
            registry.log(db, action, name, "to=" + to, rc)
        try:
            result = json.loads(out)
        except ValueError:
            result = None
        return {"cmd": shown, "rc": rc, "out": out, "result": result if isinstance(result, dict) else None}
    if not dry and db is not None:
        registry.log(db, action, name, f"provider={provider or '-'} model={model or '-'}" + (" force" if force else ""), rc)
    return {"cmd": shown, "rc": rc, "out": out, "ask": _ask(action, rc, out)}


# New agent (the «Конструктор» form) -----------------------------------------------------------------------------------

# `aia tab open` itself accepts only this shape (tab.NAME); the panel refuses earlier, with the reason
NEW_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}\Z")
DESC_MAX = 160


def _agent_dirs():
    if SRC not in sys.path:
        sys.path.insert(0, SRC)
    from aia import config
    cfg = config.load()
    return [config.expand(d, cfg["_root"]) for d in (cfg.get("tab") or {}).get("agent_dirs") or []]


def _description(path):
    """First line of the frontmatter `description:` (a folded continuation is dropped), at most DESC_MAX characters."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read(20000).splitlines()
    except OSError:
        return ""
    if not lines or lines[0].strip() != "---":
        return ""
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        if ln.startswith("description:"):
            return ln.split(":", 1)[1].strip().strip("\"'")[:DESC_MAX]
    return ""


def list_roles(dirs=None):
    """Roles = `<name>.md` files of the aia `tab.agent_dirs`; the first directory wins on a repeated name (as `aia tab open` finds them)."""
    seen = {}
    for d in (_agent_dirs() if dirs is None else dirs):
        try:
            files = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in files:
            n = fn[:-3]
            if fn.endswith(".md") and NAME.match(n) and not n.startswith("-") and n not in seen and os.path.isfile(os.path.join(d, fn)):
                seen[n] = _description(os.path.join(d, fn))
    return [{"name": n, "description": seen[n]} for n in sorted(seen)]


def build_new(kind, name, role="", dir="", provider="", taken=(), roles=None, model="", identity=""):
    """argv of `aia tab open` for a new agent, or ValueError with the reason. `taken` — names of the tree and live windows; `roles` — role names."""
    if provider and provider not in providers():
        raise ValueError("провайдер не из списка")
    if model and not MODEL_RE.match(model):
        raise ValueError("модель: латинские буквы (в любом регистре), цифры и . _ / ~ : @ + [ ] -, начинается с буквы, цифры или ~, не длиннее 101 знака")
    if identity and identity not in identities():
        raise ValueError("учётка не из списка")
    if not NEW_NAME.match(name or ""):
        raise ValueError("имя: строчные латинские буквы, цифры и дефис, не длиннее 60 знаков, начинается с буквы или цифры")
    if name in taken:
        raise ValueError("имя «%s» занято: такой агент уже есть или его окно открыто" % name)
    model_args = ["--", "--model", model] if model else []
    ident_args = ["--identity", identity] if identity else []
    if kind == "role":
        names = [r["name"] for r in list_roles()] if roles is None else list(roles)
        if role not in names:
            raise ValueError("такой роли нет")
        return [AIA, "tab", "open", role, "--session", "agents", "--name", name, "--new"] + (["--provider", provider] if provider else []) + ident_args + model_args
    if kind == "dir":
        d = os.path.expanduser(dir or "")
        if not dir or "\0" in d or not os.path.isabs(d) or not os.path.isdir(d):
            raise ValueError("папки нет: нужен существующий абсолютный путь (можно с ~)")
        return [AIA, "tab", "open", name, "--session", "agents", "--cwd", os.path.normpath(d), "--new"] + (["--provider", provider] if provider else []) + ident_args + model_args
    raise ValueError("вид нового агента: role или dir")


TRUST_NOTE = "проверьте вкладку: возможен вопрос о доверии папке (claude спрашивает про новую папку, а aia ждёт ответа около 40 с и сообщает об ошибке, хотя вкладка открыта)"


def run_new(kind, name, role="", dir="", provider="", dry=True, taken=(), db=None, roles=None, model="", identity=""):
    argv = build_new(kind, name, role, dir, provider, taken, roles, model, identity)
    shown = " ".join(["aia"] + argv[1:])
    if dry:
        return {"cmd": shown, "rc": 0, "out": "Будет выполнено (без оболочки):\n" + shown + "\n(" + TRUST_NOTE + ")"}
    detail = ("role=%s" % role if kind == "role" else "dir") + (" identity=%s" % identity if identity else "")
    try:
        rc, out = _run(argv, 120)
    except subprocess.TimeoutExpired:
        if db is not None:
            registry.log(db, "new", name, detail + " timeout", 124)
        raise
    if db is not None:
        registry.log(db, "new", name, detail, rc)
    if rc:
        out = (out or "").rstrip() + "\n" + TRUST_NOTE
    return {"cmd": shown, "rc": rc, "out": out}


def run_remote(action, item, spec, provider="", dry=True, db=None, model="", changes=None, force=False):
    """Action on a remote agent (`name@node` item of the tree) through the argument list the operator wrote in the node's `actions`.
    Only `restart` and `close`, only when the node's config has that action; no shell; the only substitution is the agent's validated name and window.
    Two steps like the local ones: dry shows the command, dry=False runs it and writes the journal (time, action, name, return code)."""
    if action not in nodes.REMOTE_ACTIONS:
        raise ValueError("удалённый агент: это действие недоступно")
    if provider:
        raise ValueError("провайдер для удалённого агента не задаётся")
    if model:
        raise ValueError("модель для удалённого агента не задаётся")
    if changes is not None or force:
        raise ValueError("удалённый агент: настройки и force недоступны")
    template = ((spec or {}).get("actions") or {}).get(action)
    if not template:
        raise ValueError("удалённый агент: узел не настроен на это действие (нет actions.%s в конфиге)" % action)
    argv = nodes.expand(template, item.get("remote_name"), item.get("window") or "")      # ValueError: bad name / no window
    shown = " ".join(shlex.quote(a) for a in argv)
    if dry:
        return {"cmd": "%s на узле %s" % (action, item["node"]), "rc": 0, "out": "На узле %s будет выполнено (без оболочки):\n%s" % (item["node"], shown)}
    rc, out = _run(argv, 120)
    if db is not None:
        registry.log(db, action, item["name"], "node=%s" % item["node"], rc)
    return {"cmd": "%s на узле %s" % (action, item["node"]), "rc": rc, "out": out}
