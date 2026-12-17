"""Действия над агентами из панели — через те же команды, что у человека (`aia up|restart run|close` этого репозитория, `aimost inbox put`), белый список и журнал.

Два шага: dry=True показывает, что будет сделано; dry=False выполняет. Имя — из дерева панели (живые и известные), провайдер — из списка.
Журнал — таблица actions в panel.db (время, действие, имя, код возврата; вывод команд и тексты не пишутся).
"""
import os, re, shlex, shutil, subprocess, sys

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


def provider_models():
    """{алиас: [модель, …]} из профилей провайдеров: model, ANTHROPIC_DEFAULT_*_MODEL и ключи aia.max_context.
    Нет/нечитаем профиль — моделей нет, без исключения; секреты не отдаются (только имена моделей)."""
    out = {}
    try:
        if SRC not in sys.path:
            sys.path.insert(0, SRC)
        from aia import config, launch, providers as aia_providers, tiers
        cfg = config.load()
        for alias in providers():
            try:
                launcher = aia_providers.resolve(cfg, alias)
                if not launcher:
                    continue
                profile = tiers.provider_settings(launcher)
                models = []

                def add(v):
                    if isinstance(v, str) and v and v not in models:
                        models.append(v)

                add(profile.get("model"))
                env = profile.get("env") if isinstance(profile.get("env"), dict) else {}
                for k in ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL"):
                    add(env.get(k))
                mc = launch.aia_of(launcher, profile).get("max_context")
                if isinstance(mc, dict):
                    for k in mc:
                        add(k)
                if models:
                    out[alias] = models
            except Exception:
                continue
    except Exception:
        pass
    return out


NAME = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")
MODEL_RE = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._/~:@+\[\]-]{0,100}\Z")
ENV_PATH = ":".join([HOME + "/.local/bin", HOME + "/.local/share/mise/shims", "/usr/local/bin", "/usr/bin", "/bin"])
SENDER = os.environ.get("AIA_PANEL_USER") or "user"      # от чьего имени панель кладёт сообщение в ящик
ACTIONS = ("up", "restart", "compact", "close", "forget")
COMPACT_TEXT = "панель → {n}: пожалуйста, сожмись (/self-compact) на ближайшей границе шага; если сейчас нельзя — скажи почему."


def _run(argv, timeout):
    env = dict(os.environ, PATH=ENV_PATH + ":" + os.environ.get("PATH", ""))
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    return p.returncode, ((p.stdout or "") + (p.stderr or ""))[-4000:]


def build(action, name, provider="", dry=True, names=(), model=""):
    """argv команды (None — действие внутреннее) или ValueError с причиной отказа."""
    if action not in ACTIONS:
        raise ValueError("действие не из списка")
    if not NAME.match(name or "") or name not in names:
        raise ValueError("неизвестное имя")
    if provider and provider not in providers():
        raise ValueError("провайдер не из списка")
    if provider and action not in ("up", "restart"):
        raise ValueError("провайдер — только для «поднять» и «перезапустить»")
    if model and action not in ("up", "restart"):
        raise ValueError("модель — только для «поднять» и «перезапустить»")
    if model and not MODEL_RE.match(model):
        raise ValueError("модель: латинские буквы (в любом регистре), цифры и . _ / ~ : @ + [ ] -, начинается с буквы, цифры или ~, не длиннее 101 знака")
    if action == "forget":
        return None
    if action == "close":
        return [AIA, "close", name] + ([] if dry else ["--yes"])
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
    if dry:
        argv.append("--dry")
    return argv


def _clear_stale(name):
    """Перед «Поднять»: убрать осиротевшее окно tmux с этим именем (процесса в них уже нет) — иначе `aia` откажется открывать новое."""
    out = subprocess.run(["tmux", "list-windows", "-a", "-F", "#{session_name}\t#{window_id}\t#{window_name}"], capture_output=True, text=True).stdout
    for ln in out.splitlines():
        p = ln.split("\t")
        if len(p) == 3 and not p[0].startswith("view-") and p[2] == name:
            subprocess.run(["tmux", "kill-window", "-t", p[1]], capture_output=True)


def run(action, name, provider="", dry=True, names=(), db=None, live=(), model=""):
    argv = build(action, name, provider, dry, names, model)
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
    if not dry and db is not None:
        registry.log(db, action, name, f"provider={provider or '-'} model={model or '-'}", rc)
    return {"cmd": " ".join(["aia" if argv[0] == AIA else os.path.basename(argv[0])] + [a if a != COMPACT_TEXT.format(n=name) else "<просьба>" for a in argv[1:]]), "rc": rc, "out": out}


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


def build_new(kind, name, role="", dir="", provider="", taken=(), roles=None, model=""):
    """argv of `aia tab open` for a new agent, or ValueError with the reason. `taken` — names of the tree and live windows; `roles` — role names."""
    if provider and provider not in providers():
        raise ValueError("провайдер не из списка")
    if model and not MODEL_RE.match(model):
        raise ValueError("модель: латинские буквы (в любом регистре), цифры и . _ / ~ : @ + [ ] -, начинается с буквы, цифры или ~, не длиннее 101 знака")
    if not NEW_NAME.match(name or ""):
        raise ValueError("имя: строчные латинские буквы, цифры и дефис, не длиннее 60 знаков, начинается с буквы или цифры")
    if name in taken:
        raise ValueError("имя «%s» занято: такой агент уже есть или его окно открыто" % name)
    model_args = ["--", "--model", model] if model else []
    if kind == "role":
        names = [r["name"] for r in list_roles()] if roles is None else list(roles)
        if role not in names:
            raise ValueError("такой роли нет")
        return [AIA, "tab", "open", role, "--session", "agents", "--name", name, "--new"] + (["--provider", provider] if provider else []) + model_args
    if kind == "dir":
        d = os.path.expanduser(dir or "")
        if not dir or "\0" in d or not os.path.isabs(d) or not os.path.isdir(d):
            raise ValueError("папки нет: нужен существующий абсолютный путь (можно с ~)")
        return [AIA, "tab", "open", name, "--session", "agents", "--cwd", os.path.normpath(d), "--new"] + (["--provider", provider] if provider else []) + model_args
    raise ValueError("вид нового агента: role или dir")


TRUST_NOTE = "проверьте вкладку: возможен вопрос о доверии папке (claude спрашивает про новую папку, а aia ждёт ответа около 40 с и сообщает об ошибке, хотя вкладка открыта)"


def run_new(kind, name, role="", dir="", provider="", dry=True, taken=(), db=None, roles=None, model=""):
    argv = build_new(kind, name, role, dir, provider, taken, roles, model)
    shown = " ".join(["aia"] + argv[1:])
    if dry:
        return {"cmd": shown, "rc": 0, "out": "Будет выполнено (без оболочки):\n" + shown + "\n(" + TRUST_NOTE + ")"}
    detail = "role=%s" % role if kind == "role" else "dir"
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


def run_remote(action, item, spec, provider="", dry=True, db=None, model=""):
    """Action on a remote agent (`name@node` item of the tree) through the argument list the operator wrote in the node's `actions`.
    Only `restart` and `close`, only when the node's config has that action; no shell; the only substitution is the agent's validated name and window.
    Two steps like the local ones: dry shows the command, dry=False runs it and writes the journal (time, action, name, return code)."""
    if action not in nodes.REMOTE_ACTIONS:
        raise ValueError("удалённый агент: это действие недоступно")
    if provider:
        raise ValueError("провайдер для удалённого агента не задаётся")
    if model:
        raise ValueError("модель для удалённого агента не задаётся")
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
