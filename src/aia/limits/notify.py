"""aia.limits — threshold and reset notifications to the notify role's inbox."""

from __future__ import annotations

import json
import os
import time
from .. import deliver, locks, state
from .base import _limits_cfg, _num
from .render import text


NOTIFY_NAME = "limits-notify.json"
RESET_JITTER = 120       # seconds: a resets_at moving by no more than this is the same window (countdown rounding)


def notify_path() -> str:
    return os.path.join(state.data_dir(), NOTIFY_NAME)


def notify_role(cfg: dict) -> str:
    """The role whose ai-most inbox gets threshold / reset / limit-stop events; "" — no events."""
    v = _limits_cfg(cfg).get("notify_role")
    return v.strip() if isinstance(v, str) else ""


def notify_pcts(cfg: dict) -> list:
    """The upward thresholds of a window's used_percent (`limits.notify_pct`, default 90, 95, 100)."""
    raw = _limits_cfg(cfg).get("notify_pct")
    if raw is None:
        raw = [90, 95, 100]
    out = []
    for x in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and 0 < x <= 100:
            out.append(float(x))
    return sorted(set(out))


def notify_reset(cfg: dict) -> bool:
    return bool(_limits_cfg(cfg).get("notify_reset", True))


def notify_cooldown(cfg: dict) -> float:
    """Seconds before the same role's limit stop is reported to the notify role again."""
    v = _num(_limits_cfg(cfg).get("notify_cooldown", 600))
    return float(v) if v is not None and v >= 0 else 600.0


def _read_notify() -> dict:
    try:
        with open(notify_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write_notify(d: dict) -> None:
    try:
        locks.atomic_write(notify_path(), json.dumps(d, ensure_ascii=False))
    except OSError:
        pass


def _notify_alerts(cfg: dict, rows: list, now: float) -> None:
    """Threshold / reset events into `limits.notify_role`'s ai-most inbox; fired thresholds are kept per window and
    reset time, so one crossing is reported once and a failed send is retried at the next fresh poll."""
    role = notify_role(cfg)
    if not role:
        return
    pcts, reset_on = notify_pcts(cfg), notify_reset(cfg)
    st = _read_notify()
    new_st: dict = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        alias = str(row.get("alias") or "")
        if not alias:
            continue
        old = st.get(alias) if isinstance(st.get(alias), dict) else {}
        cur: dict = {}
        for w in row.get("windows") or []:
            if not isinstance(w, dict):
                continue
            key = str(w.get("key") or "")
            used = _num(w.get("used_percent"))
            if not key or used is None:
                continue
            reset = _num(w.get("resets_at"))
            cell = old.get(key) if isinstance(old.get(key), dict) else {}
            fired = sorted({float(x) for x in cell.get("fired") or []
                            if isinstance(x, (int, float)) and not isinstance(x, bool)})
            old_reset, was_used = _num(cell.get("resets_at")), _num(cell.get("used"))
            # a reset timestamp computed as now + remaining jitters by the poll's latency/rounding: a new window is
            # minutes or hours ahead of the old one, not seconds
            if reset is not None and old_reset is not None and abs(int(reset) - int(old_reset)) > RESET_JITTER:
                if fired and reset_on:
                    text = "%s: окно %s сброшено (было %.1f%%, стало %.1f%%)" % (
                        alias, key, was_used or 0.0, used)
                    ok = deliver.inbox_put(role, text, sender="aia-limits")
                    state.log("limits", ("notify %s: %s" if ok else "notify %s failed: %s") % (role, text))
                    if ok:
                        fired = []
                else:
                    fired = []
            crossed = [p for p in pcts if used >= p and p not in fired]
            if crossed:
                th = max(crossed)
                text = "%s: окно %s %.1f%% (порог %g%%)" % (alias, key, used, th)
                if used >= 100:
                    text += " — подписка исчерпана"
                if reset is not None:
                    text += ", сброс " + time.strftime("%d.%m %H:%M %Z", time.localtime(reset))
                ok = deliver.inbox_put(role, text, sender="aia-limits")
                state.log("limits", ("notify %s: %s" if ok else "notify %s failed: %s") % (role, text))
                if ok:
                    fired = sorted(set(fired) | {p for p in pcts if used >= p})
            cur[key] = {"resets_at": int(reset) if reset is not None else None,
                        "fired": fired, "used": round(used, 2)}
        # a failed poll (no windows) or a window missing from this poll keeps its previous cell: otherwise the next
        # good poll re-sends the thresholds already sent and a reset during the outage is not noticed
        for key, cell in old.items():
            if key not in cur and isinstance(cell, dict):
                cur[key] = cell
        if cur:
            new_st[alias] = cur
    _write_notify(new_st)
