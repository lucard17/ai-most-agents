"""The agent manifest for the panel's agent section: the core's own `agent.view` and `agent_write.apply_set` (docs/agent.md),
nothing re-implemented. The panel is one more caller of the one write path (`via="panel"`)."""
import contextlib, io, re, threading

from . import _engine  # noqa: F401  (src on sys.path, once)

_out_lock = threading.Lock()          # redirect_stdout is process-wide: one write at a time
MAX_VALUE = 300


class Busy(Exception):
    """Another process holds the agent's lock (a 409)."""


def valid_name(name):
    from aia import agent, agent_write
    return bool(agent.NAME_OK.match(name or "")) and name != agent_write.ARCHIVE


def view(name):
    from aia import agent, config
    return agent.view(config.load(), name)


def _items(items):
    """{key: value|None} -> ["key=value", ...] for `apply_set`; None removes (`-`); a bool is on/off. ValueError otherwise."""
    if not isinstance(items, dict) or not items:
        raise ValueError("items: нужен непустой набор «ключ: значение»")
    out = []
    for k, v in items.items():
        if not isinstance(k, str) or not k or "=" in k or len(k) > 120 or not re.match(r"^[A-Za-z0-9._@:+-]+\Z", k):
            raise ValueError("ключ «%s» не подходит" % str(k)[:60])
        if v is None:
            v = "-"
        elif isinstance(v, bool):
            v = "on" if v else "off"
        elif isinstance(v, (int, str)):
            v = str(v)
        else:
            raise ValueError("значение «%s»: строка, число, true/false или null" % k)
        if not v.strip() or "\0" in v or "\n" in v or "\r" in v or len(v) > MAX_VALUE:
            raise ValueError("значение «%s»: одна непустая строка не длиннее %d знаков" % (k, MAX_VALUE))
        out.append("%s=%s" % (k, v.strip()))
    return out


def set_items(name, items):
    """-> {"commit": sha|None, "note": str, "out": str}; ValueError (a 400, the core's message) on a refusal; Busy on the lock."""
    from aia import agent_write, config, locks
    args = _items(items)
    buf_o, buf_e = io.StringIO(), io.StringIO()
    with _out_lock:
        try:
            with contextlib.redirect_stdout(buf_o), contextlib.redirect_stderr(buf_e):
                rc = agent_write.apply_set(config.load(), name, args, via="panel")
        except locks.Busy as e:
            raise Busy(str(e))
    out, err = buf_o.getvalue().strip(), buf_e.getvalue().strip()
    if rc != 0:
        raise ValueError(err or out or "не удалось записать манифест")
    m = re.search(r"^committed (\S+)\s*$", out, re.M)
    note = "" if m else (out.splitlines()[-1] if out else "")
    return {"commit": m.group(1) if m else None, "note": note, "out": out}
