"""Per-session settings kept in the session's recipe: `settings` object there — thresholds (`tiers`), context `window`,
the `model` (a `--model` value), idle compaction ping (`ping`: mode, pct, tokens, lead, growth, period). Every key is
optional; absent — the role/config default. This is the one place that reads and validates the block; `recipe.record()` carries it over, `refresh()` keeps it.
"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import Optional, Tuple

from . import claude, locks, recipe

PING_MODES = ("off", "remind", "force")
PING_ACTIONS = ("compact", "clear")   # what the scheduled reset does: /compact (a summary) or /clear (a fresh conversation)
PING_RANGES = {"pct": (1, 100), "tokens": (0, 10_000_000), "lead": (0, 86400),
               "growth": (0, 10_000_000), "period": (0, 86400)}
PING_KEYS = ("mode", "pct", "tokens", "lead", "growth", "period")
MODEL = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._/~:@+\[\]-]{0,100}\Z")
MODEL_RULE = ("model: latin letters (any case), digits and . _ / ~ : @ + [ ] - , starting with a letter, digit or ~, "
              "at most 101 characters, no spaces")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def tiers_in(settings: Optional[dict]) -> Optional[Tuple[int, int, int]]:
    t = settings.get("tiers") if isinstance(settings, dict) else None
    if not isinstance(t, (list, tuple)) or len(t) != 3 or not all(_is_int(x) for x in t):
        return None
    a, r, c = t
    return (a, r, c) if 1 <= a <= r <= c <= 100 else None


def window_in(settings: Optional[dict]) -> Optional[int]:
    w = settings.get("window") if isinstance(settings, dict) else None
    return w if _is_int(w) and claude.WINDOW_MIN <= w <= claude.WINDOW_MAX else None


def model_in(settings: Optional[dict]) -> Optional[str]:
    m = settings.get("model") if isinstance(settings, dict) else None
    return m if isinstance(m, str) and MODEL.match(m) else None


def ping_in(settings: Optional[dict]) -> dict:
    p = settings.get("ping") if isinstance(settings, dict) else None
    if not isinstance(p, dict):
        return {}
    out = {}
    if p.get("mode") in PING_MODES:
        out["mode"] = p["mode"]
    if p.get("action") in PING_ACTIONS:
        out["action"] = p["action"]
    for k, (lo, hi) in PING_RANGES.items():
        v = p.get(k)
        if _is_int(v) and lo <= v <= hi:
            out[k] = v
    return out


def of(name: str) -> dict:
    """A copy of the recipe's `settings` ({} if none or no such recipe)."""
    rec = recipe.read(name or "")
    s = rec.get("settings") if rec else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


# Codex roles have no Claude recipe (a stale recipe of the same name from an older Claude incarnation is not theirs):
# their settings object lives in `{data}/codex-settings/<role>.json`, same keys and validation.
def _codex_role(name: str) -> bool:
    from . import codex, config as _config
    try:
        return bool(name) and codex.role(_config.load(), name) is not None
    except Exception:
        return False


def codex_path(name: str) -> str:
    from . import state
    return os.path.join(state.data_dir("codex-settings"), name + ".json")


def codex_of(name: str) -> dict:
    """A copy of a Codex role's `settings` object ({} if none or not a Codex role)."""
    if not _codex_role(name):
        return {}
    try:
        with open(codex_path(name), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    s = d.get("settings") if isinstance(d, dict) else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


def _codex_write(name: str, s: dict) -> None:
    p = codex_path(name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    locks.atomic_write(p, json.dumps({"name": name, "settings": s}, ensure_ascii=False))


def codex_set_values(name: str, items: dict) -> None:
    """Set or remove (None) several settings keys of a Codex role in ONE write (KeyError if not a Codex role)."""
    if not _codex_role(name):
        raise KeyError(name)
    with locks.held("settings-" + name, 5, "settings update of " + name):   # read-modify-write
        s = codex_of(name)
        for key, value in items.items():
            _apply(s, key, value)
        _codex_write(name, s)


def codex_set_value(name: str, key: str, value_or_none) -> None:
    codex_set_values(name, {key: value_or_none})


# OpenCode roles have no Claude recipe either: their settings object lives in `{data}/opencode-settings/<role>.json`.
def _opencode_role(name: str) -> bool:
    from . import opencode, config as _config
    try:
        return bool(name) and opencode.role(_config.load(), name) is not None
    except Exception:
        return False


def opencode_path(name: str) -> str:
    from . import state
    return os.path.join(state.data_dir("opencode-settings"), name + ".json")


def opencode_of(name: str) -> dict:
    """A copy of an OpenCode role's `settings` object ({} if none or not an OpenCode role)."""
    if not _opencode_role(name):
        return {}
    try:
        with open(opencode_path(name), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    s = d.get("settings") if isinstance(d, dict) else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


def _opencode_write(name: str, s: dict) -> None:
    p = opencode_path(name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    locks.atomic_write(p, json.dumps({"name": name, "settings": s}, ensure_ascii=False))


def opencode_set_values(name: str, items: dict) -> None:
    """Set or remove (None) several settings keys of an OpenCode role in ONE write (KeyError if not an OpenCode role)."""
    if not _opencode_role(name):
        raise KeyError(name)
    with locks.held("settings-" + name, 5, "settings update of " + name):   # read-modify-write
        s = opencode_of(name)
        for key, value in items.items():
            _apply(s, key, value)
        _opencode_write(name, s)


def opencode_set_value(name: str, key: str, value_or_none) -> None:
    opencode_set_values(name, {key: value_or_none})


def by_sid(sid: str) -> dict:
    """Settings of the recipe whose `session_id == sid` ({} if none)."""
    rec = recipe.find_by_sid(sid) if sid else None
    s = rec.get("settings") if rec else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


def tiers_of(name: str) -> Optional[Tuple[int, int, int]]:
    return tiers_in(of(name))


def window_of(name: str) -> Optional[int]:
    return window_in(of(name))


def ping_of(name: str) -> dict:
    return ping_in(of(name))


def model_of(name: str) -> Optional[str]:
    return model_in(of(name))


KEYS = ("tiers", "window", "model", "ping.mode", "ping.action") + tuple("ping." + k for k in PING_RANGES)


def _apply(s: dict, key: str, value_or_none) -> None:
    """Put one validated key into the settings dict `s` (None removes it). ValueError on an unknown key or bad value."""
    if key == "model":
        if value_or_none is None:
            s.pop("model", None)
        elif isinstance(value_or_none, str) and MODEL.match(value_or_none):
            s["model"] = value_or_none
        else:
            raise ValueError(MODEL_RULE)
    elif key == "tiers":
        if value_or_none is None:
            s.pop("tiers", None)
        else:
            t = tiers_in({"tiers": value_or_none})
            if not t:
                raise ValueError("tiers are three percentages from 1 to 100, rising (advice <= require <= autocompact)")
            s["tiers"] = list(t)
    elif key == "window":
        if value_or_none is None:
            s.pop("window", None)
        else:
            w = window_in({"window": value_or_none})
            if not w:
                raise ValueError("window is a number of tokens from %d to %d" % (claude.WINDOW_MIN, claude.WINDOW_MAX))
            s["window"] = w
    elif key.startswith("ping."):
        sub = key[len("ping."):]
        p = s.get("ping")
        p = dict(p) if isinstance(p, dict) else {}
        if sub == "mode":
            if value_or_none is None:
                p.pop("mode", None)
            elif isinstance(value_or_none, str) and value_or_none in PING_MODES:
                p["mode"] = value_or_none
            else:
                raise ValueError("ping mode is off, remind or force")
        elif sub == "action":
            if value_or_none is None:
                p.pop("action", None)
            elif isinstance(value_or_none, str) and value_or_none in PING_ACTIONS:
                p["action"] = value_or_none
            else:
                raise ValueError("ping action is compact or clear")
        elif sub in PING_RANGES:
            lo, hi = PING_RANGES[sub]
            if value_or_none is None:
                p.pop(sub, None)
            elif _is_int(value_or_none) and lo <= value_or_none <= hi:
                p[sub] = value_or_none
            else:
                raise ValueError("ping %s is a whole number from %d to %d" % (sub, lo, hi))
        else:
            raise ValueError("unknown setting %r" % key)
        if p:
            s["ping"] = p
        else:
            s.pop("ping", None)
    else:
        raise ValueError("unknown setting %r" % key)


def check(key: str, value_or_none):
    """Validate one key without writing: the value as it would be stored (None — cleared). ValueError otherwise."""
    s: dict = {}
    _apply(s, key, value_or_none)
    if value_or_none is None:
        return None
    if key.startswith("ping."):
        return s["ping"][key[len("ping."):]]
    return s[key]


def set_values(name: str, items: dict) -> None:
    """Set or remove (None) several keys in ONE write; nothing is written when one of them is bad (ValueError).
    KeyError when the recipe does not exist."""
    with locks.held("recipe-" + (name or ""), 5, "settings update of %s" % name):   # read-modify-write of the recipe
        rec = recipe.read(name or "")
        if not rec:
            raise KeyError(name)
        old = rec.get("settings")
        s = copy.deepcopy(old) if isinstance(old, dict) else {}
        for key, value in items.items():
            _apply(s, key, value)
        if "model" in items:
            # remember the model the editor put on the session, also after it is cleared (see restart.return_command)
            recipe.set_settings(name, s, applied_model=s.get("model") or model_in(old))
        else:
            recipe.set_settings(name, s)


def set_value(name: str, key: str, value_or_none) -> None:
    """Set or remove (None) one key: `tiers`, `window`, `model`, `ping.mode` or `ping.<pct|tokens|lead|growth|period>`.
    ValueError with a human message on an unknown key or a bad value; KeyError when the recipe does not exist."""
    set_values(name, {key: value_or_none})
