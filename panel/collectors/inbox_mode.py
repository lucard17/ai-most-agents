"""Режим ящика ai-most у роли для панели — только чтение файлов моста (без подпроцессов и без записи):
эффективный режим (chat|cli) по тем же правилам, что `aimost inbox mode <role>` (`aimost/inbox.py: mode_of`):
глобальный `.global-mode` chat|cli сильнее всего (под cli живая фоновая сессия остаётся в chat); затем личный
файл роли `<role>.mode` chat|cli; `auto` (или нет файла) выводится: фоновая сессия → chat, роль в wake.list →
chat, свой бот → chat, иначе cli. Нет каталога ящика — моста нет, state() → None. Ошибок наружу нет.

The ONE place of the bridge's directories for the panel (`inbox_dir`, `state_dir`, `reminders_dir`, `unread_count`): the
rule is aimost's own (`aimost/paths.py`): `AIMOST_INBOX_DIR`, else `<state>/inbox` with `AIMOST_STATE_DIR` or
`$XDG_STATE_HOME/aimost`. The tree badge, the card feed, the change probe and the mode badge all ask these."""
import os
import re
from pathlib import Path

MODES = ("auto", "chat", "cli")
GLOBAL_MODES = ("off", "cli", "auto", "chat")
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def _xdg(var, default):
    return Path(os.environ.get(var) or os.path.join(os.path.expanduser("~"), default))


def state_dir():
    return Path(os.environ.get("AIMOST_STATE_DIR") or _xdg("XDG_STATE_HOME", ".local/state") / "aimost")


def inbox_dir():
    return Path(os.environ.get("AIMOST_INBOX_DIR") or state_dir() / "inbox")


def reminders_dir():
    return state_dir() / "reminders"


def unread_count(name):
    """Unread events of a role's inbox: journal lines minus the cursor (0 when there is no journal)."""
    base = inbox_dir() / name
    try:
        n = sum(1 for _ in open(str(base) + ".jsonl", "rb"))
        cur = int((open(str(base) + ".cursor").read().strip() or 0))
        return max(0, n - cur)
    except (OSError, ValueError):
        return 0


def config_dir():
    return Path(os.environ.get("AIMOST_CONFIG_DIR") or _xdg("XDG_CONFIG_HOME", ".config") / "aimost")


def wake_list_path():
    return Path(os.environ.get("AIMOST_WAKE_LIST") or config_dir() / "wake.list")


def _read_mode(path):
    """(значение, когда) из файла `<mode> [<epoch>]`; плохой или чужой — (None, None)."""
    try:
        parts = path.read_text().split()
        if not parts or parts[0] not in MODES:
            return None, None
        at = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        return parts[0], at
    except (OSError, ValueError, UnicodeDecodeError):
        return None, None


def global_mode(d=None):
    """(off|cli|auto|chat, когда): `.global-mode`; нет файла/пустой/чужой — off."""
    d = Path(d) if d else inbox_dir()
    v, at = _read_mode(d / ".global-mode")
    return (v or "off"), at


def role_mode(role, d=None):
    """(auto|chat|cli, когда): личный файл роли `<role>.mode`; нет файла/чужой — auto."""
    if not isinstance(role, str) or not NAME_RE.match(role):
        return "auto", None
    d = Path(d) if d else inbox_dir()
    v, at = _read_mode(d / f"{role}.mode")
    return (v or "auto"), at


def wake_names():
    """Имена из реестра пробуждения (`wake.list`): set; битый/отсутствующий файл — пусто."""
    try:
        text = wake_list_path().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()
    try:
        import tomllib
        d = tomllib.loads(text)
        entries = d.get("entry") if isinstance(d, dict) else None
        return {e.get("name") for e in (entries or []) if isinstance(e, dict) and isinstance(e.get("name"), str)}
    except Exception:
        return set(re.findall(r'^\s*name\s*=\s*"([A-Za-z0-9._-]{1,80})"', text, re.M))


def own_bot(role):
    """Есть ли у роли свой бот: свежий кэш моста `.modes/<role>` (`bot`/`nobot`), иначе файл токена бота."""
    if not isinstance(role, str) or not NAME_RE.match(role):
        return False
    d = inbox_dir()
    try:
        c = (d / ".modes" / role).read_text().strip()
        if c in ("bot", "nobot"):
            return c == "bot"
    except (OSError, UnicodeDecodeError):
        pass
    try:
        return any((p / role).is_file() for p in (config_dir() / "bots").iterdir() if p.is_dir())
    except OSError:
        return False


def state(role, background=False):
    """{"mode": chat|cli, "value": auto|chat|cli, "source": global|label|background|wake list|own bot|default,
    "global": off|cli|auto|chat} — эффективный режим роли; None, если каталога ящика моста нет."""
    try:
        d = inbox_dir()
        if not d.is_dir():
            return None
        g, _ = global_mode(d)
        value, _ = role_mode(role, d)
        if g in ("chat", "cli"):
            if g == "cli" and background:
                return {"mode": "chat", "value": value, "source": "background", "global": g}
            return {"mode": g, "value": value, "source": "global", "global": g}
        if value in ("chat", "cli"):
            return {"mode": value, "value": value, "source": "label", "global": g}
        if background:
            return {"mode": "chat", "value": "auto", "source": "background", "global": g}
        if isinstance(role, str) and role in wake_names():
            return {"mode": "chat", "value": "auto", "source": "wake list", "global": g}
        if own_bot(role):
            return {"mode": "chat", "value": "auto", "source": "own bot", "global": g}
        return {"mode": "cli", "value": "auto", "source": "default", "global": g}
    except Exception:
        return None


def attach(it, background=None):
    """Дописать режим ящика в элемент дерева (живой, фоновый, не запущен): inbox_mode, inbox_mode_value, inbox_mode_src.
    `background` — факт «сессия живёт в фоне» (живая фоновая `claude --bg` или ролевая сессия, как `role_session` моста);
    None — по `mux == "bg"`."""
    if background is None:
        background = it.get("mux") == "bg"
    s = state(it.get("name") or "", background=bool(background))
    if s:
        it["inbox_mode"] = s["mode"]
        it["inbox_mode_value"] = s["value"]
        it["inbox_mode_src"] = s["source"]
    return it
