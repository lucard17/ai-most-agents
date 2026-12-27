"""Реестр панели в SQLite (panel.db): известные агенты, категории, раскладки, журнал действий. Один файл вместо россыпи json/log.

agents(name, seen, category) — кто когда-либо был жив и не «убран из списка»; category NULL — «Без категории».
categories(name, pos) — порядок категорий; layouts(name, data) — сохранённые раскладки; actions — журнал действий (без текста сообщений и вывода команд).
Старые файлы groups.json / layouts.json при первом запуске переезжают сюда и получают суффикс .migrated.
"""
import hashlib, json, os, threading, time

from . import groups as G

LOCK = threading.RLock()
STATE = os.path.expanduser("~/.local/state/agents-web")


class Conflict(Exception):
    """The categories changed since the caller read them (its rev is stale)."""


def init(c, state_dir=None):
    d = state_dir or STATE
    with LOCK:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS agents(name TEXT PRIMARY KEY, seen INTEGER NOT NULL DEFAULT 0, category TEXT);
            CREATE TABLE IF NOT EXISTS categories(name TEXT PRIMARY KEY, pos INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS layouts(name TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS actions(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT, detail TEXT, rc INTEGER);
            CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        """)
        if "pos" not in [r[1] for r in c.execute("PRAGMA table_info(agents)")]:
            c.execute("ALTER TABLE agents ADD COLUMN pos INTEGER")     # порядок агента в списке (перетаскивание)
        if not c.execute("SELECT v FROM meta WHERE k='migrated'").fetchone():
            _migrate(c, d)
            c.execute("INSERT OR REPLACE INTO meta VALUES('migrated','1')")
            c.commit()


def _migrate(c, d):
    g, l = os.path.join(d, "groups.json"), os.path.join(d, "layouts.json")
    try:
        data = G.validate(json.load(open(g)))
        set_groups(c, data)
        if "rank" in data:                                     # `d` is the state dir; the legacy rank lives in the validated data
            c.execute("UPDATE agents SET pos=NULL")
            for i, a in enumerate(data["rank"]):
                c.execute("INSERT INTO agents(name, seen, pos) VALUES(?,0,?) ON CONFLICT(name) DO UPDATE SET pos=excluded.pos", (a, i))
        c.execute("INSERT OR REPLACE INTO meta VALUES('seeded','1')")
        os.replace(g, g + ".migrated")
    except (OSError, ValueError):
        pass
    try:
        lay = json.load(open(l))
        for n, v in lay.items():
            c.execute("INSERT OR REPLACE INTO layouts VALUES(?,?)", (n, json.dumps(v, ensure_ascii=False)))
        os.replace(l, l + ".migrated")
    except (OSError, ValueError, AttributeError):
        pass


# --- агенты ---------------------------------------------------------------------------------------------------------------
def agents(c):
    with LOCK:
        return {n: {"seen": s, "category": cat} for n, s, cat in c.execute("SELECT name, seen, category FROM agents")}


TOUCH_EVERY = 30      # seconds: `seen` is rewritten no more often than this (a probe every second must not write panel.db)


def touch(c, live_names, seed=(), now=None):
    """Отметить живых. seed (имена сессий, где агенты стоят сейчас) — только пока реестр пуст."""
    t = int(now or time.time())
    with LOCK:
        empty = c.execute("SELECT COUNT(*) FROM agents").fetchone()[0] == 0
        changed = False
        for n in live_names:
            if G.AGENT.match(n or ""):
                cur = c.execute("INSERT INTO agents(name, seen) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET seen=excluded.seen "
                                "WHERE seen < excluded.seen - ?", (n, t, TOUCH_EVERY))
                changed = cur.rowcount > 0 or changed
        if empty:
            for n in seed:
                if G.AGENT.match(n or ""):
                    changed = c.execute("INSERT OR IGNORE INTO agents(name, seen) VALUES(?,0)", (n,)).rowcount > 0 or changed
        if changed:
            c.commit()


def forget(c, name):
    with LOCK:
        n = c.execute("DELETE FROM agents WHERE name=?", (name,)).rowcount
        c.commit()
        return n > 0


# --- категории ------------------------------------------------------------------------------------------------------------
def _rev(order, assign, rank):
    raw = json.dumps([order, assign, rank], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def get_groups(c):
    """The categories with their `rev`: a save that names a stale rev is refused (another tab, a script or the API
    changed them since this caller read them) — the caller re-reads and applies its change to what is here now."""
    with LOCK:
        order = [n for (n,) in c.execute("SELECT name FROM categories ORDER BY pos")]
        assign = {n: cat for n, cat in c.execute("SELECT name, category FROM agents WHERE category IS NOT NULL")}
        rank = [n for (n,) in c.execute("SELECT name FROM agents WHERE pos IS NOT NULL ORDER BY pos")]
    return {"order": order, "assign": assign, "rank": rank, "rev": _rev(order, assign, rank)}


def set_groups(c, d, shown=()):
    """Заменить категории и привязку агентов целиком (в одной транзакции); d проходит проверку groups.validate.
    С `rev` в d — только если с тех пор, как его прочли, категории не менялись (иначе Conflict)."""
    rv = d.get("rev") if isinstance(d, dict) else None
    d = G.validate(d)
    with LOCK:
        if rv is not None and rv != get_groups(c)["rev"]:
            raise Conflict("категории уже изменились в другом месте — перечитайте их и повторите")
        # After the first save only agents the registry knows get a row: a page that has not heard of a forget
        # (its copy of the groups still lists the name) must not bring the forgotten agent back. `shown`: names on the
        # screen right now (a window the registry does not track, e.g. MiniMax Code) may still be placed in a category.
        known = ({n for (n,) in c.execute("SELECT name FROM agents")} | set(shown)) if c.execute("SELECT 1 FROM meta WHERE k='seeded'").fetchone() else None
        if known is not None:
            d = dict(d, assign={a: g for a, g in d["assign"].items() if a in known},
                     **({"rank": [a for a in d["rank"] if a in known]} if "rank" in d else {}))
        c.execute("DELETE FROM categories")
        c.executemany("INSERT INTO categories VALUES(?,?)", [(n, i) for i, n in enumerate(d["order"])])
        c.execute("UPDATE agents SET category=NULL")
        for a, cat in d["assign"].items():
            c.execute("INSERT INTO agents(name, seen, category) VALUES(?,0,?) ON CONFLICT(name) DO UPDATE SET category=excluded.category", (a, cat))
        if "rank" in d:                                        # нет rank — порядок агентов не трогаем (переименование/удаление категории)
            c.execute("UPDATE agents SET pos=NULL")
            for i, a in enumerate(d["rank"]):
                c.execute("INSERT INTO agents(name, seen, pos) VALUES(?,0,?) ON CONFLICT(name) DO UPDATE SET pos=excluded.pos", (a, i))
        c.execute("INSERT OR REPLACE INTO meta VALUES('seeded','1')")
        c.commit()


def seeded(c):
    with LOCK:
        return c.execute("SELECT v FROM meta WHERE k='seeded'").fetchone() is not None


# --- раскладки ------------------------------------------------------------------------------------------------------------
def get_layouts(c):
    with LOCK:
        return {n: json.loads(v) for n, v in c.execute("SELECT name, data FROM layouts ORDER BY rowid")}


def set_layouts(c, d):
    with LOCK:
        c.execute("DELETE FROM layouts")
        c.executemany("INSERT INTO layouts VALUES(?,?)", [(n, json.dumps(v, ensure_ascii=False)) for n, v in d.items()])
        c.commit()


# --- журнал действий ------------------------------------------------------------------------------------------------------
def log(c, kind, name="", detail="", rc=None, now=None):
    with LOCK:
        c.execute("INSERT INTO actions(ts, kind, name, detail, rc) VALUES(?,?,?,?,?)", (int(now or time.time()), kind, name, (detail or "")[:200], rc))
        c.execute("DELETE FROM actions WHERE id <= (SELECT MAX(id) FROM actions) - 2000")
        c.commit()


def recent(c, n=50):
    with LOCK:
        rows = c.execute("SELECT ts, kind, name, detail, rc FROM actions ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return [dict(zip(("ts", "kind", "name", "detail", "rc"), r)) for r in rows]
