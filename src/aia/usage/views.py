"""The numbers: report, models, providers, one provider, compare, one role page."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
import statistics

from .. import config
from .. import state
from collections import Counter
from collections import defaultdict
from .attribution import UNKNOWN_PROVIDER
from .common import COLD_KINDS, DAY, HOUR, SIX_HOURS, UNNAMED, WAKE, tz_label
from .pricing import Pricing, weighted, weights


def cold_kind(gap):
    """None when the cache was not cold: no idle gap of an hour, and not the first answer of a session."""
    if gap is None:
        return "new-session"
    if gap >= DAY:
        return ">=24h"
    if gap >= SIX_HOURS:
        return "6-24h"
    if gap >= HOUR:
        return "1-6h"
    return None


def _new_role() -> dict:
    return {"sessions": set(), "requests": 0, "tok": Counter(), "eq": 0.0, "side_eq": 0.0, "wakes": 0, "wakes_1h": 0,
            "wakes_6h": 0, "gaps": [], "causes": Counter(), "cold": {k: [0, 0, 0.0] for k in COLD_KINDS},
            "heat": [0] * 168, "cost": None, "side_cost": None, "by_prov": {},
            "peak_req": 0, "off_req": 0, "peak_sub": 0, "off_sub": 0,
            "peak_eq": 0.0, "off_eq": 0.0, "peak_eq_sub": 0.0, "off_eq_sub": 0.0}


def _new_prov() -> dict:
    return {"family": UNKNOWN_PROVIDER, "requests": 0, "subagent_requests": 0, "tokens": [0] * 5,
            "sub_tokens": [0] * 5, "eq": 0.0, "eq_subagents": 0.0, "cost": None,
            "peak_req": 0, "off_req": 0, "peak_sub": 0, "off_sub": 0,
            "peak_eq": 0.0, "off_eq": 0.0, "peak_eq_sub": 0.0, "off_eq_sub": 0.0}


WINDOW_SECS = {"5h": 5 * HOUR, "week": 7 * DAY, "month": 30 * DAY}


def _window_secs(key):
    """Length of a limit window key in seconds (5h, week, month, <N>m), None for an unknown key."""
    if key in WINDOW_SECS:
        return WINDOW_SECS[key]
    m = re.fullmatch(r"(\d+)m", str(key or ""))
    return int(m.group(1)) * 60 if m else None


def limit_shares(con: sqlite3.Connection, now: float, days: int = 14, cfg: dict | None = None,
                 history: str | None = None) -> dict:
    """How much of each subscription's limit window its roles have spent: {alias: {window: {...}}}.

    From the newest limits-history snapshot of the alias (within `days`, not before the alias anchor) and each window
    (5h, week, month, <N>m) whose reset time is still ahead: the window covers `resets_at - window length` .. `now`;
    its `used_percent` is split among the roles by their tokens (input+output+cache write+read, sub-agents included) on
    that subscription inside the window: `pct = used_percent * role_tokens / alias_tokens`. `tokens_per_pct` is the
    same window's tokens per one percent (role tokens / tokens_per_pct = the same share). A window whose reset has
    passed, has no reset time or no tokens in the window is skipped. No history or a bad database -> {}; never raises."""
    from .. import limits
    cfg = config.load() if cfg is None else cfg
    try:
        rows = limits._history_rows(history or limits.history_path(), now - days * DAY)
    except Exception:
        return {}
    if not rows:
        return {}
    try:
        anch = limits.anchors(cfg)
    except Exception:
        anch = {}
    role_of = {sid: atitle or title or UNNAMED for sid, title, atitle in
               con.execute("SELECT sid,title,atitle FROM files WHERE side=0")}
    by: dict = {}
    for r in rows:
        if isinstance(r.get("alias"), str):
            by.setdefault(r["alias"], []).append(r)
    out: dict = {}
    for alias, snaps in sorted(by.items()):
        a0 = anch.get(alias, 0)
        snaps = [r for r in snaps if r["at"] >= a0]
        if not snaps:
            continue
        last = max(snaps, key=lambda r: r["at"])
        w = last.get("w") if isinstance(last.get("w"), dict) else {}
        wr = last.get("wr") if isinstance(last.get("wr"), dict) else {}
        wins: dict = {}
        for key, used in w.items():
            secs = _window_secs(key)
            usedv = limits._num(used)
            reset = limits._num(wr.get(key))
            if not secs or usedv is None or reset is None or reset <= now:
                continue
            start = max(reset - secs, a0)
            if start >= now:
                continue
            per: dict = {}
            total = 0
            for sid, inp, o, cw1h, cw5m, cr in con.execute(
                    "SELECT sid,inp,out,cw1h,cw5m,cr FROM events "
                    "WHERE COALESCE(NULLIF(provider,''),?) = ? AND ts >= ? AND ts <= ?",
                    (UNKNOWN_PROVIDER, alias, start, now)):
                tok = (inp or 0) + (o or 0) + (cw1h or 0) + (cw5m or 0) + (cr or 0)
                if tok <= 0:
                    continue
                total += tok
                role = role_of.get(sid) or UNNAMED
                per[role] = per.get(role, 0) + tok
            if total <= 0:
                continue
            wins[key] = {
                "used_percent": usedv, "resets_at": int(reset), "from": int(start), "tokens": total,
                "tokens_per_pct": (total / usedv) if usedv > 0 else None,
                "roles": {role: {"tokens": t, "pct": usedv * t / total} for role, t in sorted(per.items())},
            }
        if wins:
            out[alias] = wins
    return out


def compute(con: sqlite3.Connection, days: int, tz=None, tz_spec: str | None = None, now: float | None = None,
            w: dict | None = None, pr: Pricing | None = None, cfg: dict | None = None,
            history: str | None = None) -> dict:
    now = state.now() if now is None else now
    pr = pr or Pricing(cfg)
    base = w = w or weights()
    since = now - days * DAY
    try:
        shares = limit_shares(con, now, days, cfg, history)
    except Exception:
        shares = {}
    role_of = {}
    for sid, title, atitle in con.execute("SELECT sid,title,atitle FROM files WHERE side=0"):
        role_of[sid] = atitle or title or UNNAMED
    roles = defaultdict(_new_role)
    for sid, side, t, gap, waker, inp, out, cw1h, cw5m, cr, model, provider, family in con.execute(
            "SELECT sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family FROM events WHERE ts>=? ORDER BY ts",
            (since,)):
        a = roles[role_of.get(sid) or UNNAMED]
        key = pr.key(model)
        w = pr.weights(key, base)
        eq = weighted(inp, out, cw1h, cw5m, cr, w)
        usd = pr.cost(key, inp or 0, out or 0, cr or 0, (cw1h or 0) + (cw5m or 0), t) if key else None
        pv = a["by_prov"].setdefault(provider or UNKNOWN_PROVIDER, _new_prov())
        if family and pv["family"] == UNKNOWN_PROVIDER:
            pv["family"] = family
        is_peak = pr.peak(t)
        pk = "peak" if is_peak else "off"
        if side:
            a[pk + "_sub"] += 1
            a[pk + "_eq_sub"] += eq
            pv[pk + "_sub"] += 1
            pv[pk + "_eq_sub"] += eq
        else:
            a[pk + "_req"] += 1
            a[pk + "_eq"] += eq
            pv[pk + "_req"] += 1
            pv[pk + "_eq"] += eq
        pv["eq_subagents" if side else "eq"] += eq
        if usd is not None:
            pv["cost"] = (pv["cost"] or 0.0) + usd
            if side:
                a["side_cost"] = (a["side_cost"] or 0.0) + usd
            else:
                a["cost"] = (a["cost"] or 0.0) + usd
        tok = [inp or 0, out or 0, cw1h or 0, cw5m or 0, cr or 0]
        if side:                      # a sub-agent's spend belongs to its parent's role; it never wakes anything
            a["side_eq"] += eq
            pv["subagent_requests"] += 1
            pv["sub_tokens"] = [x + y for x, y in zip(pv["sub_tokens"], tok)]
            continue
        a["sessions"].add(sid)
        a["requests"] += 1
        a["eq"] += eq
        a["tok"].update(input=inp, output=out, cache_write=cw1h + cw5m, cache_read=cr)
        pv["requests"] += 1
        pv["tokens"] = [x + y for x, y in zip(pv["tokens"], tok)]
        kind = cold_kind(gap)
        if kind:
            a["cold"][kind][0] += 1
            a["cold"][kind][1] += cw1h + cw5m
            a["cold"][kind][2] += cw1h * w["cw1h"] + cw5m * w["cw5m"]
        if gap is None:
            a["causes"]["new-session"] += 1
        elif gap >= WAKE:
            lt = dt.datetime.fromtimestamp(t, tz)
            a["wakes"] += 1
            a["wakes_1h"] += gap >= HOUR
            a["wakes_6h"] += gap >= SIX_HOURS
            a["gaps"].append(gap)
            a["causes"]["tool-wait" if waker == "tool" else waker] += 1
            a["heat"][lt.weekday() * 24 + lt.hour] += 1
    grand = sum(a["eq"] + a["side_eq"] for a in roles.values()) or 1.0
    rows = []
    total = {"causes": Counter(), "cold": {k: [0, 0, 0.0] for k in COLD_KINDS}, "heat": [0] * 168, "wakes": 0, "requests": 0,
             "cost": None, "side_cost": None,
             "peak_req": 0, "off_req": 0, "peak_sub": 0, "off_sub": 0, "off_eq": 0.0, "off_eq_sub": 0.0}
    for name, a in roles.items():
        cold_n = sum(v[0] for v in a["cold"].values())
        cold_cw = sum(v[1] for v in a["cold"].values())
        cold_eq = sum(v[2] for v in a["cold"].values())
        row = {
            "role": name, "sessions": len(a["sessions"]), "requests": a["requests"],
            "share_pct": 100 * (a["eq"] + a["side_eq"]) / grand,
            "peak_requests": a["peak_req"], "offpeak_requests": a["off_req"],
            "peak_subagent_requests": a["peak_sub"], "offpeak_subagent_requests": a["off_sub"],
            "offpeak_share_pct": 100 * (a["off_eq"] + a["off_eq_sub"]) / (a["eq"] + a["side_eq"])
            if (a["eq"] + a["side_eq"]) else 0.0,
            "wakes": a["wakes"], "wakes_1h": a["wakes_1h"], "wakes_6h": a["wakes_6h"],
            "median_idle": statistics.median(a["gaps"]) if a["gaps"] else None,
            "cold_n": cold_n, "cold_cache_write": cold_cw,
            "cold_share_pct": 100 * cold_eq / grand,
            "tokens": dict(a["tok"]), "causes": dict(a["causes"]),
            "cold": {k: {"n": v[0], "cache_write": v[1]} for k, v in a["cold"].items()}, "heat": a["heat"]}
        if a["cost"] is not None:
            row["cost_usd"] = a["cost"]
            total["cost"] = (total["cost"] or 0.0) + a["cost"]
        if a["side_cost"] is not None:
            row["cost_usd_subagents"] = a["side_cost"]
            total["side_cost"] = (total["side_cost"] or 0.0) + a["side_cost"]
        pshare = a["eq"] + a["side_eq"]
        provs = []
        for pname, pv in sorted(a["by_prov"].items(),
                                key=lambda kv: (-(kv[1]["cost"] or 0.0), -(kv[1]["eq"] + kv[1]["eq_subagents"]), kv[0])):
            pr_row = {"provider": pname, "family": pv["family"], "requests": pv["requests"],
                      "subagent_requests": pv["subagent_requests"], "tokens": _toks(*pv["tokens"]),
                      "subagent_tokens": _toks(*pv["sub_tokens"]), "eq": pv["eq"], "eq_subagents": pv["eq_subagents"],
                      "share_pct": 100 * (pv["eq"] + pv["eq_subagents"]) / pshare if pshare else 0.0,
                      "peak_requests": pv["peak_req"], "offpeak_requests": pv["off_req"],
                      "peak_subagent_requests": pv["peak_sub"], "offpeak_subagent_requests": pv["off_sub"],
                      "offpeak_share_pct": 100 * (pv["off_eq"] + pv["off_eq_sub"]) / (pv["eq"] + pv["eq_subagents"])
                      if (pv["eq"] + pv["eq_subagents"]) else 0.0}
            if pv["cost"] is not None:
                pr_row["cost_usd"] = pv["cost"]
            if pname in shares:
                wi = shares[pname]
                pr_row["limit_pct"] = {k: round((wi[k]["roles"].get(name) or {}).get("pct", 0.0), 2) for k in wi}
            provs.append(pr_row)
        row["providers"] = provs
        rows.append(row)
        total["causes"].update(a["causes"])
        total["wakes"] += a["wakes"]
        total["requests"] += a["requests"]
        total["peak_req"] += a["peak_req"]
        total["off_req"] += a["off_req"]
        total["peak_sub"] += a["peak_sub"]
        total["off_sub"] += a["off_sub"]
        total["off_eq"] += a["off_eq"]
        total["off_eq_sub"] += a["off_eq_sub"]
        for k, v in a["cold"].items():
            total["cold"][k][0] += v[0]
            total["cold"][k][1] += v[1]
            total["cold"][k][2] += v[2]
        total["heat"] = [x + y for x, y in zip(total["heat"], a["heat"])]
    rows.sort(key=lambda r: (-r["share_pct"], r["role"]))
    total["causes"] = dict(total["causes"])
    total["cold"] = {k: {"n": v[0], "cache_write": v[1],
                         "share_pct": 100 * v[2] / grand} for k, v in total["cold"].items()}
    if total["cost"] is not None:
        total["cost_usd"] = total["cost"]
    if total["side_cost"] is not None:
        total["cost_usd_subagents"] = total["side_cost"]
    total["peak_requests"] = total.pop("peak_req")
    total["offpeak_requests"] = total.pop("off_req")
    total["peak_subagent_requests"] = total.pop("peak_sub")
    total["offpeak_subagent_requests"] = total.pop("off_sub")
    total["offpeak_share_pct"] = 100 * (total.pop("off_eq") + total.pop("off_eq_sub")) / grand if grand else 0.0
    del total["cost"], total["side_cost"]
    return {"days": days, "tz": tz_label(tz_spec, tz), "generated": int(now), "weights": dict(base),
            "total": total, "roles": rows}


PAGE_SIZE = 100


BUCKET = 900          # seconds: the spend is summed per quarter of an hour in SQL, then folded into days and hours of the zone


CTX_SESSIONS = 6      # sessions drawn in the context-growth chart


CTX_POINTS = 120      # points per session in it


TOP = 50              # rows of the session and sub-agent tables


CTX = "(inp+cw1h+cw5m+cr)"


SUMS = "SUM(inp),SUM(out),SUM(cw1h),SUM(cw5m),SUM(cr)"


def _of_role(name: str):
    """SQL and parameters: the rows of the sessions that carry this role name (the name is only ever a parameter)."""
    sql = "sid IN (SELECT sid FROM files WHERE side=0 AND COALESCE(NULLIF(atitle,''),NULLIF(title,''),?)=?)"
    if name == UNNAMED:     # as on the home page: a sub-agent whose parent transcript is not read belongs to no role
        sql = "(%s OR sid NOT IN (SELECT sid FROM files WHERE side=0))" % sql
    return (sql, [UNNAMED, name])


def _at(t, tz) -> str:
    """A time as text in the one zone of the page (the configured one), the same zone as the day and hour charts."""
    return dt.datetime.fromtimestamp(t, tz).strftime("%m-%d %H:%M:%S")


def _cause_label(gap, waker) -> str:
    if gap is None:
        return "new-session"
    return "tool-wait" if waker == "tool" else waker


def _toks(inp=0, out=0, cw1h=0, cw5m=0, cr=0) -> dict:
    return {"input": inp or 0, "output": out or 0, "cache_write_1h": cw1h or 0, "cache_write_5m": cw5m or 0,
            "cache_read": cr or 0}


def _eq(sums, w) -> float:
    return weighted(*[v or 0 for v in sums], w=w)


def _by_key(con, where, wp, pr, w, keycol, keys=None, side=None):
    """{key: eq} and {key: USD} per session / file: the weighted sum follows each answer's model family, the money is summed
    per quarter-hour (the peak rule). `cost` has a key only where a priced model took part."""
    cond, par = where, list(wp)
    if side is not None:
        cond += " AND side=%d" % side
    if keys is not None:
        cond += " AND %s IN (%s)" % (keycol, ",".join("?" * len(keys)))
        par += keys
    eq: dict = defaultdict(float)
    for k, f, *s in con.execute("SELECT %s,fam(model),%s FROM events WHERE %s GROUP BY %s,fam(model)" % (keycol, SUMS, cond, keycol), par):
        eq[k] += _eq(s, pr.weights(f, w))
    cost: dict = {}
    if pr.prices:
        for k, b, f, inp, o, cw1h, cw5m, cr in con.execute(
                "SELECT %s,CAST(ts/%d AS INTEGER),fam(model),%s FROM events WHERE %s AND fam(model)<>'' GROUP BY 1,2,3"
                % (keycol, BUCKET, SUMS, cond), par):
            cost[k] = cost.get(k, 0.0) + pr.cost(f, inp or 0, o or 0, cr or 0, (cw1h or 0) + (cw5m or 0), b * BUCKET)
    return eq, cost


def cost_between(con: sqlite3.Connection, since: float, until: float, pr: Pricing | None = None):
    """USD of the priced models' answers (parents and sub-agents, every role) with since <= ts < until; None when none of
    them answered in that time."""
    pr = pr or Pricing()
    con.create_function("fam", 1, lambda m: pr.key(m), deterministic=True)
    total, seen = 0.0, False
    if pr.prices:
        for b, f, inp, o, cw1h, cw5m, cr in con.execute(
                "SELECT CAST(ts/%d AS INTEGER),fam(model),%s FROM events WHERE ts>=? AND ts<? AND fam(model)<>'' GROUP BY 1,2"
                % (BUCKET, SUMS), (since, until)):
            seen = True
            total += pr.cost(f, inp or 0, o or 0, cr or 0, (cw1h or 0) + (cw5m or 0), b * BUCKET)
    return total if seen else None


TOP_MODELS = 8        # models drawn apart in the by-model breakdown; the rest is folded into OTHER


OTHER = "other"


def model_breakdown(con: sqlite3.Connection, where: str, wp: list, days: int, pr: Pricing, w: dict) -> dict:
    """The parent's answers by model: {"by_model": [...], "series_by_model": [...]}. SQL sums per quarter-hour and model,
    folded here into the buckets of `series` (1 h up to 3 days, else 6 h). The weights are each model's own; `cost_usd`
    only where the model has a price. The top TOP_MODELS by weighted spend stay apart, the rest is one "other"."""
    step = HOUR if days <= 3 else 6 * HOUR
    tot: dict = {}
    ser: dict = {}
    for b, model, f, n, *s in con.execute(
            "SELECT CAST(ts/%d AS INTEGER) b,model,fam(model) f,COUNT(*),%s FROM events WHERE %s AND side=0 GROUP BY b,model"
            % (BUCKET, SUMS, where), wp):
        name = model or "(unknown)"
        s = [x or 0 for x in s]
        eq = _eq(s, pr.weights(f, w))
        usd = pr.cost(f, s[0], s[1], s[4], s[2] + s[3], b * BUCKET) if f else None
        m = tot.setdefault(name, {"requests": 0, "sums": [0] * 5, "eq": 0.0, "cost": None})
        m["requests"] += n
        m["sums"] = [x + y for x, y in zip(m["sums"], s)]
        m["eq"] += eq
        cell = ser.setdefault(int(b * BUCKET // step * step), {}).setdefault(name, [0.0, None])
        cell[0] += eq
        if usd is not None:
            m["cost"] = (m["cost"] or 0.0) + usd
            cell[1] = (cell[1] or 0.0) + usd
    order = sorted(tot, key=lambda k: (-tot[k]["eq"], k))
    keep = set(order[:TOP_MODELS])
    rest = order[TOP_MODELS:]

    def fold(a, b):
        return None if a is None and b is None else (a or 0.0) + (b or 0.0)
    rows = []
    for k in order[:TOP_MODELS]:
        rows.append((k, tot[k]))
    if rest:
        o = {"requests": 0, "sums": [0] * 5, "eq": 0.0, "cost": None}
        for k in rest:
            o["requests"] += tot[k]["requests"]
            o["sums"] = [x + y for x, y in zip(o["sums"], tot[k]["sums"])]
            o["eq"] += tot[k]["eq"]
            o["cost"] = fold(o["cost"], tot[k]["cost"])
        rows.append((OTHER, o))
    by_model = []
    for k, m in rows:
        item = {"model": k, "requests": m["requests"], "tokens": _toks(*m["sums"]), "eq": m["eq"]}
        if m["cost"] is not None:
            item["cost_usd"] = m["cost"]
        by_model.append(item)
    series = []
    for t in sorted(ser):
        cells: dict = {}
        for k, (eq, usd) in ser[t].items():
            key = k if k in keep else OTHER
            c = cells.setdefault(key, [0.0, None])
            c[0] += eq
            c[1] = fold(c[1], usd)
        series.append({"t": t, "models": {k: ({"eq": e, "cost_usd": u} if u is not None else {"eq": e}) for k, (e, u) in cells.items()}})
    return {"by_model": by_model, "series_by_model": series}


def models_view(con: sqlite3.Connection, days: int, now: float | None = None, w: dict | None = None, pr: Pricing | None = None) -> dict:
    """The same breakdown for every role together (the usage tab)."""
    now = state.now() if now is None else now
    pr = pr or Pricing()
    con.create_function("fam", 1, lambda m: pr.key(m), deterministic=True)
    out = {"days": days, "generated": int(now)}
    out.update(model_breakdown(con, "ts>=?", [now - days * DAY], days, pr, w or weights()))
    return out


def providers_view(con: sqlite3.Connection, days: int, now: float | None = None, w: dict | None = None,
                   pr: Pricing | None = None) -> dict:
    """Spend by provider (the subscription alias of the session's recipe) and by family over the last `days` days.
    Events of a session with no recipe, or of a launcher no provider names, are `(unknown)`. As in the role summary,
    `tokens` are the parent answers', sub-agent answers count in `eq_subagents` and in `share_pct`; `cost_usd` appears
    only where a priced model took part, with `output_cost_usd` — the part spent on output tokens (both sides, peak /
    off-peak applied); `peak_requests` / `offpeak_requests` (and the sub-agent counts) and
    `offpeak_share_pct` (weighted tokens, `usage.peak_utc`) split the answers by the peak schedule; `models` lists the
    parent answers' models."""
    now = state.now() if now is None else now
    w = w or weights()
    pr = pr or Pricing()
    con.create_function("fam", 1, lambda m: pr.key(m), deterministic=True)
    con.create_function("peak", 1, lambda ts: 1 if pr.peak(ts) else 0, deterministic=True)
    since = now - days * DAY

    def entry(table: dict, key):
        return table.setdefault(key, {"family": UNKNOWN_PROVIDER, "sids": set(), "tokens": [0] * 5, "requests": 0,
                                      "subagent_requests": 0, "eq": 0.0, "eq_subagents": 0.0, "cost": None,
                                      "out_cost": None, "peak_requests": 0, "off_requests": 0, "peak_sub": 0,
                                      "off_sub": 0, "peak_eq": 0.0, "off_eq": 0.0, "peak_eq_sub": 0.0, "off_eq_sub": 0.0,
                                      "models": {}})
    provs: dict = {}
    for p, f, side, model, fk, pk, n, *raw in con.execute(
            "SELECT COALESCE(NULLIF(provider,''),?),COALESCE(NULLIF(family,''),?),side,model,fam(model),peak(ts),"
            "COUNT(*),%s FROM events WHERE ts>=? GROUP BY 1,2,3,4,6" % SUMS,
            (UNKNOWN_PROVIDER, UNKNOWN_PROVIDER, since)):
        v = entry(provs, p)
        if f != UNKNOWN_PROVIDER and v["family"] == UNKNOWN_PROVIDER:
            v["family"] = f
        s = [x or 0 for x in raw]
        eq = _eq(s, pr.weights(fk, w))
        k = "peak" if pk else "off"
        if side:
            v["subagent_requests"] += n
            v["eq_subagents"] += eq
            v[k + "_sub"] += n
            v[k + "_eq_sub"] += eq
        else:
            v["requests"] += n
            v["eq"] += eq
            v[k + "_requests"] += n
            v[k + "_eq"] += eq
            v["tokens"] = [a + b for a, b in zip(v["tokens"], s)]
            name = model or "(unknown)"
            v["models"][name] = v["models"].get(name, 0) + n
    for p, sid in con.execute("SELECT DISTINCT COALESCE(NULLIF(provider,''),?),sid FROM events WHERE ts>=? AND side=0",
                              (UNKNOWN_PROVIDER, since)):
        entry(provs, p)["sids"].add(sid)
    if pr.prices:
        for p, b, f, inp, o, cw1h, cw5m, cr in con.execute(
                "SELECT COALESCE(NULLIF(provider,''),?),CAST(ts/%d AS INTEGER),fam(model),%s FROM events "
                "WHERE ts>=? AND fam(model)<>'' GROUP BY 1,2,3" % (BUCKET, SUMS), (UNKNOWN_PROVIDER, since)):
            v = entry(provs, p)
            v["cost"] = (v["cost"] or 0.0) + pr.cost(f, inp or 0, o or 0, cr or 0, (cw1h or 0) + (cw5m or 0), b * BUCKET)
            v["out_cost"] = (v["out_cost"] or 0.0) + pr.output_cost(f, o or 0, b * BUCKET)
    grand = sum(v["eq"] + v["eq_subagents"] for v in provs.values())

    def share(eq, eq_side):
        return 100 * (eq + eq_side) / grand if grand else 0.0

    rows = []
    for p in sorted(provs):
        v = provs[p]
        r = {"provider": p, "family": v["family"], "requests": v["requests"], "subagent_requests": v["subagent_requests"],
             "sessions": len(v["sids"]), "tokens": _toks(*v["tokens"]), "eq": v["eq"], "eq_subagents": v["eq_subagents"],
             "share_pct": share(v["eq"], v["eq_subagents"]),
             "peak_requests": v["peak_requests"], "offpeak_requests": v["off_requests"],
             "peak_subagent_requests": v["peak_sub"], "offpeak_subagent_requests": v["off_sub"],
             "offpeak_share_pct": 100 * (v["off_eq"] + v["off_eq_sub"]) / (v["eq"] + v["eq_subagents"])
             if (v["eq"] + v["eq_subagents"]) else 0.0,
             "models": [{"model": m, "requests": n} for m, n in sorted(v["models"].items(), key=lambda kv: (-kv[1], kv[0]))]}
        if v["cost"] is not None:
            r["cost_usd"] = v["cost"]
            r["output_cost_usd"] = v["out_cost"]
        rows.append(r)
    rows.sort(key=lambda r: (-r["share_pct"], r["provider"]))
    fams: dict = {}
    for p, v in provs.items():
        f = fams.setdefault(v["family"], {"providers": [], "sids": set(), "tokens": [0] * 5, "requests": 0,
                                          "subagent_requests": 0, "eq": 0.0, "eq_subagents": 0.0, "cost": None,
                                          "peak_requests": 0, "off_requests": 0, "peak_sub": 0, "off_sub": 0,
                                          "off_eq": 0.0, "off_eq_sub": 0.0})
        f["providers"].append(p)
        f["sids"] |= v["sids"]
        f["tokens"] = [a + b for a, b in zip(f["tokens"], v["tokens"])]
        f["requests"] += v["requests"]
        f["subagent_requests"] += v["subagent_requests"]
        f["eq"] += v["eq"]
        f["eq_subagents"] += v["eq_subagents"]
        f["peak_requests"] += v["peak_requests"]
        f["off_requests"] += v["off_requests"]
        f["peak_sub"] += v["peak_sub"]
        f["off_sub"] += v["off_sub"]
        f["off_eq"] += v["off_eq"]
        f["off_eq_sub"] += v["off_eq_sub"]
        if v["cost"] is not None:
            f["cost"] = (f["cost"] or 0.0) + v["cost"]
    f_rows = []
    for name in sorted(fams):
        f = fams[name]
        r = {"family": name, "providers": sorted(f["providers"]), "requests": f["requests"],
             "subagent_requests": f["subagent_requests"], "sessions": len(f["sids"]), "tokens": _toks(*f["tokens"]),
             "eq": f["eq"], "eq_subagents": f["eq_subagents"], "share_pct": share(f["eq"], f["eq_subagents"]),
             "peak_requests": f["peak_requests"], "offpeak_requests": f["off_requests"],
             "peak_subagent_requests": f["peak_sub"], "offpeak_subagent_requests": f["off_sub"],
             "offpeak_share_pct": 100 * (f["off_eq"] + f["off_eq_sub"]) / (f["eq"] + f["eq_subagents"])
             if (f["eq"] + f["eq_subagents"]) else 0.0}
        if f["cost"] is not None:
            r["cost_usd"] = f["cost"]
        f_rows.append(r)
    f_rows.sort(key=lambda r: (-r["share_pct"], r["family"]))
    eq_all = sum(r["eq"] for r in rows)
    eq_sub_all = sum(r["eq_subagents"] for r in rows)
    off_eq_all = sum(v["off_eq"] for v in provs.values())
    off_eq_sub_all = sum(v["off_eq_sub"] for v in provs.values())
    total = {"requests": sum(r["requests"] for r in rows), "subagent_requests": sum(r["subagent_requests"] for r in rows),
             "sessions": len(set().union(*(v["sids"] for v in provs.values()))) if provs else 0,
             "tokens": _toks(*[sum(v["tokens"][i] for v in provs.values()) for i in range(5)]),
             "eq": eq_all, "eq_subagents": eq_sub_all,
             "share_pct": 100.0 if grand else 0.0,
             "peak_requests": sum(r["peak_requests"] for r in rows),
             "offpeak_requests": sum(r["offpeak_requests"] for r in rows),
             "peak_subagent_requests": sum(r["peak_subagent_requests"] for r in rows),
             "offpeak_subagent_requests": sum(r["offpeak_subagent_requests"] for r in rows),
             "offpeak_share_pct": 100 * (off_eq_all + off_eq_sub_all) / (eq_all + eq_sub_all)
             if (eq_all + eq_sub_all) else 0.0}
    if any("cost_usd" in r for r in rows):
        total["cost_usd"] = sum(r.get("cost_usd", 0.0) for r in rows)
    return {"days": days, "generated": int(now), "providers": rows, "families": f_rows, "total": total}


def _blank_split():
    return {"requests": 0, "subagent_requests": 0, "tokens": [0] * 5, "sub_tokens": [0] * 5, "eq": 0.0,
            "eq_subagents": 0.0, "cost": None, "peak_cost": None, "off_cost": None, "out_cost": None,
            "peak_requests": 0, "off_requests": 0, "peak_sub": 0, "off_sub": 0,
            "peak_eq": 0.0, "off_eq": 0.0, "peak_eq_sub": 0.0, "off_eq_sub": 0.0}


def _add_split(acc: dict, n: int, s: list, eq: float, usd, peak: bool, side: int, out_usd=None) -> None:
    if side:
        acc["subagent_requests"] += n
        acc["eq_subagents"] += eq
        acc["sub_tokens"] = [a + b for a, b in zip(acc["sub_tokens"], s)]
        acc["peak_sub" if peak else "off_sub"] += n
        acc["peak_eq_sub" if peak else "off_eq_sub"] += eq
    else:
        acc["requests"] += n
        acc["eq"] += eq
        acc["tokens"] = [a + b for a, b in zip(acc["tokens"], s)]
        acc["peak_requests" if peak else "off_requests"] += n
        acc["peak_eq" if peak else "off_eq"] += eq
    if usd is not None:
        acc["cost"] = (acc["cost"] or 0.0) + usd
        k = "peak_cost" if peak else "off_cost"
        acc[k] = (acc[k] or 0.0) + usd
    if out_usd is not None:
        acc["out_cost"] = (acc["out_cost"] or 0.0) + out_usd


def _pub_split(acc: dict) -> dict:
    tot = acc["eq"] + acc["eq_subagents"]
    r = {"requests": acc["requests"], "subagent_requests": acc["subagent_requests"],
         "tokens": _toks(*acc["tokens"]), "subagent_tokens": _toks(*acc["sub_tokens"]),
         "eq": acc["eq"], "eq_subagents": acc["eq_subagents"],
         "peak_requests": acc["peak_requests"], "offpeak_requests": acc["off_requests"],
         "peak_subagent_requests": acc["peak_sub"], "offpeak_subagent_requests": acc["off_sub"],
         "offpeak_share_pct": 100 * (acc["off_eq"] + acc["off_eq_sub"]) / tot if tot else 0.0}
    if acc["cost"] is not None:
        r["cost_usd"] = acc["cost"]
        r["peak_cost_usd"] = acc["peak_cost"] or 0.0
        r["offpeak_cost_usd"] = acc["off_cost"] or 0.0
        r["output_cost_usd"] = acc["out_cost"] or 0.0
    return r


def provider_view(con: sqlite3.Connection, provider: str, days: int, now: float | None = None,
                  w: dict | None = None, pr: Pricing | None = None, anchor: float | None = None) -> dict:
    """One subscription (provider alias) over the last `days` days: the figures of `providers_view` for it plus the
    breakdown by model and by UTC day, with the answers and the money split into peak / off-peak (`usage.peak_utc`).
    `tokens` of a row are the parent answers', `subagent_tokens` the sub-agents'; `cost_usd` counts every priced
    answer and its split (peak / off-peak) and its output-token part (`output_cost_usd`) appear only where a model
    has a price. A provider with no events is an empty view, not an error. `anchor` (the subscription's anchor date,
    unix) cuts everything before it: the analytics is of the current subscription period only."""
    now = state.now() if now is None else now
    w = w or weights()
    pr = pr or Pricing()
    con.create_function("fam", 1, lambda m: pr.key(m), deterministic=True)
    since = now - days * DAY
    if anchor is not None:
        since = max(since, float(anchor))
    tot = _blank_split()
    models: dict = {}
    alldays: dict = {}
    family = UNKNOWN_PROVIDER
    for model, f, side, b, n, *raw in con.execute(
            "SELECT model,COALESCE(NULLIF(family,''),?),side,CAST(ts/%d AS INTEGER),COUNT(*),%s FROM events "
            "WHERE COALESCE(NULLIF(provider,''),?)=? AND ts>=? GROUP BY 1,2,3,4" % (BUCKET, SUMS),
            (UNKNOWN_PROVIDER, UNKNOWN_PROVIDER, provider, since)):
        if f != UNKNOWN_PROVIDER and family == UNKNOWN_PROVIDER:
            family = f
        fk = pr.key(model)
        s = [x or 0 for x in raw]
        eq = _eq(s, pr.weights(fk, w))
        ts0 = b * BUCKET
        usd = pr.cost(fk, s[0], s[1], s[4], s[2] + s[3], ts0) if fk else None
        out_usd = pr.output_cost(fk, s[1], ts0) if fk else None
        peak = pr.peak(ts0)
        name = model or "(unknown)"
        for acc in (tot, models.setdefault(name, _blank_split()), alldays.setdefault(int(ts0 // DAY * DAY), _blank_split())):
            _add_split(acc, n, s, eq, usd, peak, side, out_usd)
    sessions = con.execute("SELECT COUNT(DISTINCT sid) FROM events WHERE COALESCE(NULLIF(provider,''),?)=? AND ts>=? AND side=0",
                           (UNKNOWN_PROVIDER, provider, since)).fetchone()[0]
    day_sids = {int(d): c for d, c in con.execute(
        "SELECT CAST(ts/%d AS INTEGER)*%d,COUNT(DISTINCT sid) FROM events WHERE COALESCE(NULLIF(provider,''),?)=? AND ts>=? AND side=0 GROUP BY 1" % (DAY, DAY),
        (UNKNOWN_PROVIDER, provider, since))}
    grand = 0.0
    for side, f, inp, o, cw1h, cw5m, cr in con.execute("SELECT side,fam(model),%s FROM events WHERE ts>=? GROUP BY 1,2" % SUMS,
                                                       (since,)):
        grand += _eq([inp or 0, o or 0, cw1h or 0, cw5m or 0, cr or 0], pr.weights(f, w))
    out = {"provider": provider, "family": family, "days": days, "generated": int(now), "since": int(since),
           "sessions": sessions, "share_pct": (100 * (tot["eq"] + tot["eq_subagents"]) / grand) if grand else 0.0}
    if anchor is not None:
        out["anchor"] = int(anchor)
    out.update(_pub_split(tot))
    out["models"] = [dict({"model": m}, **_pub_split(models[m])) for m in
                     sorted(models, key=lambda k: (-(models[k]["eq"] + models[k]["eq_subagents"]), k))]
    out["by_day"] = [dict({"day": d, "sessions": day_sids.get(d, 0)}, **_pub_split(alldays[d])) for d in sorted(alldays)]
    return out


def compare_view(con: sqlite3.Connection, days: int, now: float | None = None, w: dict | None = None,
                 pr: Pricing | None = None, anchors: dict | None = None) -> dict:
    """Priced models (DeepSeek) compared by subscription alias over the last `days` days: answers, tokens of every
    answer (parents and sub-agents), the money by the model's price and its peak / off-peak split. A row per (provider,
    model): one model name served by two subscriptions is compared under each. `cost_per_request` is per answer (both
    sides), `cost_per_1k_tokens` per 1k of all tokens, `output_per_request` out tokens per answer. `anchors` ({alias:
    unix}) cuts each alias's events before its anchor: the yield is of the current subscription period of each one
    (the bucket that holds the anchor counts)."""
    now = state.now() if now is None else now
    w = w or weights()
    pr = pr or Pricing()
    con.create_function("fam", 1, lambda m: pr.key(m), deterministic=True)
    since = now - days * DAY

    def blank():
        return {"requests": 0, "subagent_requests": 0, "tokens": [0] * 5, "cost": 0.0,
                "peak_tokens": [0] * 5, "off_tokens": [0] * 5, "peak_cost": 0.0, "off_cost": 0.0,
                "peak_requests": 0, "off_requests": 0, "peak_sub": 0, "off_sub": 0}

    rows: dict = {}
    fams: dict = {}
    for provider, f, model, side, b, n, *raw in con.execute(
            "SELECT COALESCE(NULLIF(provider,''),?),COALESCE(NULLIF(family,''),?),model,side,CAST(ts/%d AS INTEGER),"
            "COUNT(*),%s FROM events WHERE ts>=? AND fam(model)<>'' GROUP BY 1,2,3,4,5" % (BUCKET, SUMS),
            (UNKNOWN_PROVIDER, UNKNOWN_PROVIDER, since)):
        fk = pr.key(model)
        if not fk:
            continue
        a0 = (anchors or {}).get(provider) if isinstance(anchors, dict) else None
        if a0 is not None and (b + 1) * BUCKET <= a0:
            continue
        if f != UNKNOWN_PROVIDER and fams.get(provider, UNKNOWN_PROVIDER) == UNKNOWN_PROVIDER:
            fams[provider] = f
        s = [x or 0 for x in raw]
        ts0 = b * BUCKET
        usd = pr.cost(fk, s[0], s[1], s[4], s[2] + s[3], ts0)
        peak = pr.peak(ts0)
        a = rows.setdefault((provider, model), blank())
        if side:
            a["subagent_requests"] += n
            a["peak_sub" if peak else "off_sub"] += n
        else:
            a["requests"] += n
            a["peak_requests" if peak else "off_requests"] += n
        a["tokens"] = [x + y for x, y in zip(a["tokens"], s)]
        a["cost"] += usd
        tk = "peak_tokens" if peak else "off_tokens"
        a[tk] = [x + y for x, y in zip(a[tk], s)]
        a["peak_cost" if peak else "off_cost"] += usd

    def pub(a: dict) -> dict:
        n = a["requests"] + a["subagent_requests"]
        toks = sum(a["tokens"])
        return {"requests": a["requests"], "subagent_requests": a["subagent_requests"],
                "tokens": _toks(*a["tokens"]), "cost_usd": a["cost"],
                "peak": {"requests": a["peak_requests"], "subagent_requests": a["peak_sub"],
                         "tokens": _toks(*a["peak_tokens"]), "cost_usd": a["peak_cost"]},
                "offpeak": {"requests": a["off_requests"], "subagent_requests": a["off_sub"],
                            "tokens": _toks(*a["off_tokens"]), "cost_usd": a["off_cost"]},
                "cost_per_request": (a["cost"] / n) if n else 0.0,
                "cost_per_1k_tokens": (a["cost"] / toks * 1000) if toks else 0.0,
                "output_per_request": (a["tokens"][1] / n) if n else 0.0}

    total = blank()
    by_prov: dict = {}
    for (provider, model), a in rows.items():
        for acc in (total, by_prov.setdefault(provider, blank())):
            acc["requests"] += a["requests"]
            acc["subagent_requests"] += a["subagent_requests"]
            acc["tokens"] = [x + y for x, y in zip(acc["tokens"], a["tokens"])]
            acc["cost"] += a["cost"]
            acc["peak_tokens"] = [x + y for x, y in zip(acc["peak_tokens"], a["peak_tokens"])]
            acc["off_tokens"] = [x + y for x, y in zip(acc["off_tokens"], a["off_tokens"])]
            acc["peak_cost"] += a["peak_cost"]
            acc["off_cost"] += a["off_cost"]
            acc["peak_requests"] += a["peak_requests"]
            acc["off_requests"] += a["off_requests"]
            acc["peak_sub"] += a["peak_sub"]
            acc["off_sub"] += a["off_sub"]
    providers = []
    for p in sorted(by_prov):
        ms = [dict({"model": m}, **pub(a)) for (pp, m), a in sorted(rows.items(), key=lambda kv: (-kv[1]["cost"], kv[0])) if pp == p]
        providers.append(dict({"provider": p, "family": fams.get(p, UNKNOWN_PROVIDER)}, **pub(by_prov[p]), models=ms))
    providers.sort(key=lambda r: (-r["cost_usd"], r["provider"]))
    out = {"days": days, "generated": int(now), "providers": providers, "total": pub(total)}
    if isinstance(anchors, dict) and anchors:
        out["anchors"] = {str(k): int(v) for k, v in anchors.items()}
    return out


def role_view(con: sqlite3.Connection, name: str, days: int, offset: int = 0, cause: str | None = None,
              cold: bool = False, wake: bool = False, part: str = "all", tz=None, tz_spec: str | None = None,
              now: float | None = None, w: dict | None = None, pr: Pricing | None = None,
              cfg: dict | None = None, history: str | None = None) -> dict:
    """Everything the page of one role shows. Every figure is an SQL aggregate or one page of rows: a role with
    hundreds of thousands of answers is never loaded into memory. `part='feed'` answers only the event feed.
    Where a priced model took part, `cost_usd` appears next to the weighted figures; otherwise the key is absent.
    `providers` splits the role by subscription alias like the report (`cost_usd`, `limit_pct`) — see
    `compute`."""
    now = state.now() if now is None else now
    w = w or weights()
    pr = pr or Pricing(cfg)
    con.create_function("fam", 1, lambda m: pr.key(m), deterministic=True)
    since = now - days * DAY
    rs, rp = _of_role(name)
    where = "%s AND ts>=?" % rs
    wp = rp + [since]
    out: dict = {"role": name, "days": days, "tz": tz_label(tz_spec, tz), "generated": int(now), "generated_at": _at(now, tz)}
    # ---- the feed: parent turns only, newest first
    cond, cp = "side=0", []
    if cause == "new-session":
        cond += " AND gap IS NULL"
    elif cause == "tool-wait":
        cond += " AND gap IS NOT NULL AND waker='tool'"
    elif cause:
        cond += " AND gap IS NOT NULL AND waker=?"
        cp.append(cause)
    if cold:
        cond += " AND (gap IS NULL OR gap>=%d)" % HOUR
    if wake:                # a session start is not a wake-up (as on the home page)
        cond += " AND gap>=%d" % WAKE
    offset = max(0, int(offset))
    total = con.execute("SELECT COUNT(*) FROM events WHERE %s AND %s" % (where, cond), wp + cp).fetchone()[0]
    rows = []
    for ts, sid, gap, waker, inp, o, cw1h, cw5m, cr, model in con.execute(
            "SELECT ts,sid,gap,waker,inp,out,cw1h,cw5m,cr,model FROM events WHERE %s AND %s "
            "ORDER BY ts DESC, mid LIMIT %d OFFSET ?" % (where, cond, PAGE_SIZE), wp + cp + [offset]):
        rows.append({"t": int(ts), "at": _at(ts, tz), "cause": _cause_label(gap, waker), "idle": gap, "cold": cold_kind(gap),
                     "tokens": _toks(inp, o, cw1h, cw5m, cr), "model": model, "ctx": inp + cw1h + cw5m + cr,
                     "session": sid[:8]})
    out["feed"] = {"total": total, "offset": offset, "limit": PAGE_SIZE, "rows": rows}
    if part == "feed":
        return out
    # ---- the totals, parent and sub-agents apart
    n_main, n_side, eq_main, eq_side, sums = 0, 0, 0.0, 0.0, [0, 0, 0, 0, 0]
    for side, f, n, *s in con.execute("SELECT side,fam(model),COUNT(*),%s FROM events WHERE %s GROUP BY side,fam(model)" % (SUMS, where), wp):
        if side:
            n_side += n
            eq_side += _eq(s, pr.weights(f, w))
        else:
            n_main += n
            eq_main += _eq(s, pr.weights(f, w))
            sums = [x + (y or 0) for x, y in zip(sums, s)]
    main = _toks(*sums)
    out["summary"] = {"requests": n_main, "subagent_requests": n_side, "tokens": main, "eq": eq_main,
                      "eq_subagents": eq_side,
                      "sessions": con.execute("SELECT COUNT(DISTINCT sid) FROM events WHERE %s AND side=0" % where, wp).fetchone()[0]}
    # what woke the session: as on the home page, session starts and answers after an idle gap of WAKE or more; the answers
    # that merely go on (short gaps, a tool result in between) are counted apart
    out["causes"] = dict(con.execute(
        "SELECT CASE WHEN gap IS NULL THEN 'new-session' WHEN waker='tool' THEN 'tool-wait' ELSE waker END c, COUNT(*) "
        "FROM events WHERE %s AND side=0 AND (gap IS NULL OR gap>=%d) GROUP BY c" % (where, WAKE), wp).fetchall())
    out["continuations"] = con.execute(
        "SELECT COUNT(*) FROM events WHERE %s AND side=0 AND gap<%d" % (where, WAKE), wp).fetchone()[0]
    out["models"] = [{"model": m or "(unknown)", "requests": n} for m, n in con.execute(
        "SELECT model,COUNT(*) FROM events WHERE %s AND side=0 GROUP BY model ORDER BY 2 DESC LIMIT 20" % where, wp)]
    # ---- the role by subscription alias: the report's provider rows (cost, limit_pct), over the role's events only
    try:
        shares = limit_shares(con, now, days, cfg, history)
    except Exception:
        shares = {}
    pvmap: dict = {}
    for pname, fam, side, fk, b, n, *raw in con.execute(
            "SELECT COALESCE(NULLIF(provider,''),?),COALESCE(NULLIF(family,''),?),side,fam(model),"
            "CAST(ts/%d AS INTEGER),COUNT(*),%s FROM events WHERE %s GROUP BY 1,2,3,4,5" % (BUCKET, SUMS, where),
            [UNKNOWN_PROVIDER, UNKNOWN_PROVIDER] + wp):
        pv = pvmap.setdefault(pname, {"family": UNKNOWN_PROVIDER, "requests": 0, "subagent_requests": 0,
                                      "tokens": [0] * 5, "sub_tokens": [0] * 5, "eq": 0.0, "eq_subagents": 0.0,
                                      "cost": None})
        if fam != UNKNOWN_PROVIDER and pv["family"] == UNKNOWN_PROVIDER:
            pv["family"] = fam
        s = [x or 0 for x in raw]
        eq = _eq(s, pr.weights(fk, w))
        usd = pr.cost(fk, s[0], s[1], s[4], s[2] + s[3], b * BUCKET) if fk else None
        if side:
            pv["subagent_requests"] += n
            pv["eq_subagents"] += eq
            pv["sub_tokens"] = [x + y for x, y in zip(pv["sub_tokens"], s)]
        else:
            pv["requests"] += n
            pv["eq"] += eq
            pv["tokens"] = [x + y for x, y in zip(pv["tokens"], s)]
        if usd is not None:
            pv["cost"] = (pv["cost"] or 0.0) + usd
    pshare = eq_main + eq_side
    prows = []
    for pname, pv in sorted(pvmap.items(),
                            key=lambda kv: (-(kv[1]["cost"] or 0.0), -(kv[1]["eq"] + kv[1]["eq_subagents"]), kv[0])):
        pr_row = {"provider": pname, "family": pv["family"], "requests": pv["requests"],
                  "subagent_requests": pv["subagent_requests"], "tokens": _toks(*pv["tokens"]),
                  "subagent_tokens": _toks(*pv["sub_tokens"]), "eq": pv["eq"], "eq_subagents": pv["eq_subagents"],
                  "share_pct": 100 * (pv["eq"] + pv["eq_subagents"]) / pshare if pshare else 0.0}
        if pv["cost"] is not None:
            pr_row["cost_usd"] = pv["cost"]
        if pname in shares:
            wi = shares[pname]
            pr_row["limit_pct"] = {k: round((wi[k]["roles"].get(name) or {}).get("pct", 0.0), 2) for k in wi}
        prows.append(pr_row)
    out["providers"] = prows
    # ---- by day and by hour of the zone: quarter-hour sums folded
    daily = {}
    d0 = dt.datetime.fromtimestamp(since, tz).date()
    last = dt.datetime.fromtimestamp(now, tz).date()
    while d0 <= last:
        daily[d0.isoformat()] = {"day": d0.isoformat(), "eq": 0.0, "eq_subagents": 0.0, "requests": 0}
        d0 += dt.timedelta(days=1)
    hourly = [{"hour": h, "eq": 0.0, "eq_subagents": 0.0, "requests": 0} for h in range(24)]
    step = HOUR if days <= 3 else 6 * HOUR
    flow: dict = {}
    cost_main = cost_side = None
    for b, side, f, n, *s in con.execute(
            "SELECT CAST(ts/%d AS INTEGER) b,side,fam(model) f,COUNT(*),%s FROM events WHERE %s GROUP BY b,side,f" % (BUCKET, SUMS, where), wp):
        local = dt.datetime.fromtimestamp(b * BUCKET + BUCKET / 2, tz)
        key = "eq_subagents" if side else "eq"
        eq = _eq(s, pr.weights(f, w))
        usd = pr.cost(f, s[0] or 0, s[1] or 0, s[4] or 0, (s[2] or 0) + (s[3] or 0), b * BUCKET) if f else None
        ckey = "cost_usd_subagents" if side else "cost_usd"
        for cell in (daily.get(local.date().isoformat()), hourly[local.hour]):
            if cell is not None:
                cell[key] += eq
                cell["requests"] += 0 if side else n
        cell = daily.get(local.date().isoformat())
        if usd is not None:
            if cell is not None:
                cell[ckey] = cell.get(ckey, 0.0) + usd
            if side:
                cost_side = (cost_side or 0.0) + usd
            else:
                cost_main = (cost_main or 0.0) + usd
        if not side:      # the token flow of the parent's answers per hour (up to 3 days) or per 6 hours
            row = flow.setdefault(int(b * BUCKET // step * step), [0, 0, 0, 0, 0, None])
            for i in range(5):
                row[i] += s[i] or 0
            if usd is not None:
                row[5] = (row[5] or 0.0) + usd
    out["daily"] = list(daily.values())
    out["hourly"] = hourly
    if cost_main is not None:
        out["summary"]["cost_usd"] = cost_main
    if cost_side is not None:
        out["summary"]["cost_usd_subagents"] = cost_side
    series = []
    for t, (inp, o, cw1h, cw5m, cr, usd) in sorted(flow.items()):
        prompt = inp + cw1h + cw5m + cr
        item = {"t": int(t), "input": inp, "output": o, "cache_write": cw1h + cw5m, "cache_read": cr,
                "hit": cr / prompt if prompt else None}
        if usd is not None:
            item["cost_usd"] = usd
        series.append(item)
    out["series"] = series
    out.update(model_breakdown(con, where, wp, days, pr, w))
    # ---- sessions and sub-agents
    side_eq, side_cost = _by_key(con, where, wp, pr, w, "sid", side=1)
    sessions, keys, raw = [], [], []
    for sid, first_t, last_t, n, mx, models, *s in con.execute(
            "SELECT sid,MIN(ts),MAX(ts),COUNT(*),MAX(%s),GROUP_CONCAT(DISTINCT model),%s FROM events WHERE %s AND side=0 "
            "GROUP BY sid ORDER BY MAX(ts) DESC LIMIT %d" % (CTX, SUMS, where, TOP), wp):
        keys.append(sid)
        sessions.append({"session": sid[:8], "first": int(first_t), "last": int(last_t),
                         "first_at": _at(first_t, tz), "last_at": _at(last_t, tz), "requests": n, "max_ctx": mx,
                         "models": sorted(m for m in (models or "").split(",") if m), "tokens": _toks(*s),
                         "eq": 0.0, "eq_subagents": side_eq.get(sid, 0.0)})
    if keys:
        s_eq, s_cost = _by_key(con, where, wp, pr, w, "sid", keys, side=0)
        for sid, sess in zip(keys, sessions):
            sess["eq"] = s_eq[sid]
            if sid in s_cost:
                sess["cost_usd"] = s_cost[sid]
            if sid in side_cost:
                sess["cost_usd_subagents"] = side_cost[sid]
    out["sessions"] = sessions
    out["sessions_total"] = out["summary"]["sessions"]
    expr = pr.sql_eq(w)
    subs = [(f, sid, n, first_t, last_t, [*s]) for f, sid, n, first_t, last_t, *s in con.execute(
        "SELECT file,sid,COUNT(*),MIN(ts),MAX(ts),%s FROM events WHERE %s AND side=1 GROUP BY file ORDER BY %s DESC LIMIT %d"
        % (SUMS, where, expr, TOP), wp)]
    # "sub-agent N of <session>": N counts the session's sub-agents by when they started, over the whole history
    nth = {}
    if subs:
        marks = ",".join("?" * len(subs))
        nth = dict(con.execute(
            "SELECT file,rn FROM (SELECT file,ROW_NUMBER() OVER (PARTITION BY sid ORDER BY first) rn FROM "
            "(SELECT file,sid,MIN(ts) first FROM events WHERE side=1 AND sid IN (SELECT sid FROM events WHERE file IN (%s)) "
            "GROUP BY file)) WHERE file IN (%s)" % (marks, marks), [x[0] for x in subs] * 2))
    f_eq, f_cost = _by_key(con, where, wp, pr, w, "file", [x[0] for x in subs], side=1) if subs else ({}, {})
    out["subagents"] = [
        {"agent": "sub-agent %d of %s" % (nth.get(f, 0), sid[:8]), "session": sid[:8], "first": int(first_t),
         "first_at": _at(first_t, tz), "last": int(last_t), "last_at": _at(last_t, tz), "requests": n, "tokens": _toks(*s),
         "eq": f_eq[f], **({"cost_usd": f_cost[f]} if f in f_cost else {})} for f, sid, n, first_t, last_t, s in subs]
    out["subagents_total"] = con.execute("SELECT COUNT(DISTINCT file) FROM events WHERE %s AND side=1" % where, wp).fetchone()[0]
    # ---- the context of the newest sessions over their run, thinned to a few points
    ctx = []
    for sid, sess in list(zip(keys, sessions))[:CTX_SESSIONS]:
        n = sess["requests"]
        step = max(1, -(-n // CTX_POINTS))
        pts = [[int(t), c] for i, (t, c) in enumerate(con.execute(
            "SELECT ts,%s FROM events WHERE sid=? AND side=0 AND ts>=? ORDER BY ts" % CTX, (sid, since)))
            if i % step == 0 or i == n - 1]
        ctx.append({"session": sess["session"], "points": pts})
    out["context"] = ctx
    spans = [p[0] for c in ctx for p in c["points"]]
    out["context_span"] = [_at(min(spans), tz), _at(max(spans), tz)] if spans else None
    # ---- tool calls by name, compactions
    out["tools"] = [{"name": nm, "calls": n} for nm, n in con.execute(
        "SELECT name,COUNT(*) FROM toolcalls WHERE %s GROUP BY name ORDER BY 2 DESC, name LIMIT 40" % where, wp)]
    out["compacts_total"] = con.execute("SELECT COUNT(*) FROM compacts WHERE %s" % where, wp).fetchone()[0]
    out["compacts"] = [{"t": int(t), "at": _at(t, tz), "session": sid[:8], "how": how, "before": pre, "after": post} for t, sid, how, pre, post in
                       con.execute("SELECT ts,sid,how,pre,post FROM compacts WHERE %s ORDER BY ts DESC LIMIT %d" % (where, TOP), wp)]
    return out
