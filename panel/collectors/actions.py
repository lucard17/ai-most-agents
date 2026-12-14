"""Действия над агентами из панели — через те же команды, что у человека (`bot`, `session-move`, `session-close`, `chat-inbox`), белый список и журнал.

Два шага: dry=True показывает, что будет сделано; dry=False выполняет. Имя — из дерева панели (живые и известные), провайдер — из списка.
Журнал — таблица actions в panel.db (время, действие, имя, код возврата; вывод команд и тексты не пишутся).
"""
import os, re, subprocess

from . import registry

HOME = os.path.expanduser("~")
BIN = os.environ.get("AIA_PANEL_BIN") or os.path.join(HOME, "p/l17/my-workbench/bin")        # bot, session-close — до фазы 2 (свёртка в aia) лежат в my-workbench
CHAT_INBOX = os.path.join(HOME, "p/l17/agents/bin/chat-inbox")
PROVIDERS = {"", "claude", "go", "tesla", "flash", "kodik", "local"}
NAME = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")
ENV_PATH = ":".join([HOME + "/.local/bin", HOME + "/.local/share/mise/shims", "/usr/local/bin", "/usr/bin", "/bin"])
ACTIONS = ("up", "restart", "compact", "close", "forget")
COMPACT_TEXT = "панель l17 → {n}: пожалуйста, сожмись (/self-compact) на ближайшей границе шага; если сейчас нельзя — скажи почему."


def _run(argv, timeout):
    env = dict(os.environ, PATH=ENV_PATH + ":" + os.environ.get("PATH", ""))
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
    return p.returncode, ((p.stdout or "") + (p.stderr or ""))[-4000:]


def build(action, name, provider="", dry=True, names=()):
    """argv команды (None — действие внутреннее) или ValueError с причиной отказа."""
    if action not in ACTIONS:
        raise ValueError("действие не из списка")
    if not NAME.match(name or "") or name not in names:
        raise ValueError("неизвестное имя")
    if provider not in PROVIDERS:
        raise ValueError("провайдер не из списка")
    if provider and action not in ("up", "restart"):
        raise ValueError("провайдер — только для «поднять» и «перезапустить»")
    if action == "forget":
        return None
    if action == "close":
        return [os.path.join(BIN, "session-close"), name] + ([] if dry else ["--yes"])
    if action == "compact":
        return None if dry else [CHAT_INBOX, "put", name, COMPACT_TEXT.format(n=name), "--from", "l17", "--kind", "message"]
    argv = [os.path.join(BIN, "bot"), action, name]
    if action == "up":
        argv += ["--mux", "tmux"]                   
    if provider:
        argv += ["--provider", provider]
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


def run(action, name, provider="", dry=True, names=(), db=None, live=()):
    argv = build(action, name, provider, dry, names)
    if argv is None:                                  # внутреннее действие или показ без команды
        if action == "forget" and not dry:
            ok = registry.forget(db, name) if db is not None else False
            registry.log(db, action, name, "убран из списка" if ok else "его не было", 0) if db is not None else None
            return {"cmd": f"forget {name}", "rc": 0, "out": "убран из списка известных агентов" if ok else "в списке его не было"}
        if action == "compact":
            return {"cmd": f"chat-inbox put {name}", "rc": 0, "out": f"Агенту {name} уйдёт просьба в ящик:\n" + COMPACT_TEXT.format(n=name)}
        return {"cmd": f"forget {name}", "rc": 0, "out": f"{name} уберётся из списка известных агентов; процесс не затрагивается."}
    if action == "up" and not dry and name not in live:
        _clear_stale(name)
    rc, out = _run(argv, 120)
    if not dry and db is not None:
        registry.log(db, action, name, f"provider={provider or '-'}", rc)
    return {"cmd": " ".join([os.path.basename(argv[0])] + [a if a != COMPACT_TEXT.format(n=name) else "<просьба>" for a in argv[1:]]), "rc": rc, "out": out}
