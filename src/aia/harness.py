"""harness — the adapter table: one class per harness, one registry, one place deciding who runs a name.

`Harness` is the base: every operation defaults to "unsupported" (a clear `Result` or an empty value, never an
AttributeError), a subclass overrides what its harness can do and lists it in `caps`. Callers ask `h.caps` /
`h.supports(cap)` instead of `if harness in ("codex", "opencode")`. The subclasses delegate to the adapter modules
(`mcode`, `codex`, `opencode`, `claude`): the logic is not here yet, the table is.

`of(cfg, name)` is the ONLY place that decides precedence for a named session: the live process first (a live Claude row,
then a live tmux window of mcode, codex, opencode), then the wake-list role (mcode, codex, opencode); a name nobody
knows is Claude's (recipes). Claude wins ties: a live Claude row beats a wake-list role of the same name, and a
Claude recipe never shadows a wake-list role that is not live as Claude. `find` is the same without the Claude default.

Capabilities (`caps`): settings (per-session settings store), idle (idle compaction rows), hooks (the harness's own
hooks installed), stats (context/usage read from its transcripts), archive (transcript archive), then (`--then` on
restart), api-sleep (sleep falls back to the HTTP API), sleep (the night `/sleep`), compact (self-compact typed or sent
by the engine; without it the engine prints manual lines). How to add one — `docs/adding-a-harness.md`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from . import claude, wakelist


@dataclass(frozen=True)
class Result:
    ok: bool
    text: str = ""
    supported: bool = True

    def __bool__(self) -> bool:
        return self.ok


def unsupported(harness: str, op: str) -> Result:
    return Result(False, "%s: '%s' is not supported by this harness" % (harness, op), supported=False)


class Harness:
    """Base: nothing is supported. Subclasses set `name`, `caps` and override the operations they have."""
    name = ""
    caps: frozenset = frozenset()

    def supports(self, cap: str) -> bool:
        return cap in self.caps

    # identity and registry
    def roles(self, cfg: Optional[dict] = None) -> dict:
        return {}

    def role(self, cfg: Optional[dict], name: str) -> Optional[dict]:
        return self.roles(cfg).get(name)

    def session_id(self, cfg: Optional[dict], name: str) -> Optional[str]:
        return None

    def role_of_session(self, cfg: Optional[dict], sid: str) -> str:
        return ""

    def calling_role(self, cfg: Optional[dict] = None) -> str:
        return ""

    # process
    def launch_argv(self, cfg: Optional[dict], name: str, model: str = "", extra=()) -> list:
        return []

    def windows(self, cfg: dict, name: str) -> List[dict]:
        return []

    def open_tab(self, cfg: dict, name: str, argv: List[str], wd: str) -> Tuple[Optional[str], str]:
        return unsupported(self.name, "open_tab").text, ""

    def wait_live(self, cfg: dict, name: str, timeout: float) -> Optional[str]:
        return unsupported(self.name, "wait_live").text

    def status(self, cfg: Optional[dict], name: str) -> Tuple[str, str]:
        return "unknown", "%s: status is not supported by this harness" % self.name

    def session_info(self, cfg: Optional[dict], name: str) -> dict:
        return {}

    # actions the engine does not (yet) do through the table
    def compact(self, cfg: dict, role: str, focus: str, wake: bool = True) -> Result:
        return unsupported(self.name, "compact")

    def nudge(self, cfg: dict, role: str, text: str) -> Result:
        return unsupported(self.name, "nudge")

    def sleep_relaunch(self, cfg: dict, role: str, sid: str) -> Result:
        return unsupported(self.name, "sleep_relaunch")


class Claude(Harness):
    name = "claude"
    caps = frozenset({"settings", "idle", "hooks", "stats", "archive", "sleep", "compact"})

    def roles(self, cfg=None):
        return {e.name: {"args": e.args, "relaunch": e.relaunch}
                for e in wakelist.entries(cfg) if e.adapter == "claude"}

    def windows(self, cfg, name):
        return list(claude.by_name(name))

    def status(self, cfg, name):
        rows = claude.by_name(name)
        if not rows:
            return "unknown", "claude: no live session named %s" % name
        row = rows[0]
        return ("idle", "idle") if claude.is_idle(row) else ("busy", claude.busy_why(row))


class _Adapter(Harness):
    """A harness whose adapter module has the standard wake-list/session-map/tmux functions."""
    module_name = ""

    @property
    def mod(self):
        from importlib import import_module
        return import_module("aia." + self.module_name)

    def roles(self, cfg=None):
        return self.mod.roles(cfg)

    def role(self, cfg, name):
        return self.mod.role(cfg, name)

    def session_id(self, cfg, name):
        return self.mod.session_id(name)

    def role_of_session(self, cfg, sid):
        return self.mod.role_of_session(sid)

    def calling_role(self, cfg=None):
        return self.mod.calling_role(cfg)

    def windows(self, cfg, name):
        return self.mod.windows(cfg, name)

    def open_tab(self, cfg, name, argv, wd):
        return self.mod.open_tab(cfg, name, argv, wd)

    def wait_live(self, cfg, name, timeout):
        return self.mod.wait_live(cfg, name, timeout)


class Mcode(_Adapter):
    name = "mcode"
    module_name = "mcode"
    caps = frozenset({"sleep"})

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, model=model, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(name)


class Codex(_Adapter):
    name = "codex"
    module_name = "codex"
    caps = frozenset({"settings", "idle", "hooks", "stats", "then", "sleep", "compact"})

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, model=model, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(name)

    def session_info(self, cfg, name):
        return self.mod.session_info(name)


class Opencode(_Adapter):
    name = "opencode"
    module_name = "opencode"
    caps = frozenset({"settings", "idle", "stats", "sleep", "api-sleep", "compact"})

    def launch_argv(self, cfg, name, model="", extra=()):
        return self.mod.launch_argv(cfg, name, extra=extra)

    def status(self, cfg, name):
        return self.mod.status(cfg, name)


REGISTRY = {h.name: h for h in (Claude(), Mcode(), Codex(), Opencode())}
ADAPTERS = ("mcode", "codex", "opencode")        # the non-Claude harnesses, in the order ties between them break


def get(name: str) -> Harness:
    """The harness called `name` (a `Harness` that supports nothing for an unknown name)."""
    return REGISTRY.get(name) or Harness()


def live(cfg: dict, name: str) -> str:
    """The harness of the LIVE process named `name`: claude|mcode|codex|opencode, "" when nothing live carries it."""
    if claude.by_name(name):
        return "claude"
    for h in ADAPTERS:
        try:
            if REGISTRY[h].windows(cfg, name):
                return h
        except Exception:
            continue
    return ""


def role(cfg: dict, name: str) -> str:
    """The non-Claude harness whose wake-list entry is `name`, "" when none (a broken list hides no other harness)."""
    for h in ADAPTERS:
        try:
            if REGISTRY[h].role(cfg, name) is not None:
                return h
        except Exception:
            continue
    return ""


def find(cfg: dict, name: str) -> str:
    """Live first, then the wake-list role, else "" (an unknown name)."""
    return live(cfg, name) or role(cfg, name)


def of(cfg: dict, name: str) -> Harness:
    """The harness running (or owning) the session `name` — the only precedence rule (see the module doc); an unknown
    name is Claude's."""
    return REGISTRY[find(cfg, name) or "claude"]
