"""DeepSeek by subscription for the «Расходы» tab: priced models compared by provider alias (`aia.usage.compare_view`
over the read-only usage database) plus the limit-percent link (`aia.limits.correlate` over the same period). No
database or no history gives an empty view, never an error."""
import os, sqlite3, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))
from aia import usage


def data(days, db_path=None, now=None, cfg=None, history=None):
    days = max(1, min(int(days), 30))
    now = time.time() if now is None else now
    path = db_path or usage.db_path()
    out = {"days": days, "generated": int(now), "providers": [], "total": None, "limits": []}
    if os.path.exists(path):
        try:
            con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
            try:
                out.update(usage.compare_view(con, days, now=now))
            finally:
                con.close()
        except sqlite3.Error:
            pass
    try:
        from aia import config, limits
        cfg = config.load() if cfg is None else cfg
        rep = limits.correlate(cfg, days=days, now=now, history=history, db=path)
        out["limits"] = rep.get("aliases") or []
    except Exception:
        out["limits"] = []
    return out
