"""wakelist — the ai-most wake list, parsed in ONE place.

The wake list (TOML, `[[entry]]` tables with `name`, `adapter`, `args`, `relaunch`, …) registers the roles of every
harness: no `adapter` (or `claude`) is a Claude role, `mcode|codex|opencode|pi` pick their harness. Adapters, sleep and the
session domain read it only through here.

Path rule (the one rule; the three config keys exist so each harness can point to its own file, normally they are the
same file): the list of harness `H` is `$AIA_<H>_WAKE_LIST`, else config `<h>.wake_list`, else the default
`~/.config/aimost/wake.list`. `entries(cfg, harness)` reads exactly that file; `entries(cfg)` (no harness — the whole
registry, e.g. Claude roles' `relaunch`) reads every distinct file of the four keys (`$AIA_WAKE_LIST` / config
`wake_list` first, then mcode, codex, opencode), so a Claude role is found whichever file lists it. A missing or broken
file is an empty list, never an error; the first entry of a name wins.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional

from . import config

DEFAULT_PATH = "~/.config/aimost/wake.list"
HARNESSES = ("mcode", "codex", "opencode", "pi")   # the harnesses with their own wake-list key


@dataclass
class Entry:
    name: str
    adapter: str = "claude"        # "claude" when the entry has no adapter
    args: List[str] = field(default_factory=list)
    relaunch: str = ""
    path: str = ""                 # the file it came from
    raw: dict = field(default_factory=dict)

    @property
    def harness(self) -> str:
        return self.adapter or "claude"


def path(cfg: Optional[dict] = None, harness: Optional[str] = None) -> str:
    """The wake-list file of `harness` (mcode|codex|opencode); with no harness — the shared one (`$AIA_WAKE_LIST`, config
    `wake_list`, else the default)."""
    c = cfg if cfg is not None else config.load()
    key = harness or ""
    env = os.environ.get("AIA_%s_WAKE_LIST" % key.upper() if key else "AIA_WAKE_LIST")
    if env:
        return os.path.expanduser(env)
    section = (c.get(key) or {}) if key else c
    raw = str(section.get("wake_list") or DEFAULT_PATH) if isinstance(section, dict) else DEFAULT_PATH
    return config.expand(raw, c.get("_root") or os.getcwd())


def paths(cfg: Optional[dict] = None) -> List[str]:
    """Every distinct wake-list file of the registry, in the order of the path rule."""
    c = cfg if cfg is not None else config.load()
    out: List[str] = []
    shared = os.environ.get("AIA_WAKE_LIST") or c.get("wake_list")
    for p in ([path(c)] if shared else []) + [path(c, h) for h in HARNESSES]:
        if p not in out:
            out.append(p)
    return out


def read(file: str) -> List[Entry]:
    """The entries of one wake-list file ([] — missing, unreadable or not TOML)."""
    try:
        import tomllib
        with open(file, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError, ImportError):
        return []
    items = data.get("entry") if isinstance(data, dict) else None
    out: List[Entry] = []
    for e in items if isinstance(items, list) else []:
        if not isinstance(e, dict) or not isinstance(e.get("name"), str):
            continue
        a = e.get("args")
        args = [str(x) for x in a if isinstance(x, (str, int, float))] if isinstance(a, list) else []
        out.append(Entry(name=e["name"], adapter=str(e.get("adapter") or "claude"), args=args,
                         relaunch=str(e.get("relaunch") or ""), path=file, raw=e))
    return out


def entries(cfg: Optional[dict] = None, harness: Optional[str] = None) -> List[Entry]:
    """All entries — of the file of `harness`, or (no harness) of the whole registry. Not filtered by adapter."""
    files = [path(cfg, harness)] if harness else paths(cfg)
    return [e for f in files for e in read(f)]


def by_name(cfg: Optional[dict] = None, harness: Optional[str] = None) -> dict:
    """{name: Entry}, the first entry of a name wins."""
    out: dict = {}
    for e in entries(cfg, harness):
        out.setdefault(e.name, e)
    return out
