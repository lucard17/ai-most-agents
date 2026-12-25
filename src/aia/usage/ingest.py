"""Reading the harness rosters other than Claude into the usage database: Codex, mcode, OpenCode V2."""

from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter

from .attribution import CODEX_PREFIX, DEFAULT_CODEX_PROVIDER, DEFAULT_MCODE_PROVIDER, DEFAULT_OPENCODE_PROVIDER, MCODE_PREFIX, OPENCODE_PREFIX, _alias_family, _map_sub, model_provider, model_providers
from .common import _int, _pos, _ts


def _configured_sub(cfg: dict, key: str, default: str) -> tuple:
    """(alias, family) of the subscription `usage.<key>` names (else `default`)."""
    u = cfg.get("usage") if isinstance(cfg.get("usage"), dict) else {}
    alias = u.get(key) if isinstance(u.get(key), str) and u.get(key) else default
    return alias, _alias_family(cfg, alias)


def _event_sub(cfg: dict, model, mp: dict, alias: str, fam: str, mfams: dict) -> tuple:
    """The (provider, family) of one event: the roster's subscription, or the one `usage.model_providers` names for the model."""
    mprov = model_provider(model, mp)
    if mprov:
        return _map_sub(cfg, mprov, (alias, fam), mfams)
    return alias, fam


def _insert_event(con: sqlite3.Connection, mid: str, fpath: str, sess: str, ts: float, gap, waker: str,
                  inp: int, out: int, cw5m: int, cr: int, model, palias, pfam) -> int:
    """One event of a roster reader (no 1h cache writes); known ids are ignored. Returns the rows added (0 or 1)."""
    return con.execute(
        "INSERT OR IGNORE INTO events(mid,file,sid,side,ts,gap,waker,inp,out,cw1h,cw5m,cr,model,provider,family) "
        "VALUES(?,?,?,0,?,?,?,?,?,0,?,?,?,?,?)",
        (mid, fpath, sess, ts, gap, waker, inp, out, cw5m, cr, model[:80] if model else None, palias, pfam)).rowcount


def _codex_sub(cfg: dict) -> tuple:
    """(alias, family) of `usage.codex_provider` (default `codex`): the configured subscription's alias and family."""
    return _configured_sub(cfg, "codex_provider", DEFAULT_CODEX_PROVIDER)


def _read_codex(con: sqlite3.Connection, cfg: dict, stats: Counter) -> None:
    """Read the newest rollout of each Codex role mapped in the bridge's session map (`codex.sessions_root`,
    `codex.sessions_map`) into the same tables: one event per `token_usage_record` (`codex:<response_id>`) under the
    file `codex:<session>`, the role as the file's title, the provider of `usage.codex_provider` (default `codex`) —
    or of the event's model when `usage.model_providers` names it. A record's `input_tokens` include the cached part:
    fresh = input_tokens − cached_input_tokens, cached → cr, cache_write_input_tokens → cw5m, output_tokens → out.
    A rollout whose size and mtime match the recorded file is skipped; known ids are ignored; the gap is from the
    previous event of the session."""
    from .. import codex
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
            palias, pfam = _event_sub(cfg, model, mp, alias, fam, mfams)
            inp = _int(u.get("input_tokens"))
            cached = _int(u.get("cached_input_tokens"))
            stats["events"] += _insert_event(
                con, CODEX_PREFIX + rid, fpath, sess, ts, gap, "codex", max(0, inp - cached),
                _int(u.get("output_tokens")), _int(u.get("cache_write_input_tokens")), cached, model, palias, pfam)
        con.execute("INSERT OR REPLACE INTO files(path,sid,side,size,mtime,offset,head_len,head_hash,prev_ts,pending,"
                    "title,atitle) VALUES(?,?,0,?,?,0,0,'',NULL,NULL,?,NULL)",
                    (fpath, sess, st.st_size, st.st_mtime, role))


def _mcode_sub(cfg: dict) -> tuple:
    """(alias, family) of `usage.mcode_provider` (default `minimax`): the configured subscription's alias and family."""
    return _configured_sub(cfg, "mcode_provider", DEFAULT_MCODE_PROVIDER)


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
        palias, pfam = _event_sub(cfg, model, mp, alias, fam, mfams)
        added = _insert_event(
            con, MCODE_PREFIX + mid, MCODE_PREFIX + sess, sess, at, gap, "mcode", _int(d.get("fresh")), _int(d.get("out")),
            _int(d.get("cache_write")), _int(d.get("cached")), model, palias, pfam)
        stats["events"] += added
        if added:
            last[sess] = at


def _opencode_sub(cfg: dict) -> tuple:
    """(alias, family) of `usage.opencode_provider` (default `opencode`): the configured subscription's alias and
    family."""
    return _configured_sub(cfg, "opencode_provider", DEFAULT_OPENCODE_PROVIDER)


def _read_opencode(con: sqlite3.Connection, cfg: dict, stats: Counter) -> None:
    """Read OpenCode V2 roles (the bridge's session map `opencode.sessions_map`; the V2 database `opencode.db`) into
    the same tables: one event per assistant message with tokens (`opencode:<message id>`) under the file
    `opencode:<session>`, the role as the file's title (so the role page sees it), waker `opencode`, the provider of
    `usage.opencode_provider` (default `opencode`) — or of the event's model when `usage.model_providers` names it.
    V2 tokens: `input` is fresh input, `cache.read` → cr, `cache.write` → cw5m, `output` + `reasoning` → out. Completed
    compaction messages → `compacts` (how = reason). The database is read whole each time; known ids are ignored; a
    message without tokens or time is skipped; the gap is from the previous event of the session."""
    from .. import opencode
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
            palias, pfam = _event_sub(cfg, model, mp, alias, fam, mfams)
            added = _insert_event(
                con, OPENCODE_PREFIX + mid, fpath, sess, ts, gap, "opencode", _int(t.get("input")),
                _int(t.get("output")) + _int(t.get("reasoning")), _int(c.get("write")), _int(c.get("read")),
                model, palias, pfam)
            stats["events"] += added
            if added:
                prev = ts
