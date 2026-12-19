"""Spend by provider (subscription alias) and family for the «Расходы» tab: read-only over the aia usage database, like
collectors/models.py. No database, a busy one or an older schema gives an empty breakdown, never an error."""
import os, sqlite3, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))
from aia import usage


def _empty(days):
    return {"days": days, "generated": 0, "providers": [], "families": [],
            "total": {"requests": 0, "subagent_requests": 0, "sessions": 0,
                      "tokens": {"input": 0, "output": 0, "cache_write_1h": 0, "cache_write_5m": 0, "cache_read": 0},
                      "eq": 0.0, "eq_subagents": 0.0, "share_pct": 0.0}}


def data(days, db_path=None, now=None):
    days = max(1, min(int(days), 30))
    path = db_path or usage.db_path()
    if not os.path.exists(path):
        return _empty(days)
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            return usage.providers_view(con, days, now=now)
        finally:
            con.close()
    except sqlite3.Error:
        return _empty(days)


def _anchor(alias, cfg):
    """The subscription's anchor date (unix) from the limits config, or None."""
    try:
        from aia import config, limits
        c = config.load() if cfg is None else cfg
        return limits.anchors(c).get(alias)
    except Exception:
        return None


def provider(alias, days, db_path=None, now=None, cfg=None):
    """One subscription in detail (`usage.provider_view`): models, UTC days, peak / off-peak money; the subscription's
    anchor date (`limits.providers.<alias>.anchor`) cuts earlier events. No database, a busy one or an older schema
    gives an empty view, never an error."""
    days = max(1, min(int(days), 30))
    path = db_path or usage.db_path()
    anchor = _anchor(alias, cfg)
    if not os.path.exists(path):
        out = {"provider": alias, "family": "", "days": days, "generated": 0, "models": [], "by_day": [],
               "sessions": 0, "share_pct": 0.0, "requests": 0, "subagent_requests": 0,
               "tokens": {"input": 0, "output": 0, "cache_write_1h": 0, "cache_write_5m": 0, "cache_read": 0},
               "subagent_tokens": {"input": 0, "output": 0, "cache_write_1h": 0, "cache_write_5m": 0, "cache_read": 0},
               "eq": 0.0, "eq_subagents": 0.0}
        if anchor is not None:
            out["anchor"] = int(anchor)
        return out
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            return usage.provider_view(con, alias, days, now=now, anchor=anchor)
        finally:
            con.close()
    except sqlite3.Error:
        return {"provider": alias, "family": "", "days": days, "generated": 0, "models": [], "by_day": [],
                "sessions": 0, "share_pct": 0.0, "requests": 0, "subagent_requests": 0, "error": "db"}
