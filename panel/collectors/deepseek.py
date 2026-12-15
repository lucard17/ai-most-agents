"""Баланс DeepSeek: панель раз в 10 минут спрашивает его (только если ключ настроен), кладёт замер в panel.db и отдаёт /api/deepseek.

Ключ ищет `aia.deepseek` (как bin/claude-deepseek); ключ в ответ, журнал и ошибки не попадает. Сбой запроса — тишина (замера нет).
«Потрачено по балансу» — сумма падений между соседними замерами за 24 ч (пополнение — рост — не считается);
«по нашему счёту» — cost_usd из базы расхода aia за те же 24 ч, чтобы две цифры можно было сравнить. Баланс API отдаёт с задержкой.
"""
import os, sqlite3, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "src"))
from aia import deepseek, usage
from . import registry

EVERY = 600
KEEP = 14 * 86400
DAY = 86400
_last_try = 0.0


def init(c):
    with registry.LOCK:
        c.execute("CREATE TABLE IF NOT EXISTS ds_balance(t INTEGER PRIMARY KEY, usd REAL NOT NULL)")


def sample(c, now=None, fetch=None, key=None):
    """Один замер, не чаще раза в EVERY секунд (в том числе после неудачи); без ключа сеть не трогается. True — замер записан."""
    global _last_try
    now = time.time() if now is None else now
    key = deepseek.any_key() if key is None else key
    if not key or now - _last_try < EVERY:
        return False
    _last_try = now
    with registry.LOCK:
        last = c.execute("SELECT MAX(t) FROM ds_balance").fetchone()[0]
    if last is not None and now - last < EVERY:
        return False
    usd = (fetch or deepseek.balance_usd)(key)          # сеть — вне замка базы
    if usd is None:
        return False
    with registry.LOCK:
        c.execute("INSERT OR REPLACE INTO ds_balance VALUES(?,?)", (int(now), float(usd)))
        c.execute("DELETE FROM ds_balance WHERE t<?", (int(now - KEEP),))
        c.commit()
    return True


def counted(now, db_path=None):
    """cost_usd моделей с прайсом по всем ролям за 24 ч из базы расхода aia; None — таких ответов не было или базы нет."""
    path = db_path or usage.db_path()
    if not os.path.exists(path):
        return None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            return usage.cost_between(con, now - DAY, now + 1)
        finally:
            con.close()
    except sqlite3.Error:
        return None


def data(c, now=None, usage_db=None):
    now = time.time() if now is None else now
    with registry.LOCK:
        rows = [[t, usd] for t, usd in c.execute("SELECT t,usd FROM ds_balance WHERE t>=? ORDER BY t", (int(now - DAY),))]
        last = c.execute("SELECT usd FROM ds_balance ORDER BY t DESC LIMIT 1").fetchone()
    spent = None
    if len(rows) >= 2:
        spent = sum(max(0.0, a[1] - b[1]) for a, b in zip(rows, rows[1:]))
    return {"configured": bool(deepseek.any_key()), "balance_usd": last[0] if last else None, "samples": rows,
            "spent_24h_balance": spent, "spent_24h_counted": counted(now, usage_db)}
