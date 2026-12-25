"""aia.limits — text output of the limits table and of the correlation report."""

from __future__ import annotations

import datetime
import time
from typing import Optional


def _pct(v) -> str:
    f = float(v)
    return "%d" % f if f.is_integer() else "%.1f" % f


def _money(v) -> str:
    a = abs(float(v))
    return ("%.2f" if a >= 0.01 else "%.4f" if a >= 0.0001 else "%.6f") % float(v)


def _fmt_ts(ts, now: float) -> str:
    try:
        t = datetime.datetime.fromtimestamp(ts)
        n = datetime.datetime.fromtimestamp(now)
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"
    return t.strftime("%H:%M") if t.date() == n.date() else t.strftime("%d.%m %H:%M")


def _fmt_spend(s: dict) -> str:
    t = s.get("today") if isinstance(s.get("today"), dict) else {}
    m = s.get("month") if isinstance(s.get("month"), dict) else {}
    return "%s %s today (%s req), %s month (%s req)" % (
        s.get("currency", "?"), _money(t.get("amount", 0)), t.get("requests", 0),
        _money(m.get("amount", 0)), m.get("requests", 0))


def text(rows: list, now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    w = max([len(r["alias"]) for r in rows] + [len("subscription")])
    out = ["%-*s %-9s %s" % (w, "subscription", "family", "limits")]
    for r in rows:
        parts = []
        if r["status"] == "error":
            e = "error: " + (r.get("error") or "?")
            if (r.get("error_count") or 0) > 1:
                e += " x%d" % r["error_count"]
            if r.get("last_ok"):
                e += " (last ok %s)" % _fmt_ts(r["last_ok"], now)
            parts.append(e)
        else:
            for win in r.get("windows") or []:
                s = "%s %s%%" % (win["key"], _pct(win["used_percent"]))
                if win.get("resets_at"):
                    s += " (reset %s)" % _fmt_ts(win["resets_at"], now)
                parts.append(s)
            for b in r.get("balances") or []:
                parts.append("%s %s" % (b.get("currency", "?"), _money(b.get("amount", 0))))
            cap = r.get("capacity")
            if isinstance(cap, dict):
                parts.append("slots %s/%s used" % (cap.get("used", 0), cap.get("total", 0)))
            if isinstance(r.get("spend"), dict):
                parts.append(_fmt_spend(r["spend"]))
            parts += list(r.get("notes") or [])
            if not parts:
                parts.append(r["status"])
        out.append("%-*s %-9s %s" % (w, r["alias"], r["family"], "  ".join(parts)))
    return "\n".join(out)


def _correlate_text(rep: dict) -> str:
    lines = ["limit percent against usage, last %d days: pairs = a run from the snapshot where the window last changed"
             " to the snapshot where it rose (no reset between them); tokens/USD = the subscription's answers in between;"
             " per 1%% of the window" % rep["days"]]
    if not rep["aliases"]:
        return "\n".join(lines + ["", "no snapshots yet — history fills as `aia limits` is polled"])
    w = max([len(a["alias"]) for a in rep["aliases"]] + [7])
    lines += ["", "%-*s %-5s %5s %7s %12s %11s %9s %9s %7s %7s" % (
        w, "alias", "window", "pairs", "% sum", "tokens", "tokens/1%", "USD", "USD/1%", "r", "r_usd")]
    for a in rep["aliases"]:
        for r in a["windows"]:
            def f(v, fmt):
                return (fmt % v) if v is not None else "-"
            lines.append("%-*s %-5s %5d %7.1f %12d %11s %9s %9s %7s %7s" % (
                w, a["alias"][:w], r["key"], r["pairs"], r["delta_pct"], r["tokens"],
                f(r["tokens_per_pct"], "%.0f"), f(r["cost_usd"], "%.4f"), f(r["usd_per_pct"], "%.5f"),
                f(r["r"], "%.2f"), f(r["r_usd"], "%.2f")))
    for a in rep["aliases"]:
        vs = [(r["key"], r["value_multiple"]) for r in a["windows"] if r.get("value_multiple") is not None]
        if vs and a.get("cost_usd_month"):
            lines.append("%s: subscription $%g/month; value for the price: %s" % (
                a["alias"], a["cost_usd_month"], ", ".join("%s %.1fx" % kv for kv in vs)))
    return "\n".join(lines)
