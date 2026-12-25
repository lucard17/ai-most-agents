"""aia.limits — collect: lock, cache, polling of the adapters."""

from __future__ import annotations

import time
from typing import Optional
from .. import locks, state
from .adapters import ADAPTERS
from .base import _fail
from .notify import _notify_alerts
from .store import _anchor_ts, _append_history, _cost_month, _history_status, _read_cache, _write_cache, alert_after, history_days, max_age
from .subs import subscriptions
from .track import _track_state


def _finish(sub: dict, part: dict, now: float) -> dict:
    row = {"alias": sub["alias"], "family": sub["family"], "launcher": sub["launcher"],
           "source": part.get("source", ""), "status": part.get("status", "ok"), "error": part.get("error", "") or "",
           "at": int(part.get("at", now)), "fetched_at": int(now),
           "windows": part.get("windows") or [], "balances": part.get("balances") or [],
           "notes": part.get("notes") or []}
    opts = sub.get("options") if isinstance(sub.get("options"), dict) else {}
    an = _anchor_ts(opts.get("anchor"))
    if an is not None:
        row["anchor"] = an
    cm = _cost_month(opts.get("cost_usd_month"))
    if cm is not None:
        row["cost_usd_month"] = cm
    for k in ("spend", "capacity", "stale"):
        if k in part:
            row[k] = part[k]
    return row


COLLECT_WAIT = 5.0      # seconds a poll waits for another poll (limits lock) before it takes the cache


def collect(cfg: dict, refresh: bool = False, now: Optional[float] = None) -> list:
    """The rows of all subscriptions; a result younger than limits.max_age and for the same aliases comes from the
    cache. One adapter's failure is its row's error, never the others'. A failed row carries `error_count` (consecutive
    failed polls), `error_since` and `last_ok` (the last successful poll of that subscription); a successful row carries
    `last_ok`."""
    now = time.time() if now is None else now
    subs = subscriptions(cfg)
    keys = [(s["alias"], s["family"], s["launcher"]) for s in subs]
    def fresh(cache, since=None):
        if cache is None:
            return None
        rows = cache["subscriptions"]
        if [(r.get("alias"), r.get("family"), r.get("launcher")) for r in rows if isinstance(r, dict)] != keys:
            return None
        if since is not None and cache["at"] >= int(since):      # polled by another process while this one waited
            return rows
        return rows if not refresh and now - cache["at"] <= max_age(cfg) else None

    hit = fresh(_read_cache())
    if hit is not None:
        return hit
    t0 = time.time()
    try:
        with locks.held("limits", wait=COLLECT_WAIT, what="limits poll"):
            prev_cache = _read_cache()
            hit = fresh(prev_cache, t0)
            if hit is not None:
                return hit
            return _poll(cfg, subs, now, prev_cache)
    except locks.Busy as e:      # another process is polling: its result is the cache, never a second poll
        state.log("limits", "poll skipped: %s" % e)
        cur = _read_cache()
        return cur["subscriptions"] if cur is not None else []


def _poll(cfg: dict, subs: list, now: float, prev_cache) -> list:
    rows = []
    for sub in subs:
        fn = ADAPTERS.get(sub["family"])
        if fn is None:
            part = _fail("", "unknown family %r" % sub["family"])
        else:
            try:
                part = fn(cfg, sub, now)
            except Exception as e:      # an adapter's surprise never hides the other subscriptions
                part = _fail("", "adapter failed: " + type(e).__name__)
        rows.append(_finish(sub, part, now))
    prior = {r["alias"]: r for r in (prev_cache or {}).get("subscriptions", []) if isinstance(r, dict) and r.get("alias")}
    hist = _history_status()
    after = alert_after(cfg)
    for row in rows:
        _track_state(row, prior, hist, now, after)
    _write_cache(rows, now)
    _append_history(rows, now, history_days(cfg))
    try:
        _notify_alerts(cfg, rows, now)
    except Exception as e:      # an alert must never break the poll
        state.log("limits", "notify error: %r" % (e,))
    return rows
