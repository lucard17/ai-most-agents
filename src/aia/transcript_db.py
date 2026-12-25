"""aia transcript db archive|ls|verify|extract | aia transcript archive-db — one SQLite file archive of every file
under the Claude Code projects dirs (and the old `{data}/transcripts` .zst archives): zstd-compressed blobs,
deduplicated by sha256, with a file index.

Why: before an old Claude account is wiped, its transcripts (13+ GB of JSONL, tens of thousands of files, sidecars and
tool results) must be kept — and later found, verified and restored without unpacking everything. One database file
`{data}/transcript-archive.db` holds:
  meta(key, value)          schema version, codec preferences
  blobs(sha256 PK, codec, raw_size, data BLOB) — each distinct file body once, compressed (zstd; gzip when no zstd is
                                   available); identical copies (moved sessions leave copies) share one blob
  files(root, rel_path PK, path, sid, kind, raw_size, mtime_ns, sha256, archived_at) — the index: root is a projects
                                   dir (absolute), rel_path its path inside; sid is the session id when the path carries
                                   one (file `<sid>.jsonl`, or a sidecar under `<sid>/`)
Incremental: a file whose size and mtime did not change since the last run is skipped; a changed file gets a new sha
(its stale blob is dropped when no other file refers to it). The archive of a live, growing transcript is the snapshot
of the bytes read at that moment.

Commands:
  aia transcript db archive [--dry] [--root DIR ...] [--level N]   scan the projects dirs (default: every Claude
                                                                    config dir's projects + `{data}/transcripts`)
  aia transcript archive-db ...                                    the same as `db archive`
  aia transcript db ls [--sid SID] [--limit N] [--json]
  aia transcript db verify                                         decompress every blob, check sha256 and index refs
  aia transcript db extract <sid|path> [--to DIR] [--force]        restore bytes exactly under DIR/<rel_path>
                                  [--stdout]                         or one file to stdout

Database path: config `transcript.archive_db` (expanded) or `{data}/transcript-archive.db`.
Exit codes: 0 ok; 1 failures/refusals; 2 usage.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Dict, Iterable, List, Optional, Tuple

from . import claude, config, locks, state

SCHEMA_VERSION = 1
COMPRESS_LEVEL = 3
CODECS = ("zstd", "gzip")


# ── database ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def db_path(cfg: Optional[dict] = None) -> str:
    """The archive database: config `transcript.archive_db` (expanded), else `{data}/transcript-archive.db`."""
    cfg = cfg if cfg is not None else config.load()
    raw = (cfg.get("transcript") or {}).get("archive_db")
    if isinstance(raw, str) and raw.strip():
        return config.expand(raw.strip(), cfg.get("_root") or os.getcwd())
    return os.path.join(state.data_dir(), "transcript-archive.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS blobs (
    sha256 TEXT PRIMARY KEY,
    codec TEXT NOT NULL,
    raw_size INTEGER NOT NULL,
    data BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    root TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    path TEXT NOT NULL,
    sid TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'file',
    raw_size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL,
    archived_at REAL NOT NULL,
    PRIMARY KEY (root, rel_path)
);
CREATE INDEX IF NOT EXISTS files_sid ON files (sid);
CREATE INDEX IF NOT EXISTS files_path ON files (path);
CREATE INDEX IF NOT EXISTS files_sha ON files (sha256);
"""


def _connect(path: str) -> sqlite3.Connection:
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA cache_size=-131072")
    db.executescript(SCHEMA)
    row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    if row is None:
        db.execute("INSERT INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('created_at', ?)", (str(time.time()),))
        db.commit()
    elif str(row[0]) != str(SCHEMA_VERSION):
        db.close()
        raise ValueError("unsupported archive schema version %s (expected %s)" % (row[0], SCHEMA_VERSION))
    return db


# ── compression ───────────────────────────────────────────────────────────────────────────────────────────────────────

def compress_bytes(data: bytes, level: int = COMPRESS_LEVEL) -> Tuple[str, bytes]:
    """(codec, blob): zstd via Python 3.14's stdlib or the zstd binary; gzip when neither is available."""
    try:
        from compression import zstd  # type: ignore
        return "zstd", zstd.compress(data, level=level)
    except ImportError:
        pass
    exe = shutil.which("zstd")
    if exe:
        p = subprocess.run([exe, "-q", "-%d" % int(level), "-c"], input=data, capture_output=True)
        if p.returncode == 0:
            return "zstd", p.stdout
    return "gzip", gzip.compress(data, compresslevel=6)


def decompress_bytes(codec: str, blob: bytes) -> bytes:
    if codec == "zstd":
        try:
            from compression import zstd  # type: ignore
            return zstd.decompress(blob)
        except ImportError:
            exe = shutil.which("zstd")
            if not exe:
                raise ValueError("no zstd decompressor (python 3.14+ or the zstd binary)")
            p = subprocess.run([exe, "-q", "-d", "-c"], input=blob, capture_output=True)
            if p.returncode != 0:
                raise ValueError("zstd -d failed: %s" % p.stderr.decode("utf-8", "replace")[:200])
            return p.stdout
    if codec == "gzip":
        return gzip.decompress(blob)
    raise ValueError("unknown codec %r" % codec)


# ── paths ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def default_roots(cfg: Optional[dict] = None) -> List[str]:
    """Every Claude config dir's projects dir (as `claude.projects_dirs` sees them), plus the legacy compressed
    archives under `{data}/transcripts` when present."""
    out: List[str] = []
    for d in claude.projects_dirs(cfg):
        d = os.path.abspath(os.path.expanduser(d))
        if d not in out:
            out.append(d)
    legacy = os.path.join(state.data_dir(), "transcripts")
    if os.path.isdir(legacy) and os.path.abspath(legacy) not in out:
        out.append(os.path.abspath(legacy))
    return out


def _sid_of(rel_path: str) -> str:
    """The session id a path carries: a `<sid>.jsonl` file name, or a sidecar path under `<sid>/`."""
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    for p in reversed(parts):
        stem = p[:-6] if p.endswith(".jsonl") else p
        if claude.UUID.match(stem):
            return stem
    return ""


def _kind_of(rel_path: str) -> str:
    ext = os.path.splitext(rel_path)[1].lstrip(".").lower()
    return ext or "file"


def _walk_files(roots: Iterable[str]) -> Iterable[Tuple[str, str, str]]:
    """(root, rel_path, path) of every regular file under the roots, sorted; symlinks are skipped."""
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not os.path.islink(os.path.join(dirpath, d)))
            for fn in sorted(filenames):
                p = os.path.join(dirpath, fn)
                if os.path.islink(p) or not os.path.isfile(p):
                    continue
                yield root, os.path.relpath(p, root), p


def _human(n: int) -> str:
    if n >= 1 << 30:
        return "%.2f GB" % (n / float(1 << 30))
    if n >= 1 << 20:
        return "%.1f MB" % (n / float(1 << 20))
    if n >= 1 << 10:
        return "%.1f KB" % (n / 1024.0)
    return "%d B" % n


# ── commands ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def archive(cfg: Optional[dict] = None, roots: Optional[List[str]] = None, db_file: Optional[str] = None,
            dry: bool = False, level: int = COMPRESS_LEVEL, out=None) -> Dict[str, object]:
    """Scan the roots and store every new/changed file into the database; returns the stats dict. `dry` counts and
    prints the plan without touching the database."""
    out = out or sys.stdout
    cfg = cfg if cfg is not None else config.load()
    roots = [os.path.abspath(os.path.expanduser(r)) for r in (roots if roots is not None else default_roots(cfg))]
    db_file = db_file or db_path(cfg)
    t0 = time.time()
    stats: Dict[str, object] = {"roots": roots, "db": db_file, "scanned": 0, "archived": 0, "skipped": 0,
                                "new_blobs": 0, "dedup_hits": 0, "raw_bytes": 0, "blob_bytes": 0,
                                "changed": 0, "dry": bool(dry), "files_total": 0, "raw_total": 0}
    if dry:
        for root in roots:
            for _, rel, path in _walk_files([root]):
                stats["scanned"] = int(stats["scanned"]) + 1
        print("(dry) archive %d file(s) from %d root(s) into %s" % (stats["scanned"], len(roots), db_file))
        for r in roots:
            n = sum(1 for _ in _walk_files([r]))
            print("  %s  %d file(s)" % (r, n))
        print("(dry) nothing written")
        return stats
    try:
        with locks.held("transcript-db", wait=0, what="transcript archive"):
            return _archive_locked(stats, roots, db_file, level, out, t0)
    except locks.Busy:
        print("another archive run is going")
        stats["busy"] = True
        return stats


def _archive_locked(stats, roots, db_file, level, out, t0):
    db = _connect(db_file)
    try:
        existing = {(r, rp): (sz, mt) for r, rp, sz, mt in
                    db.execute("SELECT root, rel_path, raw_size, mtime_ns FROM files")}
        known = {s for (s,) in db.execute("SELECT sha256 FROM blobs")}
        pending = 0
        for root in roots:
            if not os.path.isdir(root):
                print("  skip missing root %s" % root)
                continue
            rcount = rbytes = 0
            for _, rel, path in _walk_files([root]):
                stats["scanned"] = int(stats["scanned"]) + 1
                try:
                    st = os.stat(path)
                    old = existing.get((root, rel))
                    if old is not None and old[0] == st.st_size and old[1] == st.st_mtime_ns:
                        stats["skipped"] = int(stats["skipped"]) + 1
                        continue
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError as e:
                    print("  cannot read %s: %s" % (path, e), file=sys.stderr)
                    continue
                sha = hashlib.sha256(data).hexdigest()
                raw_size = len(data)
                if sha in known:
                    stats["dedup_hits"] = int(stats["dedup_hits"]) + 1
                else:
                    codec, blob = compress_bytes(data, level)
                    db.execute("INSERT OR IGNORE INTO blobs(sha256, codec, raw_size, data) VALUES (?, ?, ?, ?)",
                               (sha, codec, raw_size, sqlite3.Binary(blob)))
                    known.add(sha)
                    stats["new_blobs"] = int(stats["new_blobs"]) + 1
                    stats["blob_bytes"] = int(stats["blob_bytes"]) + len(blob)
                sid = _sid_of(rel)
                db.execute(
                    "INSERT INTO files(root, rel_path, path, sid, kind, raw_size, mtime_ns, sha256, archived_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(root, rel_path) DO UPDATE SET path=excluded.path, sid=excluded.sid, "
                    "kind=excluded.kind, raw_size=excluded.raw_size, mtime_ns=excluded.mtime_ns, "
                    "sha256=excluded.sha256, archived_at=excluded.archived_at",
                    (root, rel, os.path.abspath(path), sid, _kind_of(rel), raw_size, st.st_mtime_ns, sha, time.time()))
                if old is not None:
                    stats["changed"] = int(stats["changed"]) + 1
                stats["archived"] = int(stats["archived"]) + 1
                stats["raw_bytes"] = int(stats["raw_bytes"]) + raw_size
                rcount += 1
                rbytes += raw_size
                pending += 1
                if pending >= 50:
                    db.commit()
                    pending = 0
            print("  %s: +%d file(s), %s" % (root, rcount, _human(rbytes)), flush=True)
        db.commit()
        # drop blobs no file refers to any more (a changed file's old body)
        orphans = db.execute("SELECT count(*), coalesce(sum(length(data)),0) FROM blobs "
                             "WHERE sha256 NOT IN (SELECT DISTINCT sha256 FROM files)").fetchone()
        if orphans and orphans[0]:
            db.execute("DELETE FROM blobs WHERE sha256 NOT IN (SELECT DISTINCT sha256 FROM files)")
            db.commit()
        stats["orphans_removed"] = int(orphans[0]) if orphans else 0
        stats["orphan_bytes"] = int(orphans[1]) if orphans else 0
        stats["files_total"] = db.execute("SELECT count(*) FROM files").fetchone()[0]
        stats["raw_total"] = db.execute("SELECT coalesce(sum(raw_size),0) FROM files").fetchone()[0]
        stats["blobs_total"] = db.execute("SELECT count(*) FROM blobs").fetchone()[0]
        stats["blob_total"] = db.execute("SELECT coalesce(sum(length(data)),0) FROM blobs").fetchone()[0]
    finally:
        db.close()
    stats["db_bytes"] = os.path.getsize(db_file) if os.path.exists(db_file) else 0
    stats["seconds"] = time.time() - t0
    ratio = (stats["raw_total"] / stats["blob_total"]) if stats["blob_total"] else 0
    print("archived %d file(s) (%s raw; %d new blob(s), %d deduplicated, %d changed, %d unchanged skipped)"
          % (stats["archived"], _human(int(stats["raw_bytes"])), stats["new_blobs"], stats["dedup_hits"],
             stats["changed"], stats["skipped"]))
    print("database: %d file(s), %s raw in %d blob(s), %s stored (%.1fx), file %s, %.1fs"
          % (stats["files_total"], _human(int(stats["raw_total"])), stats["blobs_total"],
             _human(int(stats["blob_total"])), ratio, _human(int(stats["db_bytes"])), stats["seconds"]))
    return stats


def ls(db_file: Optional[str] = None, sid: Optional[str] = None, limit: int = 20, as_json: bool = False,
       out=None) -> int:
    out = out or sys.stdout
    db_file = db_file or db_path()
    if not os.path.exists(db_file):
        print("aia transcript db: no archive at %s" % db_file, file=sys.stderr)
        return 1
    db = _connect(db_file)
    try:
        where, args = "", []
        if sid:
            where, args = " WHERE sid = ?", [sid]
        files = db.execute("SELECT count(*), coalesce(sum(raw_size),0) FROM files" + where, args).fetchone()
        blobs = db.execute("SELECT count(*), coalesce(sum(length(data)),0) FROM blobs").fetchone()
        total_blobs_raw = db.execute("SELECT coalesce(sum(raw_size),0) FROM blobs").fetchone()[0]
        if as_json:
            rows = [dict(zip(("root", "rel_path", "path", "sid", "kind", "raw_size", "sha256", "archived_at"), r))
                    for r in db.execute(
                        "SELECT root, rel_path, path, sid, kind, raw_size, sha256, archived_at FROM files"
                        + where + " ORDER BY archived_at DESC, path LIMIT ?", args + [limit])]
            print(json.dumps({"db": db_file, "files": files[0], "raw_bytes": files[1], "blobs": blobs[0],
                              "blob_bytes": blobs[1], "blob_raw_bytes": total_blobs_raw, "rows": rows},
                             ensure_ascii=False))
            return 0
        print("database: %s" % db_file)
        print("files: %d, %s raw in %d blob(s), %s stored (%.1fx)"
              % (files[0], _human(int(files[1])), blobs[0], _human(int(blobs[1])),
                 (int(total_blobs_raw) / float(blobs[1])) if blobs[1] else 0))
        rows = list(db.execute(
            "SELECT rel_path, raw_size, sid, archived_at FROM files" + where
            + " ORDER BY archived_at DESC, path LIMIT ?", args + [limit]))
        for rel, raw_size, rsid, at in rows:
            print("  %-8s %s%s" % (_human(int(raw_size)), rel,
                                   ("  [%s]" % rsid) if rsid and not sid else ""))
        if len(rows) < files[0]:
            print("  … %d more (--limit)" % (files[0] - len(rows)))
        return 0
    finally:
        db.close()


def verify(db_file: Optional[str] = None, out=None) -> int:
    """Check every blob (decompress, sha256, raw_size) and every index reference. Returns 0 when clean, 1 otherwise."""
    out = out or sys.stdout
    db_file = db_file or db_path()
    if not os.path.exists(db_file):
        print("aia transcript db: no archive at %s" % db_file, file=sys.stderr)
        return 1
    db = _connect(db_file)
    bad = 0
    nblobs = nraw = nstored = 0
    try:
        for sha, codec, raw_size, blob in db.execute("SELECT sha256, codec, raw_size, data FROM blobs"):
            nblobs += 1
            nstored += len(blob)
            nraw += int(raw_size)
            try:
                data = decompress_bytes(codec, bytes(blob))
            except Exception as e:
                print("FAIL blob %s: cannot decompress (%s): %s" % (sha[:12], codec, e), file=out)
                bad += 1
                continue
            got = hashlib.sha256(data).hexdigest()
            if len(data) != raw_size or got != sha:
                print("FAIL blob %s: raw_size %d/%d sha %s" % (sha[:12], len(data), raw_size, got[:12]), file=out)
                bad += 1
        missing = db.execute("SELECT count(*) FROM files f LEFT JOIN blobs b ON b.sha256 = f.sha256 "
                             "WHERE b.sha256 IS NULL").fetchone()[0]
        mismatch = db.execute("SELECT count(*) FROM files f JOIN blobs b ON b.sha256 = f.sha256 "
                              "WHERE f.raw_size != b.raw_size").fetchone()[0]
        if missing:
            print("FAIL %d file row(s) refer to a missing blob" % missing, file=out)
            bad += int(missing)
        if mismatch:
            print("FAIL %d file row(s) have a raw_size different from their blob" % mismatch, file=out)
            bad += int(mismatch)
        files, fsizes = db.execute("SELECT count(*), coalesce(sum(raw_size),0) FROM files").fetchone()
    finally:
        db.close()
    if bad:
        print("verify FAILED: %d problem(s); checked %d blob(s), %d file row(s)" % (bad, nblobs, files))
        return 1
    print("verify ok: %d blob(s) (%s stored, %s raw) and %d file row(s) (%s raw)"
          % (nblobs, _human(nstored), _human(nraw), files, _human(int(fsizes))))
    return 0


def extract(arg: str, db_file: Optional[str] = None, to: Optional[str] = None, force: bool = False,
            stdout: bool = False, out=None) -> int:
    """Restore the file(s) of a session id or path from the archive: exact bytes, verified against sha256."""
    out = out or sys.stdout
    db_file = db_file or db_path()
    if not os.path.exists(db_file):
        print("aia transcript db: no archive at %s" % db_file, file=sys.stderr)
        return 1
    db = _connect(db_file)
    try:
        if claude.UUID.match(arg):
            rows = list(db.execute("SELECT files.root, rel_path, path, files.raw_size, files.sha256, codec, data "
                                   "FROM files JOIN blobs ON blobs.sha256 = files.sha256 WHERE sid = ? "
                                   "ORDER BY archived_at DESC, rel_path", (arg,)))
        else:
            norm = os.path.abspath(os.path.expanduser(arg))
            rows = list(db.execute("SELECT files.root, rel_path, path, files.raw_size, files.sha256, codec, data "
                                   "FROM files JOIN blobs ON blobs.sha256 = files.sha256 WHERE path = ? OR rel_path = ?",
                                   (norm, arg)))
            if not rows:
                rows = list(db.execute("SELECT files.root, rel_path, path, files.raw_size, files.sha256, codec, data "
                                       "FROM files JOIN blobs ON blobs.sha256 = files.sha256 "
                                       "WHERE path = ? OR rel_path = ?",
                                       (os.path.expanduser(arg), arg)))
        if not rows:
            print("aia transcript db: nothing matches %r in %s" % (arg, db_file), file=sys.stderr)
            return 1
        if stdout:
            if len(rows) != 1:
                print("aia transcript db: --stdout needs exactly one file (got %d) — give a full path" % len(rows),
                      file=sys.stderr)
                return 2
            _, _, _, raw_size, sha, codec, blob = rows[0]
            data = decompress_bytes(codec, bytes(blob))
            if len(data) != raw_size or hashlib.sha256(data).hexdigest() != sha:
                print("aia transcript db: blob for %s is corrupted" % rows[0][2], file=sys.stderr)
                return 1
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()
            return 0
        dest_root = os.path.abspath(os.path.expanduser(to or "."))
        wrote = 0
        seen = set()  # copies of the same rel_path in two roots: restore the most recently archived one
        for root, rel, path, raw_size, sha, codec, blob in rows:
            if rel in seen:
                continue
            seen.add(rel)
            dest = os.path.join(dest_root, rel)
            if os.path.exists(dest) and not force:
                print("aia transcript db: %s exists — use --force to overwrite" % dest, file=sys.stderr)
                return 1
            data = decompress_bytes(codec, bytes(blob))
            if len(data) != raw_size or hashlib.sha256(data).hexdigest() != sha:
                print("aia transcript db: blob for %s is corrupted" % path, file=sys.stderr)
                return 1
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".aia-extract-%d" % os.getpid()
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, dest)
            wrote += 1
            print("%s → %s" % (path, dest))
        print("extracted %d file(s), %s" % (wrote, _human(sum(int(r[3]) for r in rows))))
        return 0
    finally:
        db.close()


# ── CLI ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def main(argv: List[str]) -> int:
    argv = list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "archive":
        dry, level, roots = False, COMPRESS_LEVEL, []
        i = 0
        while i < len(rest):
            a = rest[i]
            if a == "--dry":
                dry = True
            elif a == "--level" and i + 1 < len(rest) and rest[i + 1].isdigit():
                level = int(rest[i + 1]); i += 1
            elif a == "--root" and i + 1 < len(rest):
                roots.append(rest[i + 1]); i += 1
            else:
                print("usage: aia transcript db archive [--dry] [--level N] [--root DIR ...]", file=sys.stderr)
                return 2
            i += 1
        archive(roots=roots if roots else None, dry=dry, level=max(1, min(19, level)))
        return 0
    if cmd == "ls":
        sid, limit, as_json, i = None, 20, False, 0
        while i < len(rest):
            a = rest[i]
            if a == "--json":
                as_json = True
            elif a == "--sid" and i + 1 < len(rest):
                sid = rest[i + 1]; i += 1
            elif a == "--limit" and i + 1 < len(rest) and rest[i + 1].isdigit():
                limit = int(rest[i + 1]); i += 1
            else:
                print("usage: aia transcript db ls [--sid SID] [--limit N] [--json]", file=sys.stderr)
                return 2
            i += 1
        return ls(sid=sid, limit=limit, as_json=as_json)
    if cmd == "verify":
        if rest:
            print("usage: aia transcript db verify", file=sys.stderr)
            return 2
        return verify()
    if cmd == "extract":
        to, force, stdout, pos, i = None, False, False, [], 0
        while i < len(rest):
            a = rest[i]
            if a == "--force":
                force = True
            elif a == "--stdout":
                stdout = True
            elif a == "--to" and i + 1 < len(rest):
                to = rest[i + 1]; i += 1
            elif a.startswith("-"):
                print("usage: aia transcript db extract <sid|path> [--to DIR] [--force] [--stdout]", file=sys.stderr)
                return 2
            else:
                pos.append(a)
            i += 1
        if len(pos) != 1:
            print("usage: aia transcript db extract <sid|path> [--to DIR] [--force] [--stdout]", file=sys.stderr)
            return 2
        return extract(pos[0], to=to, force=force, stdout=stdout)
    print("aia transcript db: unknown subcommand %r\n\n%s" % (cmd, __doc__.strip()), file=sys.stderr)
    return 2
