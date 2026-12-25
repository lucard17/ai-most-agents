"""Reading Claude Code transcripts into the usage database."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections import Counter

from .. import usage as _pkg   # patched names (BUSY_TIMEOUT, scan, ...) are looked up on the package
from .common import _msg, _num, _ts


SYNTHETIC_MODEL = "<synthetic>"   # Claude Code's local placeholders («No response requested.», an API error text): zero usage, not an answer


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
        now_hash = _pkg._head_hash(path, hl) if hl and st.st_size >= off else None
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
            u = _pkg.usage_of(d)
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
    hh = _pkg._head_hash(path, hl) if hl else ""
    if hh is None:
        stats["skipped"] += 1
        return
    con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (path, sid, side, st.st_size, st.st_mtime, newoff, hl, hh, prev, pending, title, atitle))
    stats["read"] += 1
