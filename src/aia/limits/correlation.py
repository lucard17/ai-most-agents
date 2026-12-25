"""aia.limits — `aia limits correlate`: snapshots joined with tokens and money from the usage database."""

from __future__ import annotations

import bisect
import json
import os
import sqlite3
import time
from typing import Optional
from .base import _num
from .store import anchors, costs, history_path


PER_PER_MONTH = {"month": 1.0, "week": 365.25 / 7 / 12}   # how many whole windows fit in a month


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (vx * vy) ** 0.5


def _history_rows(path: str, since: float) -> list:
    rows = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(r, dict) or _num(r.get("at")) is None:
                    continue
                if r["at"] < since or not isinstance(r.get("w"), dict):
                    continue
                rows.append(r)
    except OSError:
        return []
    return rows


def correlate(cfg: dict, days: int = 14, now: Optional[float] = None, history: Optional[str] = None,
              db: Optional[str] = None) -> dict:
    """How much of a subscription's usage one percent of a limit window buys: from the snapshot where the window last
    changed to the snapshot where it rose again (with no reset between them — the percent did not fall and the reset
    time recorded in both, when present, is the same), against the tokens and the priced money of that subscription's
    events in the time in between; the tokens of the intervals where the whole percent had not ticked yet pile up to the
    next rise. Per alias and window: pairs,
    summed percent / tokens / USD, tokens and USD per 1% (`tokens_per_pct`, `usd_per_pct`), Pearson r between the
    percent step and the tokens (`r`) / the USD (`r_usd`), and the full-window estimate (per 1% x 100). A gap longer
    than 5 h is not used for the rolling 5h window. A subscription with no snapshots, or a missing database, gives an
    empty or partial answer, never an error."""
    now = time.time() if now is None else now
    since = now - days * 86400
    anch = anchors(cfg)
    cost_of = costs(cfg)
    hist = _history_rows(history or history_path(), since)
    out = {"days": days, "generated": int(now), "aliases": []}
    if not hist:
        return out
    by: dict = {}
    for r in hist:
        if isinstance(r.get("alias"), str):
            by.setdefault(r["alias"], []).append(r)
    con, pr, usage = None, None, None
    try:
        from .. import usage
        pr = usage.Pricing(cfg)
        dbp = db or usage.db_path()
        if os.path.exists(dbp):
            con = sqlite3.connect("file:%s?mode=ro" % dbp, uri=True, timeout=5)
    except Exception:
        con = None
    try:
        for alias in sorted(by):
            a0 = anch.get(alias, 0)
            snaps = sorted((r for r in by[alias] if r["at"] >= a0), key=lambda r: r["at"])
            if not snaps:
                continue
            ded = []
            for r in snaps:                 # two snapshots of one second: the last one counts
                if ded and int(ded[-1]["at"]) == int(r["at"]):
                    ded[-1] = r
                else:
                    ded.append(r)
            snaps = ded
            family = next((s.get("family") for s in reversed(snaps) if isinstance(s.get("family"), str)), alias)
            ts_list, p_tok, p_usd = [], [0], [0.0]
            if con is not None:
                try:
                    for ts, model, inp, o, cw1h, cw5m, cr in con.execute(
                            "SELECT ts,model,inp,out,cw1h,cw5m,cr FROM events "
                            "WHERE COALESCE(NULLIF(provider,''),?) = ? AND ts>=? ORDER BY ts",
                            (usage.UNKNOWN_PROVIDER, alias, max(since, a0))):
                        tok = (inp or 0) + (o or 0) + (cw1h or 0) + (cw5m or 0) + (cr or 0)
                        fk = pr.key(model)
                        usd = pr.cost(fk, inp or 0, o or 0, cr or 0, (cw1h or 0) + (cw5m or 0), ts) if fk else 0.0
                        ts_list.append(ts)
                        p_tok.append(p_tok[-1] + tok)
                        p_usd.append(p_usd[-1] + usd)
                except sqlite3.Error:
                    ts_list, p_tok, p_usd = [], [0], [0.0]

            def upto(t):
                i = bisect.bisect_left(ts_list, t)
                return p_tok[i], p_usd[i]

            keys = []
            for s in snaps:
                for k in s["w"]:
                    if k not in keys:
                        keys.append(k)
            all_tok = p_tok[-1]
            cm = cost_of.get(alias)
            has_month = "month" in keys
            win_rows = []
            for k in keys:
                pairs = 0
                dps, toks, usd = 0.0, 0, 0.0
                xs, yt, yu = [], [], []
                base = None       # the snapshot where the window last changed: its tokens are what the next rise cost
                for s in snaps:
                    if k not in s["w"] or _num(s["w"][k]) is None:
                        continue
                    p1 = _num(s["w"][k])
                    if base is None:
                        base = s
                        continue
                    p0 = _num(base["w"][k])
                    ra, rb = base.get("wr") or {}, s.get("wr") or {}
                    if p1 < p0 or (k in ra and k in rb and int(ra[k]) != int(rb[k])):
                        base = s          # the window reset: a new baseline, the tokens before it are not a rise
                        continue
                    gap = s["at"] - base["at"]
                    if gap <= 0:
                        continue
                    if k == "5h" and gap > 5 * 3600:
                        base = s          # an unobserved rollover of the rolling window
                        continue
                    if p1 == p0:
                        continue          # the percent has not ticked yet: keep the baseline, tokens pile up
                    dp = p1 - p0
                    t0, u0 = upto(base["at"])
                    t1, u1 = upto(s["at"])
                    pairs += 1
                    dps += dp
                    toks += t1 - t0
                    usd += u1 - u0
                    xs.append(dp)
                    yt.append(t1 - t0)
                    yu.append(u1 - u0)
                    base = s
                per_month = PER_PER_MONTH.get(k)
                full_usd = (usd / dps * 100) if dps > 0 else None
                monthly_usd = (full_usd * per_month) if (full_usd is not None and per_month) else None
                # a subscription with a monthly window is bounded by it: its weekly rate is not multiplied to a month
                vm_mult = per_month if (k == "month" or not has_month) else None
                win_rows.append({
                    "key": k, "pairs": pairs, "delta_pct": dps, "tokens": toks, "cost_usd": usd,
                    "tokens_per_pct": (toks / dps) if dps > 0 else None,
                    "usd_per_pct": (usd / dps) if dps > 0 else None,
                    "r": _pearson(xs, yt), "r_usd": _pearson(xs, yu),
                    "estimated_window_tokens": (toks / dps * 100) if dps > 0 else None,
                    "estimated_window_usd": full_usd,
                    "monthly_value_usd": monthly_usd,
                    "value_multiple": (full_usd * vm_mult / cm) if (full_usd is not None and vm_mult and cm) else None,
                    "share_of_alias_tokens": (toks / all_tok) if all_tok else None})
            last = snaps[-1]
            lw = []
            for k in keys:
                if k in last["w"]:
                    rv = (last.get("wr") or {}).get(k)
                    lw.append({"key": k, "used_percent": last["w"][k],
                               "resets_at": int(rv) if _num(rv) is not None else None})
            row_a = {"alias": alias, "family": family, "snapshots": len(snaps),
                     "from": int(snaps[0]["at"]), "to": int(last["at"]), "latest": lw, "windows": win_rows}
            if anch.get(alias) is not None:
                row_a["anchor"] = int(anch[alias])
            if cm:
                row_a["cost_usd_month"] = cm
            out["aliases"].append(row_a)
    finally:
        if con is not None:
            con.close()
    return out
