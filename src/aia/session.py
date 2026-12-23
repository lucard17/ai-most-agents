"""session — the one domain of a named session: who it is, which harness runs it, and its whole life.

Everything that creates, moves, restarts, configures, copies, closes or forgets a named session belongs here; the CLI
(`aia up|close|restart|forget|session …`), the hooks and the panel are thin callers. The implementations still live in
their modules (`sessions`, `tab`, `restart`, `session_edit`, `providers`/`session_move`, `cli_forget`); this module owns
the shared vocabulary — harness detection and the `Session` facade — so a new caller never repeats the four-way
`mcode.role` / `codex.role` / `opencode.role` / `claude.by_name` dance.

Harnesses: `claude` (interactive and background), `mcode`, `codex`, `opencode` (wake-list roles with their own adapter).
"""
from __future__ import annotations

from typing import Optional

from . import claude, config, providers, recipe

HARNESSES = ("claude", "mcode", "codex", "opencode")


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
        from . import sessions
        return sessions.up(argv)

    def close(self, argv: list) -> int:
        from . import sessions
        return sessions.close(argv)

    def restart(self, force: bool = False, wait: float = 0, then: str = "", model: str = "") -> int:
        from . import restart
        return restart.run(self.name, force, wait, then, model)

    def forget(self, dry: bool = False) -> int:
        from . import cli_forget
        return cli_forget.forget(cli_forget.db_path(), [self.name]) if not dry else 0
