"""aia.limits — small helpers shared by the limits modules: number/time parsing, config sections, row constructors."""

from __future__ import annotations

import datetime
import os
from typing import Optional


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str) and v.strip():
        try:
            f = float(v)
        except ValueError:
            return None
    else:
        return None
    return f if f == f and abs(f) != float("inf") else None


def _iso_ts(v) -> Optional[int]:
    if not isinstance(v, str) or not v:
        return None
    try:
        return int(datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _iso_float(v) -> Optional[float]:
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _ms_reset(now: float, v) -> Optional[int]:
    x = _num(v)
    return int(now + x / 1000.0) if x is not None and x > 0 else None


def _used_from_remaining(v) -> Optional[float]:
    x = _num(v)
    return round(max(0.0, min(100.0, 100.0 - x)), 1) if x is not None else None


def _limits_cfg(cfg: dict) -> dict:
    lim = cfg.get("limits") if isinstance(cfg, dict) else None
    return lim if isinstance(lim, dict) else {}


def _opts(cfg: dict, family: str) -> dict:
    v = _limits_cfg(cfg).get(family)
    return v if isinstance(v, dict) else {}


def _aia_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ok(source: str, **kw) -> dict:
    out = {"source": source, "status": "ok", "error": "", "windows": [], "balances": [], "notes": []}
    out.update(kw)
    return out


def _fail(source: str, error: str, **kw) -> dict:
    out = {"source": source, "status": "error", "error": error, "windows": [], "balances": [], "notes": []}
    out.update(kw)
    return out
