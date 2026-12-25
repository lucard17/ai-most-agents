"""aia usage update|rebuild|report — how much the sessions spend and how often they wake up (usage spec).

Reads Claude Code transcripts (`<projects>/*/*.jsonl`, sub-agents in `<projects>/*/<session>/subagents/*.jsonl`) into a
SQLite file in the plugin's data dir, incrementally: every file keeps a byte offset and a hash of its head, so the next
`update` reads only appended bytes. Only metadata is kept — ids, timestamps, token counts, the session's name and what
woke it; never message text, never a transcript path in any output.

  aia usage update                 read what is new (transcripts and, when configured, the mcode usage journal)
  aia usage rebuild                drop the database and read everything again
  aia usage report [--days N] [--tz ZONE] [--top N] [--json]
  aia usage providers [--days N] [--json]   spend by provider (subscription alias) and by family
  aia usage provider <alias> [--days N] [--json] [--all]   one subscription: models, days, peak / off-peak money
  aia usage compare [--days N] [--json] [--all]   priced models (DeepSeek) by subscription, peak / off-peak money
                                                   (`--all`: the whole period; by default a subscription's anchor date cuts it)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import glob
import hashlib
import json
import os
import re
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict

from . import claude, config, state

SCHEMA_VERSION = 3   # 3: provider (subscription alias) and family per event; 2: model per answer, tool calls and compactions
OLD_VERSIONS = (1, 2)  # migrated in place: history outlives the transcripts it was read from; any other version is rebuilt
# what a token costs against the limit, relative to a plain input token
# ESTIMATES, not a bill: public ratios, with the cache-read weight the owner measured for the current model. Every one
# can be set in the config as usage.weights (keys below).
WEIGHTS = {"inp": 1.0, "out": 5.0, "cw1h": 2.0, "cw5m": 1.25, "cr": 0.05}
WEIGHT_KEYS = {"input": "inp", "output": "out", "cache_write_1h": "cw1h", "cache_write_5m": "cw5m", "cache_read": "cr"}
COMMIT_EVERY = 200  # files read between commits of one update
BUSY_TIMEOUT = 30  # seconds a connection waits for another one before "database is locked"
WAKE = 300        # an idle gap this long (seconds) before an answer is a wake-up
HOUR = 3600       # past this the prompt cache is cold and gets written again
SIX_HOURS = 21600
DAY = 86400
UNNAMED = "(unnamed)"
PERIODS = (7, 14, 30)
COLD_KINDS = ("1-6h", "6-24h", ">=24h", "new-session")
SYNTHETIC_MODEL = "<synthetic>"   # Claude Code's local placeholders («No response requested.», an API error text): zero usage, not an answer

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, sid TEXT, side INTEGER, size INTEGER, mtime REAL,
  offset INTEGER, head_len INTEGER, head_hash TEXT, prev_ts REAL, pending TEXT, title TEXT, atitle TEXT);
CREATE TABLE IF NOT EXISTS events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL,
  waker TEXT, inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER, model TEXT,
  provider TEXT, family TEXT);
CREATE INDEX IF NOT EXISTS ev_file ON events(file);
CREATE INDEX IF NOT EXISTS ev_ts ON events(ts);
CREATE INDEX IF NOT EXISTS ev_sid ON events(sid, ts);
CREATE TABLE IF NOT EXISTS toolcalls(tid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, name TEXT);
CREATE INDEX IF NOT EXISTS tc_file ON toolcalls(file);
CREATE INDEX IF NOT EXISTS tc_sid ON toolcalls(sid, ts);
CREATE TABLE IF NOT EXISTS compacts(cid TEXT PRIMARY KEY, file TEXT, sid TEXT, ts REAL, how TEXT, pre INTEGER, post INTEGER);
CREATE INDEX IF NOT EXISTS cp_file ON compacts(file);
CREATE INDEX IF NOT EXISTS cp_sid ON compacts(sid, ts);
"""


def db_path() -> str:
    return os.path.join(state.data_dir(), "usage.db")


def window_days(cfg: dict | None = None) -> int:
    cfg = cfg if cfg is not None else config.load()
    try:
        return max(1, int(cfg.get("usage", {}).get("days") or 30))
    except (TypeError, ValueError):
        return 30


def weights(cfg: dict | None = None) -> dict:
    """The weights of the share: the defaults, with `usage.weights` of the config on top (a bad value is ignored)."""
    cfg = cfg if cfg is not None else config.load()
    given = cfg.get("usage", {}).get("weights")
    out = dict(WEIGHTS)
    for name, key in WEIGHT_KEYS.items():
        v = given.get(name) if isinstance(given, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v and v != float("inf"):
            out[key] = float(v)
    return out


def _pos(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v and v != float("inf")


class Pricing:
    """What a model costs, from the config (`usage.prices`, `usage.price_aliases`, `usage.peak_utc`): the price key of a
    model name (longest prefix wins, an alias maps a legacy name to the entry it is billed as), the limit-share weights that
    follow the price ratio, and the money of a bucket of tokens with the peak / off-peak rule. A model without a price has
    no key: no money for it, never zero."""

    def __init__(self, cfg: dict | None = None) -> None:
        cfg = cfg if cfg is not None else config.load()
        u = cfg.get("usage", {}) if isinstance(cfg.get("usage"), dict) else {}
        self.prices = {}
        for name, p in (u.get("prices") or {}).items():
            if isinstance(p, dict) and all(_pos(p.get(k)) for k in ("hit", "miss", "out")) and p["miss"] > 0:
                self.prices[str(name).lower()] = {k: float(p[k]) for k in ("hit", "miss", "out")}
        self.prefixes = {n: n for n in self.prices}
        for alias, target in (u.get("price_aliases") or {}).items():
            if isinstance(target, str) and target.lower() in self.prices:
                self.prefixes[str(alias).lower()] = target.lower()
        f = u.get("off_peak_factor", 0.5)
        self.factor = float(f) if _pos(f) else 0.5
        pk = u.get("peak_utc") if isinstance(u.get("peak_utc"), dict) else {}
        self.hours = [(int(a), int(b)) for a, b in (pk.get("hours") or []) if isinstance(a, int) and isinstance(b, int)]
        self.weekdays = {d for d in (pk.get("weekdays") or []) if isinstance(d, int)}
        self._keys: dict = {}

    def key(self, model) -> str:
        """The price key of a model name, '' when the model has no price."""
        if not isinstance(model, str) or not model:
            return ""
        got = self._keys.get(model)
        if got is None:
            m, got = model.lower(), ""
            for pre in sorted(self.prefixes, key=len, reverse=True):
                if m.startswith(pre):
                    got = self.prefixes[pre]
                    break
            self._keys[model] = got
        return got

    def weights(self, key: str, base: dict) -> dict:
        """Limit-share weights: Claude's (`base`) for an unpriced model, the price ratio (a miss token is 1) for a priced one."""
        if not key:
            return base
        p = self.prices[key]
        return {"inp": 1.0, "out": p["out"] / p["miss"], "cw1h": 1.0, "cw5m": 1.0, "cr": p["hit"] / p["miss"]}

    def peak(self, ts: float) -> bool:
        t = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        return t.weekday() in self.weekdays and any(a <= t.hour < b for a, b in self.hours)

    def cost(self, key: str, inp=0, out=0, cr=0, cw=0, ts: float = 0) -> float:
        """USD for the tokens of one answer (or a quarter-hour of them) answered at `ts`."""
        p = self.prices[key]
        usd = (cr * p["hit"] + (inp + cw) * p["miss"] + out * p["out"]) / 1e6
        return usd if self.peak(ts) else usd * self.factor

    def output_cost(self, key: str, out=0, ts: float = 0) -> float:
        """USD of the output tokens only at `ts` (peak / off-peak applied) — the `out` part of `cost`."""
        p = self.prices[key]
        usd = out * p["out"] / 1e6
        return usd if self.peak(ts) else usd * self.factor

    def sql_eq(self, w: dict) -> str:
        """The weighted sum over events as an SQL expression (grouped queries); needs `fam(model)` registered."""
        def one(x):
            return "inp*%r+out*%r+cw1h*%r+cw5m*%r+cr*%r" % (x["inp"], x["out"], x["cw1h"], x["cw5m"], x["cr"])
        if not self.prices:
            return "SUM(inp)*%r+SUM(out)*%r+SUM(cw1h)*%r+SUM(cw5m)*%r+SUM(cr)*%r" % (w["inp"], w["out"], w["cw1h"], w["cw5m"], w["cr"])
        cases = "".join(" WHEN '%s' THEN %s" % (k.replace("'", "''"), one(self.weights(k, w))) for k in sorted(set(self.prefixes.values())))
        return "SUM(CASE fam(model)%s ELSE %s END)" % (cases, one(w))


class Busy(Exception):
    """Another process is updating the database right now."""


def lock_path() -> str:
    return db_path() + ".lock"


@contextlib.contextmanager
def locked(wait: bool = True):
    """The one lock of the database: dropping, recreating and filling it all happen under it, one process at a time."""
    os.makedirs(os.path.dirname(lock_path()), exist_ok=True)
    fd = os.open(lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Busy("another update is running") from None
        yield
    finally:
        os.close(fd)      # closing releases the lock


def safe_error(e: BaseException) -> str:
    """What may be shown of an error: never a file name (it could be a transcript path)."""
    if isinstance(e, OSError):
        return e.strerror or type(e).__name__
    return str(e) if isinstance(e, sqlite3.Error) else type(e).__name__


def connect(fresh: bool = False) -> sqlite3.Connection:
    """Open the database (the caller holds `locked()`): a database of another schema, or a broken one, is dropped; one that
    is merely busy is not — that raises."""
    path = db_path()
    if fresh or _stale_schema(path):
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass
    con = sqlite3.connect(path, timeout=BUSY_TIMEOUT)
    # write-ahead log: a reader (the dashboard page) never waits for a long update, nor the update for a reader
    con.execute("PRAGMA journal_mode=WAL")
    if con.execute("PRAGMA user_version").fetchone()[0] in OLD_VERSIONS:
        _migrate(con)
    con.executescript(SCHEMA)
    con.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)
    return con


def _migrate(con: sqlite3.Connection) -> None:
    """An older version (1 or 2) -> 3 on the spot: the old events stay (their fields unknown so far, NULL; provider and
    family are filled when the session's recipe is known); the new tables are created by SCHEMA and filled from what is
    read from now on. Safe to run again after a crash half way."""
    have = {r[1] for r in con.execute("PRAGMA table_info(events)")}
    for col in ("model", "provider", "family"):
        if col not in have:
            con.execute("ALTER TABLE events ADD COLUMN %s TEXT" % col)
            con.commit()


def _stale_schema(path: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        con = sqlite3.connect(path, timeout=BUSY_TIMEOUT)
        try:
            return con.execute("PRAGMA user_version").fetchone()[0] not in (SCHEMA_VERSION,) + OLD_VERSIONS
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            raise          # somebody is using it: that says nothing about its schema
        return True
    except sqlite3.Error:
        return True


# ---- reading transcripts ------------------------------------------------------------------------------------------

def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _msg(d: dict) -> dict:
    m = d.get("message")
    return m if isinstance(m, dict) else {}


def _num(v) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0 <= v < 1e15 else 0


def classify(d: dict) -> str:
    """What started the turn this user record belongs to."""
    o = d.get("origin")
    kind = o.get("kind") if isinstance(o, dict) else None
    c = _msg(d).get("content")
    if isinstance(c, list) and c and all(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
        return "tool"
    if kind == "human":
        return "user"
    if kind == "peer":
        return "mailbox"
    if kind == "task-notification" or d.get("turnOrigin") == "task_notification":
        return "background"
    if d.get("turnOrigin") == "scheduled" or d.get("wakeupSource"):
        return "timer"
    if d.get("promptSource") == "sdk" or d.get("turnOrigin") == "sdk":
        return "sdk"
    if d.get("turnOrigin") == "human" or d.get("promptSource") in ("typed", "queued"):
        return "user"
    if d.get("isMeta") and isinstance(c, str) and "hook" in c[:200].lower():
        return "hook"
    if d.get("isMeta"):
        return "meta-unknown"
    return "unknown"


def usage_of(d: dict):
    u = _msg(d).get("usage")
    if not isinstance(u, dict):
        return None
    cc = u.get("cache_creation")
    cc = cc if isinstance(cc, dict) else {}
    h1 = _num(cc.get("ephemeral_1h_input_tokens"))
    m5 = _num(cc.get("ephemeral_5m_input_tokens"))
    total = _num(u.get("cache_creation_input_tokens"))
    if total > h1 + m5:       # a total without a split is priced as the long (1h) write
        h1 = total - m5
    return (_num(u.get("input_tokens")), _num(u.get("output_tokens")), h1, m5, _num(u.get("cache_read_input_tokens")))


def _head_hash(path: str, n: int):
    """The hash of the first n bytes, or None when the file is gone or unreadable (it may vanish while we work)."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha1(f.read(n)).hexdigest()
    except OSError:
        return None


def _complete_lines(path: str, off: int, consumed: list):
    """The complete lines after `off`, one by one; consumed[0] counts their bytes. A last line without its newline is
    left for the next run: the writer may be mid-line."""
    with open(path, "rb") as f:
        f.seek(off)
        for raw in f:
            if not raw.endswith(b"\n"):
                return
            consumed[0] += len(raw)
            yield raw


def _tools(con: sqlite3.Connection, d: dict, path: str, sid: str, side: int, tt: float) -> None:
    """The tool calls of an answer: the tool's name only (never the input), once per call id."""
    c = _msg(d).get("content")
    if not isinstance(c, list):
        return
    for b in c:
        if isinstance(b, dict) and b.get("type") == "tool_use":
            tid, name = b.get("id"), b.get("name")
            if isinstance(tid, str) and tid and isinstance(name, str) and name:
                con.execute("INSERT OR IGNORE INTO toolcalls VALUES(?,?,?,?,?,?)", (tid, path, sid, side, tt, name[:64]))


def _compact(con: sqlite3.Connection, d: dict, path: str, sid: str) -> None:
    """A /compact: when, who started it (manual/auto) and the context size before and after; nothing else of it."""
    ts = d.get("timestamp")
    if not isinstance(ts, str):
        return
    try:
        tt = _ts(ts)
    except (ValueError, TypeError):
        return
    meta = d.get("compactMetadata")
    meta = meta if isinstance(meta, dict) else {}
    trig = meta.get("trigger")
    uid = d.get("uuid")
    cid = uid if isinstance(uid, str) and uid else "%s@%r" % (path, tt)
    con.execute("INSERT OR IGNORE INTO compacts VALUES(?,?,?,?,?,?,?)",
                (cid, path, sid, tt, trig[:20] if isinstance(trig, str) else None,
                 _num(meta.get("preTokens")), _num(meta.get("postTokens"))))


def _starts_at_boundary(path: str) -> bool:
    """The file begins with a compact_boundary record: a transcript whose prefix was cut into the archive
    (`aia transcript archive`)."""
    try:
        with open(path, "rb") as f:
            for raw in f:
                if raw in (b"\n", b"\r\n"):
                    continue
                try:
                    rec = json.loads(raw)
                except ValueError:
                    return False
                return (isinstance(rec, dict) and rec.get("type") == "system"
                        and rec.get("subtype") == "compact_boundary")
    except OSError:
        return False
    return False


def scan(con: sqlite3.Connection, path: str, side: int, stats: Counter) -> None:
    try:
        st = os.stat(path)
    except OSError:
        return
    row = con.execute("SELECT size,mtime,offset,head_len,head_hash,prev_ts,pending,title,atitle FROM files WHERE path=?",
                      (path,)).fetchone()
    sid = path.split(os.sep)[-3] if side else os.path.basename(path)[:-6]
    kept_titles = None
    if row:
        size, mtime, off, hl, hh, prev, pending, title, atitle = row
        if st.st_size == size and st.st_mtime == mtime:
            stats["unchanged"] += 1
            return
        now_hash = _head_hash(path, hl) if hl and st.st_size >= off else None
        if hl and st.st_size >= off and now_hash is None:
            stats["skipped"] += 1
            return
        rewritten = st.st_size < off or bool(hl and now_hash != hh)
        if rewritten:
            if st.st_size < off and _starts_at_boundary(path):
                # the prefix went to the archive: what was read stays (history outlives the transcript) and the tail
                # is read again from its start — known message ids deduplicate themselves; the title read before stays
                kept_titles = (title, atitle)
                con.execute("DELETE FROM files WHERE path=?", (path,))
                stats["trimmed"] += 1
            else:   # not an append: what we read from it is no longer true
                for table in ("events", "toolcalls", "compacts"):
                    con.execute("DELETE FROM %s WHERE file=?" % table, (path,))
                con.execute("DELETE FROM files WHERE path=?", (path,))
                stats["rewritten"] += 1
            row = None
    if not row:
        off, prev, pending = 0, None, None
        title, atitle = kept_titles if kept_titles is not None else (None, None)
    consumed = [0]
    lines = _complete_lines(path, off, consumed)
    try:
        for raw in lines:
            raw = raw.rstrip(b"\n")
            if not raw or raw.startswith(b'{"type":"api-request'):
                continue
            if not side and (b'"custom-title"' in raw[:60] or b'"agent-name"' in raw[:60]):
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                ct, an = d.get("customTitle"), d.get("agentName")
                title = ct if isinstance(ct, str) and ct else title
                atitle = an if isinstance(an, str) and an else atitle
                continue
            is_assistant = b'"assistant"' in raw     # a cheap pre-filter; the real type is read from the parsed record
            if not (is_assistant or (not side and (b'"user"' in raw or b"scheduled_task_fire" in raw
                                                    or b"compact_boundary" in raw))):
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            t = d.get("type")
            if t == "system":
                if d.get("subtype") == "scheduled_task_fire" and pending in (None, "tool"):
                    pending = "timer"
                elif d.get("subtype") == "compact_boundary":
                    _compact(con, d, path, sid)
                continue
            if t == "user":
                c = classify(d)
                if pending in (None, "tool"):
                    pending = c
                continue
            if t != "assistant":
                continue
            if _msg(d).get("model") == SYNTHETIC_MODEL:
                continue                       # a local placeholder: not an answer — no event, no gap, no waker consumed
            mid = _msg(d).get("id")
            u = usage_of(d)
            ts = d.get("timestamp")
            if not isinstance(ts, str):
                continue
            try:
                tt = _ts(ts)
            except (ValueError, TypeError):
                continue
            _tools(con, d, path, sid, side, tt)    # before the dedupe: one answer can span several records
            if not u or not isinstance(mid, str) or not mid:
                continue
            gap = None if side or prev is None else tt - prev
            model = _msg(d).get("model")
            model = model[:80] if isinstance(model, str) and model else None
            cur = con.execute("INSERT OR IGNORE INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model) "
                              "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (mid, path, sid, side, tt, gap, pending or "unknown", *u, model))
            stats["events"] += cur.rowcount
            if not side:
                prev = tt
                pending = None
    except OSError:
        return
    end = consumed[0]
    stats["bytes"] += end
    newoff = off + end
    hl = min(4096, newoff)
    hh = _head_hash(path, hl) if hl else ""
    if hh is None:
        stats["skipped"] += 1
        return
    con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (path, sid, side, st.st_size, st.st_mtime, newoff, hl, hh, prev, pending, title, atitle))
    stats["read"] += 1


# ---- provider (subscription alias) and family of a session -------------------------------------------------------

UNKNOWN_PROVIDER = "(unknown)"   # events of a session with no recipe, or whose launcher no provider names
MCODE_PREFIX = "mcode:"
DEFAULT_MCODE_PROVIDER = "minimax"
CODEX_PREFIX = "codex:"
DEFAULT_CODEX_PROVIDER = "codex"
OPENCODE_PREFIX = "opencode:"
DEFAULT_OPENCODE_PROVIDER = "opencode"


def _int(v) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == v and v != float("inf") else 0


def _recipes():
    """({session_id: recipe}, {name: recipe}) of `{data}/recipes/*.json`; a missing folder is empty."""
    from . import recipe
    by_sid, by_name = {}, {}
    try:
        names = sorted(os.listdir(state.data_dir("recipes")))
    except OSError:
        return by_sid, by_name
    for fn in names:
        if not fn.endswith(".json"):
            continue
        rec = recipe.read(fn[:-5])
        if not rec:
            continue
        sid, name = rec.get("session_id"), rec.get("name")
        if isinstance(sid, str) and sid:
            by_sid[sid] = rec
        if isinstance(name, str) and name:
            by_name[name] = rec
    return by_sid, by_name


def _subscription_map(cfg: dict) -> dict:
    """{basename(launcher): (alias, family)} of the config's subscriptions (limits.subscriptions); plain `claude` is
    always there."""
    from . import limits
    m = {}
    try:
        subs = limits.subscriptions(cfg)
    except Exception:
        subs = []
    for s in subs:
        base = os.path.basename(s.get("launcher") or "")
        if base and base not in m:
            m[base] = (s["alias"], s["family"])
    m.setdefault("claude", ("claude", "claude"))
    return m


def _launcher_sub(cfg: dict, program: str, smap: dict | None = None):
    """(alias, family) of a launcher program. `program is None` — a launcher nothing names (like `launcher_unknown`)."""
    from . import providers
    if program is None:
        return None
    smap = smap if smap is not None else _subscription_map(cfg)
    base = os.path.basename(program or "claude") or "claude"
    if base in smap:
        return smap[base]
    prov = base[len("claude-"):] if base.startswith("claude-") and base != "claude-" else base
    fam = providers.family_of(cfg, base)
    return prov, fam


def _provider_of(cfg: dict, sid: str, title, atitle, by_sid: dict, by_name: dict, smap: dict):
    """(alias, family) of a transcript session from its recipe: by session id, else by the role name it carries."""
    rec = by_sid.get(sid)
    if not rec:
        for name in (atitle, title):
            if isinstance(name, str) and name:
                rec = by_name.get(name)
                if rec:
                    break
    if not rec or rec.get("launcher_unknown"):
        return None
    program = rec.get("launcher")
    return _launcher_sub(cfg, program if isinstance(program, str) and program else "claude", smap)


def _dir_subs(cfg: dict, smap: dict) -> list:
    """[(claude config dir, (alias, family))] of the provider folders: the fallback for a session with no recipe (an
    ad-hoc `claude-<provider> -p …` run lands in the provider's own `claude/projects`)."""
    from . import providers
    out = []
    prov = cfg.get("providers") if isinstance(cfg.get("providers"), dict) else {}
    for program in prov.values():
        if not isinstance(program, str) or not providers.provider_name_of(program):
            continue
        sub = _launcher_sub(cfg, program, smap)
        d = providers.claude_dir_for(cfg, program)
        if sub and d:
            d = os.path.normpath(os.path.abspath(os.path.expanduser(d)))
            if all(x[0] != d for x in out):
                out.append((d, sub))
    return out


def _dir_sub(path, dirs: list):
    """The (alias, family) of the provider folder that holds a transcript file, or None (the longest matching folder)."""
    if not isinstance(path, str) or not dirs:
        return None
    p = os.path.normpath(os.path.abspath(path))
    best = None
    for d, sub in dirs:
        if p.startswith(d + os.sep) and (best is None or len(d) > len(best[0])):
            best = (d, sub)
    return best[1] if best else None


def model_providers(cfg: dict | None = None) -> dict:
    """The configured model-name prefix -> subscription alias map (`usage.model_providers`), bad entries dropped."""
    cfg = cfg if cfg is not None else config.load()
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    mp = u.get("model_providers")
    if not isinstance(mp, dict):
        return {}
    return {k: v for k, v in mp.items() if isinstance(k, str) and k and isinstance(v, str) and v}


def model_provider(model, mp: dict) -> str:
    """The subscription alias a model name belongs to (`usage.model_providers`): case-sensitive prefix, longest wins."""
    if not isinstance(model, str) or not model or not mp:
        return ""
    for pre in sorted(mp, key=len, reverse=True):
        if model.startswith(pre):
            return mp[pre]
    return ""


FAMILY_PREFIX = "family:"


def alias_family(cfg: dict, alias: str) -> str:
    """The family of a subscription alias: `providers.family_of` on the alias itself when `limits.providers` names it,
    else on its launcher (`providers` table), else on the name."""
    from . import providers
    lim = (cfg.get("limits") or {}).get("providers") if isinstance(cfg.get("limits"), dict) else None
    if isinstance(lim, dict) and alias in lim:
        return providers.family_of(cfg, alias)
    return providers.family_of(cfg, str(providers.table(cfg).get(alias) or alias))


_alias_family = alias_family


def map_family(cfg: dict, value: str) -> str:
    """The family a `usage.model_providers` value stands for: `family:<name>` is that family, else the alias's family."""
    return value[len(FAMILY_PREFIX):] if value.startswith(FAMILY_PREFIX) else alias_family(cfg, value)


def _map_sub(cfg: dict, value: str, default: tuple, cache: dict) -> tuple:
    """(alias, family) of an event whose model the map names: an alias value is its own subscription; a `family:` value
    gives the family and keeps the default alias only when that is of the same family (else no alias)."""
    if value not in cache:
        fam = map_family(cfg, value)
        if value.startswith(FAMILY_PREFIX):
            cache[value] = (default[0] if default[1] == fam else None, fam)
        else:
            cache[value] = (value, fam)
    return cache[value]


def _resolve_providers(con: sqlite3.Connection, cfg: dict) -> None:
    """Attribute the events that have no provider yet to the subscription of their session's recipe (`provider` = alias,
    `family` = family). A session with no recipe, or one whose launcher nothing names, stays unknown (NULL). Then the
    model map `usage.model_providers` fills in events of another (or no) family: a model prefix names its subscription
    alias; an event whose family already equals the alias's family keeps the provider its launcher gave it — a second
    subscription of the same family (`go-b`) stays itself, while an old `minimax` event on a `go` model is re-attributed
    to `go`."""
    by_sid, by_name = _recipes()
    smap = _subscription_map(cfg)
    meta = {}
    for sid, title, atitle in con.execute("SELECT sid,title,atitle FROM files WHERE side=0"):
        if sid not in meta or (not meta[sid][1] and atitle) or (not meta[sid][0] and title):
            meta[sid] = (title, atitle)
    done = {}
    dirs = _dir_subs(cfg, smap)
    for path, sid in con.execute("SELECT path,sid FROM files").fetchall():
        if isinstance(path, str) and path.startswith((MCODE_PREFIX, CODEX_PREFIX)):
            continue
        if sid not in done:
            title, atitle = meta.get(sid, (None, None))
            done[sid] = _provider_of(cfg, sid, title, atitle, by_sid, by_name, smap)
        sub = done[sid] or _dir_sub(path, dirs)
        if sub:
            con.execute("UPDATE events SET provider=?,family=? WHERE file=? AND provider IS NULL", (sub[0], sub[1], path))
    mp = model_providers(cfg)
    if mp:
        subs: dict = {}
        for (model,) in con.execute("SELECT DISTINCT model FROM events WHERE model IS NOT NULL").fetchall():
            value = model_provider(model, mp)
            if not value:
                continue
            if value not in subs:
                fam = map_family(cfg, value)
                subs[value] = (None if value.startswith(FAMILY_PREFIX) else value, fam)
            alias, fam = subs[value]
            # the map is only a fallback: an event of the map's family keeps the provider its launcher (recipe) gave it;
            # another or no family is re-attributed (to the alias; a `family:` value leaves the alias empty)
            con.execute("UPDATE events SET provider=?,family=? WHERE model=? AND COALESCE(family,'')<>?",
                        (alias, fam, model, fam))


def repair_families(con: sqlite3.Connection, cfg: dict, db: str | None = None) -> int:
    """Rows whose stored `family` disagrees with the family rule of their provider (`providers.family_of`: `go-b/go-b`
    → `go`, an old `claude-ams2/ams2` → `claude`, an identity `l17-devops` → `claude`) get the rule's family. Idempotent. Before the first change the file is
    copied once to `<db>.bak-<date>` (the sqlite backup API). Returns the number of events repaired."""
    todo = [(p, fam, alias_family(cfg, p)) for (p, fam) in
            con.execute("SELECT DISTINCT provider, family FROM events WHERE provider IS NOT NULL").fetchall()]
    todo = [(p, fam, f) for p, fam, f in todo if f and f != fam]
    if not todo:
        return 0
    if db:
        bak = "%s.bak-%s" % (db, dt.date.today().isoformat())
        if not os.path.exists(bak):
            con.commit()
            dst = sqlite3.connect(bak)
            try:
                con.backup(dst)
            finally:
                dst.close()
            os.chmod(bak, 0o600)
    n = 0
    for p, fam, f in todo:
        n += con.execute("UPDATE events SET family=? WHERE provider=? AND family IS ?", (f, p, fam)).rowcount
    return n


def _codex_sub(cfg: dict) -> tuple:
    """(alias, family) of `usage.codex_provider` (default `codex`): the configured subscription's alias and family."""
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    alias = u.get("codex_provider") if isinstance(u.get("codex_provider"), str) and u.get("codex_provider") else DEFAULT_CODEX_PROVIDER
    return alias, _alias_family(cfg, alias)


def _read_codex(con: sqlite3.Connection, cfg: dict, stats: Counter) -> None:
    """Read the newest rollout of each Codex role mapped in the bridge's session map (`codex.sessions_root`,
    `codex.sessions_map`) into the same tables: one event per `token_usage_record` (`codex:<response_id>`) under the
    file `codex:<session>`, the role as the file's title, the provider of `usage.codex_provider` (default `codex`) —
    or of the event's model when `usage.model_providers` names it. A record's `input_tokens` include the cached part:
    fresh = input_tokens − cached_input_tokens, cached → cr, cache_write_input_tokens → cw5m, output_tokens → out.
    A rollout whose size and mtime match the recorded file is skipped; known ids are ignored; the gap is from the
    previous event of the session."""
    from . import codex
    smap = codex.session_map(codex.map_path(cfg))
    if not smap:
        return
    root = codex.sessions_root(cfg)
    alias, fam = _codex_sub(cfg)
    mp = model_providers(cfg)
    mfams: dict = {}
    for role, sess in sorted(smap.items()):
        path = codex.find_rollout(sess, root)
        if not path:
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        fpath = CODEX_PREFIX + sess
        row = con.execute("SELECT size, mtime FROM files WHERE path=?", (fpath,)).fetchone()
        if row and row[0] == st.st_size and row[1] == st.st_mtime:
            continue
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            continue
        last = con.execute("SELECT MAX(ts) FROM events WHERE sid=? AND file=?", (sess, fpath)).fetchone()
        prev = last[0] if last and last[0] is not None else None
        recs = []
        for ln in raw.splitlines():
            if b'"token_usage_record"' not in ln:
                continue
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("type") != "token_usage_record":
                continue
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            rid, at = p.get("response_id"), d.get("timestamp")
            u = p.get("usage") if isinstance(p.get("usage"), dict) else None
            if not isinstance(rid, str) or not rid or not isinstance(at, str) or not u:
                continue
            try:
                ts = _ts(at)
            except ValueError:
                continue
            recs.append((ts, rid, p.get("model") if isinstance(p.get("model"), str) and p.get("model") else None, u))
        recs.sort(key=lambda r: (r[0], r[1]))
        for ts, rid, model, u in recs:
            gap = None if prev is None else ts - prev
            prev = ts
            palias, pfam = alias, fam
            mprov = model_provider(model, mp)
            if mprov:
                palias, pfam = _map_sub(cfg, mprov, (alias, fam), mfams)
            inp = _int(u.get("input_tokens"))
            cached = _int(u.get("cached_input_tokens"))
            cur = con.execute(
                "INSERT OR IGNORE INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
                "VALUES(?,?,?,0,?,?,?,?,?,0,?,?,?,?,?)",
                (CODEX_PREFIX + rid, fpath, sess, ts, gap, "codex", max(0, inp - cached),
                 _int(u.get("output_tokens")), _int(u.get("cache_write_input_tokens")), cached,
                 model[:80] if model else None, palias, pfam))
            stats["events"] += cur.rowcount
        con.execute("INSERT OR REPLACE INTO files(path,sid,side,size,mtime,offset,head_len,head_hash,prev_ts,pending,"
                    "title,atitle) VALUES(?,?,0,?,?,0,0,'',NULL,NULL,?,NULL)",
                    (fpath, sess, st.st_size, st.st_mtime, role))


def _mcode_sub(cfg: dict) -> tuple:
    """(alias, family) of `usage.mcode_provider` (default `minimax`): the configured subscription's alias and family."""
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    alias = u.get("mcode_provider") if isinstance(u.get("mcode_provider"), str) and u.get("mcode_provider") else DEFAULT_MCODE_PROVIDER
    return alias, _alias_family(cfg, alias)


def _read_mcode(con: sqlite3.Connection, cfg: dict, stats: Counter) -> None:
    """Read the mcode usage journal (`usage.mcode_journal`, JSONL written by the bridge's Stop hook; a line holds at,
    role, model, session, message, fresh, cached, cache_write, out) into the same tables: one event per message id
    (`mcode:<message>`) under the file `mcode:<session>`, the role as the file's title (so the role pages see it), the
    provider of `usage.mcode_provider` — or of the event's model when `usage.model_providers` names it. The whole
    journal is read each time; known ids are skipped, so an append adds only the new events; the gap of the first event
    of a session is NULL."""
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    path = u.get("mcode_journal") if isinstance(u.get("mcode_journal"), str) else ""
    if not path:
        return
    try:
        with open(os.path.expanduser(path), "rb") as f:
            raw = f.read()
    except OSError:
        return
    alias, fam = _mcode_sub(cfg)
    mp = model_providers(cfg)
    mfams: dict = {}
    recs = []
    for ln in raw.splitlines():
        if not ln.strip():
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        mid, sess, at = d.get("message"), d.get("session"), d.get("at")
        if not isinstance(mid, str) or not mid or not isinstance(sess, str) or not sess or not _pos(at):
            continue
        recs.append((float(at), mid, sess, d))
    recs.sort(key=lambda r: (r[0], r[1]))
    roles = {}
    for at, mid, sess, d in recs:
        role = d.get("role") if isinstance(d.get("role"), str) and d.get("role") else "mcode"
        roles[sess] = role
    for sess, role in roles.items():
        con.execute("INSERT OR REPLACE INTO files(path,sid,side,size,mtime,offset,head_len,head_hash,prev_ts,pending,"
                    "title,atitle) VALUES(?,?,0,0,0,0,0,'',NULL,NULL,?,NULL)", (MCODE_PREFIX + sess, sess, role))
    last = {}
    for at, mid, sess, d in recs:
        if sess not in last:
            row = con.execute("SELECT MAX(ts) FROM events WHERE sid=? AND file=?", (sess, MCODE_PREFIX + sess)).fetchone()
            last[sess] = row[0] if row and row[0] is not None else None
        prev = last[sess]
        gap = None if prev is None else at - prev
        model = d.get("model") if isinstance(d.get("model"), str) and d.get("model") else None
        palias, pfam = alias, fam
        mprov = model_provider(model, mp)
        if mprov:
            palias, pfam = _map_sub(cfg, mprov, (alias, fam), mfams)
        cur = con.execute(
            "INSERT OR IGNORE INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
            "VALUES(?,?,?,0,?,?,?,?,?,0,?,?,?,?,?)",
            (MCODE_PREFIX + mid, MCODE_PREFIX + sess, sess, at, gap, "mcode", _int(d.get("fresh")), _int(d.get("out")),
             _int(d.get("cache_write")), _int(d.get("cached")), model[:80] if model else None, palias, pfam))
        stats["events"] += cur.rowcount
        if cur.rowcount:
            last[sess] = at


def _opencode_sub(cfg: dict) -> tuple:
    """(alias, family) of `usage.opencode_provider` (default `opencode`): the configured subscription's alias and
    family."""
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    alias = (u.get("opencode_provider") if isinstance(u.get("opencode_provider"), str) and u.get("opencode_provider")
             else DEFAULT_OPENCODE_PROVIDER)
    return alias, _alias_family(cfg, alias)


def _read_opencode(con: sqlite3.Connection, cfg: dict, stats: Counter) -> None:
    """Read OpenCode V2 roles (the bridge's session map `opencode.sessions_map`; the V2 database `opencode.db`) into
    the same tables: one event per assistant message with tokens (`opencode:<message id>`) under the file
    `opencode:<session>`, the role as the file's title (so the role page sees it), waker `opencode`, the provider of
    `usage.opencode_provider` (default `opencode`) — or of the event's model when `usage.model_providers` names it.
    V2 tokens: `input` is fresh input, `cache.read` → cr, `cache.write` → cw5m, `output` + `reasoning` → out. Completed
    compaction messages → `compacts` (how = reason). The database is read whole each time; known ids are ignored; a
    message without tokens or time is skipped; the gap is from the previous event of the session."""
    from . import opencode
    smap = opencode.session_map(opencode.map_path(cfg))
    if not smap:
        return
    alias, fam = _opencode_sub(cfg)
    mp = model_providers(cfg)
    mfams: dict = {}
    for role, sess in sorted(smap.items()):
        if not opencode.db_session(cfg, sess):
            continue
        msgs = opencode.db_messages(cfg, sess)
        if msgs is None:
            continue
        fpath = OPENCODE_PREFIX + sess
        con.execute("INSERT OR REPLACE INTO files(path,sid,side,size,mtime,offset,head_len,head_hash,prev_ts,pending,"
                    "title,atitle) VALUES(?,?,0,0,0,0,0,'',NULL,NULL,?,NULL)", (fpath, sess, role))
        row = con.execute("SELECT MAX(ts) FROM events WHERE sid=? AND file=?", (sess, fpath)).fetchone()
        prev = row[0] if row and row[0] is not None else None
        recs = []
        for m in msgs:
            mid, d = m.get("id"), m.get("data") if isinstance(m.get("data"), dict) else {}
            if not isinstance(mid, str) or not mid:
                continue
            if m.get("type") == "assistant":
                if not isinstance(d.get("tokens"), dict):
                    continue
            elif m.get("type") == "compaction":
                if d.get("status") not in (None, "completed"):
                    continue
            else:
                continue
            tm = d.get("time") if isinstance(d.get("time"), dict) else {}
            tms = tm.get("created") if m.get("type") == "compaction" else (tm.get("completed") or tm.get("created"))
            if not (_pos(tms) and tms > 0):
                tms = m.get("time_created")
            if not (_pos(tms) and tms > 0):
                continue
            recs.append((float(tms) / 1000.0, mid, m.get("type"), d))
        recs.sort(key=lambda r: (r[0], r[1]))
        for ts, mid, typ, d in recs:
            if typ == "compaction":
                how = "auto" if d.get("reason") == "auto" else "manual"
                con.execute("INSERT OR IGNORE INTO compacts VALUES(?,?,?,?,?,?,?)",
                            (OPENCODE_PREFIX + mid, fpath, sess, ts, how, None, None))
                continue
            gap = None if prev is None else ts - prev
            t = d.get("tokens") if isinstance(d.get("tokens"), dict) else {}
            c = t.get("cache") if isinstance(t.get("cache"), dict) else {}
            mo = d.get("model") if isinstance(d.get("model"), dict) else {}
            model = mo.get("id") if isinstance(mo.get("id"), str) and mo.get("id") else None
            palias, pfam = alias, fam
            mprov = model_provider(model, mp)
            if mprov:
                palias, pfam = _map_sub(cfg, mprov, (alias, fam), mfams)
            cur = con.execute(
                "INSERT OR IGNORE INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
                "VALUES(?,?,?,0,?,?,?,?,?,0,?,?,?,?,?)",
                (OPENCODE_PREFIX + mid, fpath, sess, ts, gap, "opencode", _int(t.get("input")),
                 _int(t.get("output")) + _int(t.get("reasoning")), _int(c.get("write")), _int(c.get("read")),
                 model[:80] if model else None, palias, pfam))
            stats["events"] += cur.rowcount
            if cur.rowcount:
                prev = ts


def update(rebuild: bool = False, days: int | None = None, wait: bool = True, only_if_stale: bool = False,
           progress=None) -> Counter:
    """Read what is new, the whole run under the database lock. Another update running: wait for it, or with
    `wait=False` raise Busy. `only_if_stale`: after the lock is taken, do nothing unless the database is still of an
    unknown version (another process may have rebuilt it while this one waited). `progress(done, total)`, when given, is
    called before the first file and after each one (files, not bytes)."""
    with locked(wait):
        if only_if_stale and db_state() != "stale":
            return Counter()
        return _update(rebuild, days, progress)


def _update(rebuild: bool, days: int | None, progress=None) -> Counter:
    cfg = config.load()
    days = days or window_days(cfg)
    con = connect(fresh=rebuild)
    stats: Counter = Counter()
    since = state.now() - days * DAY
    known = {r[0] for r in con.execute("SELECT path FROM files")}
    cand = set(known)
    for root in claude.projects_dirs(cfg):
        for pat in (os.path.join(root, "*", "*.jsonl"), os.path.join(root, "*", "*", "subagents", "*.jsonl")):
            for f in glob.glob(pat):
                if f in known:
                    continue
                try:
                    if os.path.getmtime(f) >= since:
                        cand.add(f)
                except OSError:
                    pass
    try:
        if progress:
            progress(0, len(cand))
        for n, f in enumerate(sorted(cand), 1):
            try:
                scan(con, f, 1 if (os.sep + "subagents" + os.sep) in f else 0, stats)
            except sqlite3.Error:
                raise                    # the database itself: that is not one bad file
            except Exception:            # one transcript the reader cannot take must not stop the rest
                stats["skipped"] += 1
            if n % COMMIT_EVERY == 0:
                con.commit()             # readers see the numbers grow during a long first build
            if progress:
                progress(n, len(cand))
        stats["repaired"] = repair_families(con, cfg, db_path())
        _resolve_providers(con, cfg)
        _read_mcode(con, cfg, stats)
        _read_codex(con, cfg, stats)
        _read_opencode(con, cfg, stats)
        con.commit()
    finally:
        con.close()
    stats["checked"] = len(cand)
    return stats


# ---- the numbers --------------------------------------------------------------------------------------------------

def parse_tz(spec: str | None):
    """'' or 'local' — the machine's zone; 'UTC'; '+03:00' / '-0530'; else an IANA name (needs zoneinfo)."""
    s = (spec or "").strip()
    if s.lower() in ("", "local"):
        return None
    if s.upper() in ("UTC", "Z"):
        return dt.timezone.utc
    if s[0] in "+-" and s[1:].replace(":", "").isdigit():
        digits = s[1:].replace(":", "")
        h, m = int(digits[:2]), int(digits[2:4] or 0)
        off = dt.timedelta(hours=h, minutes=m)
        return dt.timezone(-off if s[0] == "-" else off)
    try:
        from zoneinfo import ZoneInfo
    except ImportError:
        raise ValueError("IANA zone names need Python 3.9+; available here: local, UTC, +HH:MM (got %r)" % s) from None
    try:
        return ZoneInfo(s)
    except Exception:
        raise ValueError("unknown time zone %r (use local, UTC, +HH:MM or an IANA name)" % s)


def tz_label(spec: str | None, tz) -> str:
    if tz is None:
        return "local"
    return (spec or "").strip() or str(tz)


def weighted(inp=0, out=0, cw1h=0, cw5m=0, cr=0, w: dict | None = None) -> float:
    w = w or WEIGHTS
    return inp * w["inp"] + out * w["out"] + cw1h * w["cw1h"] + cw5m * w["cw5m"] + cr * w["cr"]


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
    from . import limits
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


# ---- the page of one role -----------------------------------------------------------------------------------------

PAGE_SIZE = 100
BUCKET = 900          # seconds: the spend is summed per quarter of an hour in SQL, then folded into days and hours of the zone
CTX_SESSIONS = 6      # sessions drawn in the context-growth chart
CTX_POINTS = 120      # points per session in it
TOP = 50              # rows of the session and sub-agent tables
CTX = "(inp+cw1h+cw5m+cr)"
SUMS = "SUM(inp),SUM(out),SUM(cw1h),SUM(cw5m),SUM(cr)"


def db_state(path: str | None = None) -> str:
    """'missing', 'ok', 'old' (the previous version: the next update migrates it in place), 'stale' (an unknown version: it
    is to be rebuilt). Read-only: asking never creates the file; a database that is merely busy is 'ok'."""
    path = path or db_path()
    if not os.path.exists(path):
        return "missing"
    try:
        uri = "file:%s?mode=ro" % path.replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        con = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT)
        try:
            v = con.execute("PRAGMA user_version").fetchone()[0]
            return "ok" if v == SCHEMA_VERSION else "old" if v in OLD_VERSIONS else "stale"
        finally:
            con.close()
    except sqlite3.OperationalError as e:
        return "ok" if ("locked" in str(e) or "busy" in str(e)) else "stale"
    except sqlite3.Error:
        return "stale"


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


# ---- command line -------------------------------------------------------------------------------------------------

def _tz_from_config(cfg: dict, flag: str | None):
    spec = flag if flag is not None else (cfg.get("usage", {}).get("tz") or "")
    return spec, parse_tz(spec)


def _fmt_dur(sec) -> str:
    if sec is None:
        return "-"
    sec = int(sec)
    if sec >= 3600:
        return "%.1fh" % (sec / 3600)
    return "%dm" % (sec // 60)


def _text(rep: dict, top: int) -> str:
    lines = ["usage, last %d days (zone: %s). share = ESTIMATED weighted tokens of all sessions (weights: usage.weights); wakes = answers after >= 5 min idle;"
             " cold = cache written after >= 1 h idle or at a session start; cost_usd = money of priced models (parents + sub-agents);"
             " off%% = off-peak share by weighted tokens (`usage.peak_utc`)" % (rep["days"], rep["tz"]), ""]
    lines.append("%-30s %7s %6s %6s %6s %9s %10s %9s %6s" % ("role", "share%", "wakes", ">=1h", ">=6h", "cold n", "med.idle", "cost_usd", "off%"))
    for r in rep["roles"][:top]:
        cost = None
        if "cost_usd" in r or "cost_usd_subagents" in r:
            cost = r.get("cost_usd", 0.0) + r.get("cost_usd_subagents", 0.0)
        lines.append("%-30s %7.1f %6d %6d %6d %9d %10s %9s %6.1f" % (
            r["role"][:30], r["share_pct"], r["wakes"], r["wakes_1h"], r["wakes_6h"], r["cold_n"],
            _fmt_dur(r["median_idle"]), ("%.4f" % cost) if cost is not None else "-", r["offpeak_share_pct"]))
    lines += ["", "by role and provider:", "%-28s %-16s %7s %7s %12s %8s %9s %6s %-18s" % (
        "role", "provider", "reqs", "subs", "tokens", "share%", "cost_usd", "off%", "limit%")]
    for r in rep["roles"][:top]:
        for p in r.get("providers") or []:
            toks = sum(p["tokens"].values()) + sum(p["subagent_tokens"].values())
            lp = p.get("limit_pct") or {}
            lpt = " ".join("%s:%.2f" % (k, v) for k, v in lp.items()) or "-"
            lines.append("%-28s %-16s %7d %7d %12d %8.1f %9s %6.1f %-18s" % (
                r["role"][:28], p["provider"][:16], p["requests"], p["subagent_requests"], toks, p["share_pct"],
                ("%.4f" % p["cost_usd"]) if "cost_usd" in p else "-", p["offpeak_share_pct"], lpt))
    t = rep["total"]
    lines += ["", "wake causes: " + ", ".join("%s %d" % kv for kv in sorted(t["causes"].items(), key=lambda kv: -kv[1])),
              "cold writes: " + ", ".join("%s %d (%.1f%% of limit)" % (k, v["n"], v["share_pct"])
                                          for k, v in t["cold"].items()),
              "peak/off-peak answers: %d / %d, sub-agents: %d / %d (%.1f%% off-peak by weighted tokens)" % (
                  t["peak_requests"], t["offpeak_requests"], t["peak_subagent_requests"],
                  t["offpeak_subagent_requests"], t["offpeak_share_pct"])]
    if "cost_usd" in t or "cost_usd_subagents" in t:
        lines.append("money: USD %.4f (sub-agents %.4f)" % (t.get("cost_usd", 0.0), t.get("cost_usd_subagents", 0.0)))
    return "\n".join(lines)


def _providers_text(rep: dict) -> str:
    lines = ["usage by provider, last %d days. share = ESTIMATED weighted tokens of all sessions (weights: usage.weights);"
             " subagents count in the provider's share and in a separate column; off%% = off-peak share (`usage.peak_utc`)" % rep["days"], "",
             "%-20s %-14s %7s %8s %9s %8s %9s %6s" % ("provider", "family", "share%", "requests", "subagents", "sessions", "cost_usd", "off%")]
    for r in rep["providers"]:
        lines.append("%-20s %-14s %7.1f %8d %9d %8d %9s %6.1f" % (
            r["provider"][:20], r["family"][:14], r["share_pct"], r["requests"], r["subagent_requests"], r["sessions"],
            ("%.4f" % r["cost_usd"]) if "cost_usd" in r else "-", r["offpeak_share_pct"]))
    t = rep["total"]
    lines += ["", "total: %d requests, %d subagents, %d sessions%s" % (
        t["requests"], t["subagent_requests"], t["sessions"],
        (", USD %.4f" % t["cost_usd"]) if "cost_usd" in t else ""),
        "peak/off-peak answers: %d / %d, sub-agents: %d / %d (%.1f%% off-peak by weighted tokens)" % (
            t["peak_requests"], t["offpeak_requests"], t["peak_subagent_requests"],
            t["offpeak_subagent_requests"], t["offpeak_share_pct"])]
    if rep["families"]:
        lines.append("families: " + ", ".join("%s %.1f%%" % (f["family"], f["share_pct"]) for f in rep["families"]))
    return "\n".join(lines)


def _provider_text(rep: dict) -> str:
    lines = ["provider %s (family %s), last %d days: %d answers (+%d sub-agents), %d sessions, share %.1f%%%s" % (
        rep["provider"], rep["family"], rep["days"], rep["requests"], rep["subagent_requests"], rep["sessions"],
        rep["share_pct"], (", USD %.4f" % rep["cost_usd"]) if "cost_usd" in rep else "")]
    if "cost_usd" in rep:
        lines.append("  peak: %d answers, USD %.4f; off-peak: %d answers, USD %.4f (%.1f%% off-peak)" % (
            rep["peak_requests"] + rep["peak_subagent_requests"], rep["peak_cost_usd"],
            rep["offpeak_requests"] + rep["offpeak_subagent_requests"], rep["offpeak_cost_usd"],
            rep["offpeak_share_pct"]))
    else:
        lines.append("  peak: %d answers; off-peak: %d answers (%.1f%% off-peak by weighted tokens)" % (
            rep["peak_requests"] + rep["peak_subagent_requests"],
            rep["offpeak_requests"] + rep["offpeak_subagent_requests"], rep["offpeak_share_pct"]))
    lines += ["", "%-28s %8s %8s %9s %9s %9s" % ("model", "answers", "subagents", "cost_usd", "peak_usd", "off_usd")]
    for m in rep["models"]:
        lines.append("%-28s %8d %8d %9s %9s %9s" % (
            m["model"][:28], m["requests"], m["subagent_requests"],
            ("%.4f" % m["cost_usd"]) if "cost_usd" in m else "-",
            ("%.4f" % m["peak_cost_usd"]) if "cost_usd" in m else "-",
            ("%.4f" % m["offpeak_cost_usd"]) if "cost_usd" in m else "-"))
    if rep["by_day"]:
        lines += ["", "%-12s %8s %8s %8s %9s" % ("day (UTC)", "answers", "subagents", "sessions", "cost_usd")]
        for d in rep["by_day"]:
            day = dt.datetime.fromtimestamp(d["day"], dt.timezone.utc).strftime("%Y-%m-%d")
            lines.append("%-12s %8d %8d %8d %9s" % (
                day, d["requests"], d["subagent_requests"], d["sessions"],
                ("%.4f" % d["cost_usd"]) if "cost_usd" in d else "-"))
    return "\n".join(lines)


def _compare_text(rep: dict) -> str:
    lines = ["priced models by subscription, last %d days: USD at the model's peak price, off-peak x factor (`usage.peak_utc`)" % rep["days"], "",
             "%-14s %-22s %7s %6s %11s %9s %9s %9s %9s %9s" % (
                 "provider", "model", "answers", "subs", "tokens", "USD", "USD peak", "USD off", "$/answer", "$/1k tok")]
    for p in rep["providers"]:
        for m in p["models"]:
            toks = sum(m["tokens"].values())
            lines.append("%-14s %-22s %7d %6d %11d %9.4f %9.4f %9.4f %9.5f %9.6f" % (
                p["provider"][:14], m["model"][:22], m["requests"], m["subagent_requests"], toks, m["cost_usd"],
                m["peak"]["cost_usd"], m["offpeak"]["cost_usd"], m["cost_per_request"], m["cost_per_1k_tokens"]))
    t = rep["total"]
    lines += ["", "total: %d answers (+%d sub-agents), USD %.4f (peak %.4f, off-peak %.4f)" % (
        t["requests"], t["subagent_requests"], t["cost_usd"], t["peak"]["cost_usd"], t["offpeak"]["cost_usd"])]
    return "\n".join(lines)


def main(argv: list) -> int:
    cmd = argv[0] if argv else ""
    rest = argv[1:]
    if cmd in ("update", "rebuild") and not rest:
        try:
            s = update(rebuild=cmd == "rebuild")
        except (sqlite3.Error, OSError) as e:
            print("aia usage: %s" % safe_error(e), file=sys.stderr)
            return 1
        print("%s: files checked %d, unchanged %d, read %d, rewritten %d, trimmed %d, skipped %d, bytes read %d, new events %d" % (
            cmd, s["checked"], s["unchanged"], s["read"], s["rewritten"], s["trimmed"], s["skipped"], s["bytes"], s["events"]))
        if s["repaired"]:
            print("repaired family of %d events" % s["repaired"])
        return 0
    if cmd == "providers":
        days, as_json, i = 14, False, 0
        try:
            while i < len(rest):
                if rest[i] == "--json":
                    as_json = True
                elif rest[i] == "--days" and i + 1 < len(rest):
                    days = int(rest[i + 1])
                    i += 1
                else:
                    raise ValueError(rest[i])
                i += 1
        except ValueError as e:
            print("aia usage providers: bad argument %s" % e, file=sys.stderr)
            return 2
        if not os.path.exists(db_path()):
            print("aia usage: no database yet — run `aia usage update` first", file=sys.stderr)
            return 1
        con = sqlite3.connect(db_path(), timeout=BUSY_TIMEOUT)
        try:
            rep = providers_view(con, days)
        finally:
            con.close()
        print(json.dumps(rep, indent=1) if as_json else _providers_text(rep))
        return 0
    if cmd in ("provider", "compare"):
        days, as_json, allow_all, i, alias = 14, False, False, 0, None
        try:
            while i < len(rest):
                if rest[i] == "--json":
                    as_json = True
                elif rest[i] == "--all":
                    allow_all = True
                elif rest[i] == "--days" and i + 1 < len(rest):
                    days = int(rest[i + 1])
                    i += 1
                elif cmd == "provider" and alias is None and not rest[i].startswith("-"):
                    alias = rest[i]
                else:
                    raise ValueError(rest[i])
                i += 1
            if cmd == "provider" and not alias:
                raise ValueError("<alias>")
        except ValueError as e:
            print("aia usage %s: bad argument %s" % (cmd, e), file=sys.stderr)
            return 2
        if not os.path.exists(db_path()):
            print("aia usage: no database yet — run `aia usage update` first", file=sys.stderr)
            return 1
        anch = {}
        if not allow_all:
            try:
                from . import limits
                anch = limits.anchors(config.load())
            except Exception:
                anch = {}
        con = sqlite3.connect(db_path(), timeout=BUSY_TIMEOUT)
        try:
            if cmd == "provider":
                rep = provider_view(con, alias, days, anchor=anch.get(alias))
            else:
                rep = compare_view(con, days, anchors=anch)
        finally:
            con.close()
        print(json.dumps(rep, indent=1) if as_json else (_provider_text(rep) if cmd == "provider" else _compare_text(rep)))
        return 0
    if cmd == "report":
        cfg = config.load()
        days, top, tzflag, as_json, i = 14, 25, None, False, 0
        try:
            while i < len(rest):
                if rest[i] == "--json":
                    as_json = True
                elif rest[i] in ("--days", "--tz", "--top") and i + 1 < len(rest):
                    if rest[i] == "--days":
                        days = int(rest[i + 1])
                    elif rest[i] == "--top":
                        top = int(rest[i + 1])
                    else:
                        tzflag = rest[i + 1]
                    i += 1
                else:
                    raise ValueError(rest[i])
                i += 1
            spec, tz = _tz_from_config(cfg, tzflag)
        except ValueError as e:
            print("aia usage report: bad argument %s" % e, file=sys.stderr)
            return 2
        if not os.path.exists(db_path()):
            print("aia usage: no database yet — run `aia usage update` first", file=sys.stderr)
            return 1
        con = sqlite3.connect(db_path(), timeout=BUSY_TIMEOUT)
        try:
            rep = compute(con, days, tz, spec, cfg=cfg)
        finally:
            con.close()
        print(json.dumps(rep, indent=1) if as_json else _text(rep, top))
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2
