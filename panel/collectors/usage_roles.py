"""Spend of roles for the «Расходы» tab: the same numbers as `aia usage report` (`aia.usage.compute` over the read-only
usage database) — per role and subscription alias: $ where a priced model took part, the role's percent of its
subscription's limit windows (`limit_pct`), answers, tokens, share, off-peak share. No database, a busy one or an old
schema gives an empty list, never an error."""
import os, sqlite3, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))
from aia import usage

PROV_KEYS = ("provider", "family", "requests", "subagent_requests", "tokens", "subagent_tokens", "eq", "eq_subagents",
             "share_pct", "offpeak_share_pct", "cost_usd", "limit_pct")
ROLE_KEYS = ("role", "requests", "share_pct", "offpeak_share_pct", "tokens", "cost_usd", "cost_usd_subagents")
TOTAL_KEYS = ("requests", "cost_usd", "cost_usd_subagents", "offpeak_share_pct")


def _empty(days):
    return {"days": days, "generated": 0, "roles": [], "total": {}}


def _pick(d, keys):
    return {k: d[k] for k in keys if k in d}


def data(days, db_path=None, now=None, cfg=None, history=None):
    days = max(1, min(int(days), 30))
    path = db_path or usage.db_path()
    if not os.path.exists(path):
        return _empty(days)
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            rep = usage.compute(con, days, None, None, now=now, cfg=cfg, history=history)
        finally:
            con.close()
    except sqlite3.Error:
        return _empty(days)
    roles = []
    for r in rep["roles"]:
        row = _pick(r, ROLE_KEYS)
        row["providers"] = [_pick(p, PROV_KEYS) for p in r.get("providers") or []]
        roles.append(row)
    return {"days": days, "generated": rep["generated"], "roles": roles, "total": _pick(rep["total"], TOTAL_KEYS)}
