"""Per-session settings kept in the session's recipe: `settings` object there — thresholds (`tiers`), context `window`,
idle compaction ping (`ping`: mode, pct, tokens, lead, growth, period). Every key is optional; absent — the role/config
default. This is the one place that reads and validates the block; `recipe.record()` carries it over, `refresh()` keeps it.
"""

from __future__ import annotations

import copy
from typing import Optional, Tuple

from . import claude, recipe

PING_MODES = ("off", "remind", "force")
PING_RANGES = {"pct": (1, 100), "tokens": (0, 10_000_000), "lead": (0, 86400),
               "growth": (0, 10_000_000), "period": (0, 86400)}
PING_KEYS = ("mode", "pct", "tokens", "lead", "growth", "period")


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


def ping_in(settings: Optional[dict]) -> dict:
    p = settings.get("ping") if isinstance(settings, dict) else None
    if not isinstance(p, dict):
        return {}
    out = {}
    if p.get("mode") in PING_MODES:
        out["mode"] = p["mode"]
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


def set_value(name: str, key: str, value_or_none) -> None:
    """Set or remove (None) one key: `tiers`, `window`, `ping.mode` or `ping.<pct|tokens|lead|growth|period>`.
    ValueError with a human message on an unknown key or a bad value; KeyError when the recipe does not exist."""
    rec = recipe.read(name or "")
    if not rec:
        raise KeyError(name)
    old = rec.get("settings")
    s = copy.deepcopy(old) if isinstance(old, dict) else {}
    if key == "tiers":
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
    recipe.set_settings(name, s)
