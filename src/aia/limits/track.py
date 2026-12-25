"""aia.limits — per-subscription failure streak and last-ok tracking."""

from __future__ import annotations

from .. import state
from .render import _fmt_ts


def _track_state(row: dict, prior: dict, hist: dict, now: float, alert_after_n: int) -> None:
    """`last_ok` / `error_count` / `error_since` of one collect row from the previous cache row and the history;
    a failure is logged on its first poll, at the alert threshold, and a recovery after a failure."""
    a = row.get("alias")
    p = prior.get(a) or {}
    h = hist.get(a) or {}
    if row.get("status") == "ok":
        row["last_ok"] = int(now)
        if p.get("status") == "error":
            n = int(p.get("error_count") or 1)
            state.log("limits", "%s: ok after %d failed poll(s) (%s)" % (a, n, p.get("error") or "?"))
    elif row.get("status") == "error":
        if p:
            if p.get("status") == "error":
                n = int(p.get("error_count") or 1) + 1
                since = p.get("error_since") or int(now)
            else:
                n = 1
                since = int(now)
        else:
            n = int(h.get("errors") or 0) + 1
            since = (h.get("error_since") if h.get("errors") else None) or int(now)
        lo = (p.get("last_ok") if p.get("status") == "ok" else p.get("last_ok")) or \
             (p.get("fetched_at") if p.get("status") == "ok" else None) or h.get("last_ok")
        row["error_count"] = n
        row["error_since"] = int(since)
        if lo:
            row["last_ok"] = int(lo)
        if n == 1 or n == max(2, alert_after_n):
            state.log("limits", "%s: %s error %s x%d%s" % (
                a, row.get("source") or "", row.get("error") or "?", n,
                (" (last ok %s)" % _fmt_ts(lo, now)) if lo else ""))
