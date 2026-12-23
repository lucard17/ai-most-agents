"""session — the one domain of a named session: who it is, which harness runs it, and its whole life.

Everything that creates, moves, restarts, configures, copies, closes or forgets a named session belongs here; the CLI
(`aia up|close|restart|forget|session …`), the hooks and the panel are thin callers. The implementations still live in
their modules (`sessions`, `tab`, `restart`, `session_edit`, `providers`/`session_move`, `cli_forget`); this module owns
the shared vocabulary — harness detection and the `Session` facade — so a new caller never repeats the four-way
`mcode.role` / `codex.role` / `opencode.role` / `claude.by_name` dance.

Harnesses: `claude` (interactive and background), `mcode`, `codex`, `opencode` (wake-list roles with their own adapter).
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from . import claude, config, providers, recipe

HARNESSES = ("claude", "mcode", "codex", "opencode")
RECIPE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")


def _adapters():
    from . import codex, mcode, opencode
    return (("mcode", mcode), ("codex", codex), ("opencode", opencode))


def role_harness(cfg: dict, name: str) -> str:
    """The non-Claude harness whose wake-list entry (role) is `name`: mcode|codex|opencode, "" when none."""
    for harness, mod in _adapters():
        try:
            if mod.role(cfg, name) is not None:
                return harness
        except Exception:  # a broken wake list must not hide the other harnesses
            continue
    return ""


def live_harness(cfg: dict, name: str) -> str:
    """The harness of the LIVE process named `name`: claude|mcode|codex|opencode, "" when nothing live carries it."""
    if claude.by_name(name):
        return "claude"
    for harness, mod in _adapters():
        try:
            if mod.windows(cfg, name):
                return harness
        except Exception:
            continue
    return ""


def harness(cfg: dict, name: str) -> str:
    """Live first, then the wake-list role, else "" (an unknown name)."""
    return live_harness(cfg, name) or role_harness(cfg, name)


def get(name: str, cfg: Optional[dict] = None) -> "Session":
    """The session `name` — the facade of one named session."""
    return Session(name, cfg)


def name_of_sid(sid: str, cfg: Optional[dict] = None) -> str:
    """The name of the session running as `sid`: the recorded recipe carrying the id, else the wake-list role mapped
    to it (mcode/codex/opencode), else its Claude title; "" when nothing knows it. The recipe is checked first — a scan
    of the small files, no transcript is read on the common path."""
    if not sid:
        return ""
    try:
        rec = recipe.find_by_sid(sid) or {}
    except Exception:
        rec = {}
    if rec.get("name"):
        return str(rec["name"])
    for _harness, mod in _adapters():
        fn = getattr(mod, "role_of_session", None)
        if not fn:
            continue
        try:
            role = fn(sid) or ""
        except Exception:
            role = ""
        if role:
            return role
    try:
        return claude.session_title(sid) or ""
    except Exception:
        return ""


def of_sid(sid: str, cfg: Optional[dict] = None) -> Optional["Session"]:
    """The session running as `sid` (a `Session`), or None when nothing knows the id."""
    name = name_of_sid(sid, cfg)
    return Session(name, cfg) if name else None


def roles(harness: str, cfg: Optional[dict] = None) -> dict:
    """The wake-list roles of a non-Claude harness (`mcode`, `codex`, `opencode`): {name: entry}; {} for `claude`, an
    unknown harness or an unreadable list."""
    mod = dict(_adapters()).get(harness)
    if mod is None:
        return {}
    try:
        return mod.roles(cfg if cfg is not None else config.load()) or {}
    except Exception:
        return {}


def recipe_names() -> set:
    """Names that have a recipe (including copies never started): «поднять» works for them too."""
    try:
        from . import state
        d = state.data_dir("recipes")
        return {fn[:-5] for fn in os.listdir(d) if fn.endswith(".json") and RECIPE_NAME.match(fn[:-5])}
    except Exception:
        return set()


def ephemeral_names() -> set:
    """Names of one-shot sessions — recipe with `"ephemeral": true` (`aia up|tab open|bg --ephemeral`, review sessions,
    workers). The panel forgets them from the tree once stopped; recipe, transcript and usage stay."""
    try:
        from . import state
        d = state.data_dir("recipes")
        out = set()
        for fn in os.listdir(d):
            if not (fn.endswith(".json") and RECIPE_NAME.match(fn[:-5])):
                continue
            try:
                with open(os.path.join(d, fn), encoding="utf-8") as f:
                    r = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(r, dict) and r.get("ephemeral") is True:
                out.add(fn[:-5])
        return out
    except Exception:
        return set()


# the CLI's entry points for the session verbs — thin callers of the same domain ---------------------------------

def main(argv: list) -> int:
    """`aia session show|set|move|copy …`."""
    from . import session_edit
    return session_edit.main(argv)


def cli_up(argv: list) -> int:
    """`aia up …`."""
    from . import sessions
    return sessions.up(argv)


def cli_close(argv: list) -> int:
    """`aia close …`."""
    from . import sessions
    return sessions.close(argv)


def cli_restart(argv: list) -> int:
    """`aia restart ls|ask|answer|run …`."""
    from . import restart
    return restart.main(argv)


def cli_forget(argv: list) -> int:
    """`aia forget …`."""
    from . import cli_forget
    return cli_forget.main(argv)


# what the Claude Code hooks ask the domain to do on a session's own turn ----------------------------------------

def _old_sid_for_clear(sid: str) -> str:
    """The session id the recipe still names for this session (the conversation before /clear), or ""."""
    name = name_of_sid(sid) or ""
    if not name:
        try:
            from . import procs
            _, name = recipe.observed_ident(procs.claude_ancestor())
        except Exception:
            name = ""
    rec = recipe.read(name) if name else None
    old = (rec or {}).get("session_id") or ""
    return old if old and old != sid else ""


def on_start(cfg: dict, sid: str, source: str = "", env: Optional[dict] = None) -> bool:
    """SessionStart bookkeeping before the hook speaks: after `/clear` the previous conversation's home pin follows the
    new id; a launcher's `AIA_HOME_PIN` pins a home when none exists. Returns True when the home was pinned by the
    launcher (the hook says so). Never raises."""
    from . import home, state
    env = os.environ if env is None else env
    if source == "clear":
        try:
            old = _old_sid_for_clear(sid)
            if old:
                moved = home.rebind(cfg, old, sid)
                state.log("home", "clear %s -> %s: pin %s" % (old[:8], sid[:8], moved or "not moved"))
        except Exception as e:  # a hook must never break the session
            state.log("home", "clear rebind %s: %r" % (sid, e))
    if not home.home_of(cfg, sid) and env.get("AIA_HOME_PIN"):
        try:
            home.set_home(cfg, sid, env["AIA_HOME_PIN"])
            return bool(home.home_of(cfg, sid))
        except OSError as e:
            state.log("home", "launcher pin %s: %r" % (sid, e))
    return False


def record(cfg: dict, sid: str, cwd: str, pid, kind: str = "interactive", env: Optional[dict] = None,
           title: Optional[str] = None) -> str:
    """Record the recipe of the session running as `pid` (SessionStart hook). Returns the file, or ""."""
    return recipe.record(cfg, sid, cwd, pid, kind, env, title)


def refresh(cfg: dict, sid: str) -> bool:
    """Rewrite the recipe of the calling session from its own environment when it disagrees (UserPromptSubmit)."""
    return recipe.refresh(cfg, sid)


def fire_pending(sid: str) -> None:
    """Stop hook: execute this session's pending self-compaction and self-restart requests, if any."""
    from . import compact, restart
    compact.fire(sid)
    restart.fire_self(sid)


class Session:
    """One named session: its recipe, harness and live state, and the lifecycle operations over them."""

    def __init__(self, name: str, cfg: Optional[dict] = None):
        self.name = name
        self._cfg = cfg

    def config(self) -> dict:
        return self._cfg if self._cfg is not None else config.load()

    @property
    def recipe(self) -> dict:
        return recipe.read(self.name) or {}

    @property
    def harness(self) -> str:
        return harness(self.config(), self.name)

    @property
    def live(self) -> Optional[dict]:
        """The live row of the session: {"harness", "pid", "status", …}; None when it is not live."""
        cfg = self.config()
        rows = claude.by_name(self.name)
        if rows:
            row = rows[0]
            return {"harness": "claude", "pid": row.get("pid"), "status": row.get("status"),
                    "kind": row.get("kind"), "session_id": row.get("sessionId"), "row": row}
        h = live_harness(cfg, self.name)
        if not h:
            return None
        mod = dict(_adapters())[h]
        wins = mod.windows(cfg, self.name) or []
        pid = wins[0].get("pid") if wins and isinstance(wins[0], dict) else None
        return {"harness": h, "pid": pid, "status": None, "kind": "interactive", "session_id": None, "row": wins[0] if wins else {}}

    @property
    def exists(self) -> bool:
        return bool(self.recipe or self.harness)

    # configure / inspect ---------------------------------------------------------------------------------------------

    def show(self) -> dict:
        from . import session_edit
        return session_edit.show(self.name)

    def set(self, changes: dict, dry: bool = False) -> dict:
        from . import session_edit
        return session_edit.apply(self.name, changes, dry)

    def move(self, provider: str, model: Optional[str] = None, dry: bool = False) -> dict:
        """Move the session to another provider (alias or launcher): its transcript and sidecar follow now, the next
        start runs on the new launcher; `model` is set too (default: the provider's own default)."""
        return self.set({"provider": provider, "model": model or "default"}, dry)

    def copy(self, dst: str, dry: bool = False) -> dict:
        from . import session_edit
        return session_edit.copy(self.name, dst, dry)

    # lifecycle -------------------------------------------------------------------------------------------------------

    def up(self, argv: list) -> int:
        return cli_up(argv)

    def close(self, argv: list) -> int:
        return cli_close(argv)

    def restart(self, force: bool = False, wait: float = 0, then: str = "", model: str = "") -> int:
        from . import restart
        return restart.run(self.name, force, wait, then, model)

    def forget(self, dry: bool = False) -> int:
        from . import cli_forget
        return cli_forget.forget(cli_forget.db_path(), [self.name]) if not dry else 0
