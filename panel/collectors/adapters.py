"""The panel's table of the non-Claude harnesses (mcode, codex, opencode) — one place instead of a copied branch per name.

Who is a harness and in which order ties break is the core's (`aia.harness.ADAPTERS`, `harness.of`); this module only maps
each name to the panel collector that reads its windows (`collectors/<name>.py`: `COMMANDS`, `cached_info`, `apply`,
`forget_except`) and holds the panel's one policy for them: a session of such a harness gets only up / restart / close,
no provider, model or settings. Adding a harness = one row in `TABLE` (and its collector); no other place lists names.
Test: tests/test_adapters.py.
"""
from . import _engine  # noqa: F401  (src on sys.path, once)
from . import codex, mcode, opencode
from . import status as sts
from aia import config, harness

TABLE = {"mcode": mcode, "codex": codex, "opencode": opencode}
NAMES = tuple(harness.ADAPTERS)                      # the core's order: the first harness that has a role of a name owns it
assert set(TABLE) == set(NAMES), "panel adapters differ from aia.harness.ADAPTERS"
ALLOWED_ACTIONS = ("up", "restart", "close")


def command_of(pcmd):
    """The harness whose tmux pane command is `pcmd` ("" for none, e.g. a Claude window)."""
    for n in NAMES:
        if pcmd in TABLE[n].COMMANDS:
            return n
    return ""


def apply_window(it, pcmd, name, wid):
    """Put the facts of an adapter window (read from its pane / journal / service) on the tree item; no-op for others."""
    n = command_of(pcmd)
    if n:
        TABLE[n].apply(it, TABLE[n].cached_info(name, wid))
    return it


def forget_except(items):
    """Drop the cached readings of windows that are gone (each harness keeps its own cache by window id)."""
    for n in NAMES:
        TABLE[n].forget_except({i.get("window") for i in items if i.get("launcher") == n})


def roles():
    """{name: (harness, role)} of the wake-list roles of every non-Claude harness; the first harness in the core's order owns a
    name, a broken list hides nothing else."""
    out = {}
    try:
        cfg = config.load()
    except Exception:
        cfg = None
    for n in NAMES:
        try:
            for name, r in (harness.REGISTRY[n].roles(cfg) or {}).items():
                out.setdefault(name, (n, r))
        except Exception:
            continue
    return out


def stopped_item(name, h, role):
    """The tree item of a wake-list role that has no live window ("not running", with the play button)."""
    return {"name": name, "mark": "", "status": sts.STOPPED, "mux": None, "live": False, "launcher": h, "model": role.get("model") or ""}


def harness_of(name, item=None):
    """The non-Claude harness of `name`, "" for a Claude session: what the tree item says (its launcher), else the core's rule
    (`harness.of`: the live process, then the wake-list role) — the same dispatch `aia up|restart|close` will use."""
    n = (item or {}).get("launcher")
    if n in TABLE:
        return n
    try:
        n = harness.of(config.load(), name).name
    except Exception:
        return ""
    return n if n in TABLE else ""


def check_action(name, item, action, provider="", model="", changes=None, force=False):
    """ValueError (a 400 for the page) when an action is not for a session of a non-Claude harness; None when it is fine
    or when `name` is a Claude session."""
    h = harness_of(name, item)
    if not h:
        return
    if action not in ALLOWED_ACTIONS:
        raise ValueError("%s: доступны только поднять, перезапустить и закрыть" % h)
    if provider or model or changes is not None:
        raise ValueError("%s не сессия Claude: провайдер, модель и настройки для неё не применяются" % h)
    if force and action not in ("restart", "close"):
        raise ValueError("%s: force — только для «перезапустить» и «закрыть»" % h)


def card_extra(name, item):
    """What the card of `item` needs beyond the tree item: mcode's journal (its facts live in a journal file, not a service);
    None for every other harness."""
    if (item or {}).get("launcher") != "mcode":
        return None
    sid = mcode.session_id(name)
    return {"sid": sid, "journal": mcode.find_journal_cached(item.get("window") or ("name:" + name), sid) if sid else None}
