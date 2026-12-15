"""Spend of all roles together by model (the usage tab): read-only over the aia usage database, like collectors/deepseek.py.
No database or a busy one gives an empty breakdown, never an error."""
import os, sqlite3, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))
from aia import usage

EMPTY = {"by_model": [], "series_by_model": []}


def data(days, db_path=None, now=None):
    days = max(1, min(int(days), 30))
    path = db_path or usage.db_path()
    out = {"days": days, **EMPTY}
    if not os.path.exists(path):
        return out
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            return usage.models_view(con, days, now=now)
        finally:
            con.close()
    except sqlite3.Error:
        return out
