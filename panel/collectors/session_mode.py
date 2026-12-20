"""Глобальный режим ящика ai-most для панели — через CLI моста (`aimost inbox global-mode [value] --json`):
одно значение off|cli|auto|chat на все роли; off не устанавливает глобальный режим (файл .global-mode удаляется),
auto/chat/cli записывают его, личные режимы ролей не трогаются (off и auto возвращают к ним). Мост постарее,
не знающий команды, — состояние ok=false с ошибкой, не исключение. Значение меняет только владелец из панели."""
import datetime, json, os, shutil, subprocess

from . import actions

TIMEOUT = 20
VALUES = ("off", "cli", "auto", "chat")


def _path():
    return actions.ENV_PATH + ":" + os.environ.get("PATH", "")


def _aimost():
    return shutil.which("aimost", path=_path()) or ""


def build(value=None, json_out=False):
    """Аргументы вызова (без пути к aimost): `inbox global-mode [<value>] [--json]`; None — aimost не найден."""
    exe = _aimost()
    if not exe:
        return None
    return [exe, "inbox", "global-mode"] + ([str(value)] if value else []) + (["--json"] if json_out else [])


def _run(argv):
    """(stdout, "") или (None, односрочная причина ошибки)."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, env=dict(os.environ, PATH=_path()))
    except OSError as e:
        return None, "aimost не запустился: " + type(e).__name__
    except subprocess.TimeoutExpired:
        return None, "aimost не ответил за %d с" % TIMEOUT
    if r.returncode != 0:
        why = " ".join((r.stderr or r.stdout or "").split())[:200]
        if "invalid choice: 'global-mode'" in why:
            why = "aimost не знает команду global-mode — нужна версия моста ai-most с ней"
        elif "invalid choice: 'off'" in why:
            why = "aimost не знает режим off — нужна версия моста ai-most с ним"
        return None, why or ("aimost вернул код %d" % r.returncode)
    return r.stdout or "", ""


def state():
    """{"ok", "value": off|cli|auto|chat|null, "at": unix|null, "since": "дд.мм чч:мм"|"", "error"} — `inbox global-mode --json`."""
    argv = build(json_out=True)
    if argv is None:
        return {"ok": False, "value": None, "at": None, "since": "", "error": "aimost не найден в PATH — мост ai-most не установлен"}
    out, err = _run(argv)
    if err:
        return {"ok": False, "value": None, "at": None, "since": "", "error": err}
    try:
        d = json.loads(out)
        value, at = d.get("value"), d.get("at")
    except (ValueError, AttributeError):
        return {"ok": False, "value": None, "at": None, "since": "", "error": "непонятный ответ aimost"}
    if value not in VALUES or not (at is None or (isinstance(at, int) and not isinstance(at, bool))):
        return {"ok": False, "value": None, "at": None, "since": "", "error": "непонятный ответ aimost"}
    since = datetime.datetime.fromtimestamp(at).strftime("%d.%m %H:%M") if at is not None else ""
    return {"ok": True, "value": value, "at": at, "since": since, "error": ""}


def set_value(value):
    """Записать глобальный режим: {"rc", "out", "state"} (out — строка моста или причина ошибки)."""
    if value not in VALUES:
        raise ValueError("режим: off, cli, auto или chat")
    argv = build(value)
    if argv is None:
        return {"rc": 1, "out": "aimost не найден в PATH — мост ai-most не установлен", "state": state()}
    out, err = _run(argv)
    return {"rc": 0 if not err else 1, "out": (out or err or "").strip(), "state": state()}
