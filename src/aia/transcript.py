"""aia transcript archive <name|sid> [--dry] | ls [--json] — keep the part of a transcript after its last compaction,
the rest goes into a compressed archive.

A Claude Code transcript is append-only JSONL and grows without bound (a long-lived role: hundreds of megabytes). A
compaction boundary starts a new context: everything before the last `compact_boundary` record is what the model no
longer sees. `archive` moves that prefix into a compressed archive file (`{data}/transcripts/<sid>/…`, zstd when the
zstd binary is installed, else gzip) and leaves the transcript as the tail from the boundary record on. The session
resumes from the tail, the spawn and name readers take `cwd` and the title from it, and the usage database keeps the
statistics it already read (usage.scan: a transcript starting at a boundary is read again from its start, known message
ids deduplicate themselves).

The lifecycle paths (`aia up`, `aia restart run`, `aia close`, `aia tab open`, the background relaunch) call `trim`
after the old process is gone: a transcript whose prefix before the last boundary is at least
`transcript.archive_over_mb` MB big (16; 0 turns it off) is archived without being asked.

Only a session that is not live is archived: the transcript of a running session may be appended at any moment. The
dry run shows what would be cut and where the archive would go, changing nothing.

  aia transcript archive <name|sid> [--dry]
  aia transcript ls [--json]                 the archives under {data}/transcripts: per session its files and sizes

Exit codes: 0 done or nothing to do; 1 refused (live session, no transcript, no boundary, the file changed while read);
2 usage.
"""

from __future__ import annotations

import gzip
import json
import os
import shutil
import stat
import subprocess
import sys
import time

from . import claude, recipe, state

DEFAULT_OVER_MB = 16


def boundary(path: str):
    """(offset, line_no, record) of the last compact_boundary line of a transcript, and the size read; None — no boundary.
    Streams the file: a transcript may be hundreds of megabytes."""
    off = 0
    found = None
    with open(path, "rb") as f:
        for n, raw in enumerate(f, 1):
            if b'"compact_boundary"' in raw:
                try:
                    rec = json.loads(raw)
                except ValueError:
                    rec = None
                if isinstance(rec, dict) and rec.get("type") == "system" and rec.get("subtype") == "compact_boundary":
                    found = (off, n, rec)
            off += len(raw)
    return found, off


def _stamp(rec: dict, fallback: float) -> str:
    ts = rec.get("timestamp") if isinstance(rec, dict) else None
    if isinstance(ts, str) and len(ts) >= 16:
        return ts[:16].replace("-", "").replace(":", "")
    return time.strftime("%Y%m%dT%H%M", time.gmtime(fallback))


def _write_prefix(path: str, offset: int, dest: str) -> str:
    """Compress the first `offset` bytes of `path` into `dest` (+ .zst or .gz); the archive path is returned."""
    if shutil.which("zstd"):
        out = dest + ".zst"
        p = subprocess.Popen(["zstd", "-q", "-3", "-f", "-o", out, "-"], stdin=subprocess.PIPE)
        left = offset
        with open(path, "rb") as f:
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    p.kill()
                    raise OSError("transcript became shorter while reading")
                p.stdin.write(chunk)
                left -= len(chunk)
        p.stdin.close()
        if p.wait() != 0:
            raise OSError("zstd exited with %d" % p.returncode)
        if subprocess.run(["zstd", "-t", "-q", out]).returncode != 0:
            raise OSError("the archive failed zstd -t")
        return out
    out = dest + ".gz"
    left = offset
    with open(path, "rb") as f, gzip.open(out, "wb") as g:
        while left > 0:
            chunk = f.read(min(1 << 20, left))
            if not chunk:
                raise OSError("transcript became shorter while reading")
            g.write(chunk)
            left -= len(chunk)
    return out


def _write_tail(path: str, offset: int, size: int) -> str:
    """The transcript from `offset` on, written to a temporary file beside it, verified and fsynced; its path returned."""
    tmp = path + ".aia-trim-%d" % os.getpid()
    with open(path, "rb") as f, open(tmp, "wb") as g:
        f.seek(offset)
        left = size - offset
        while left > 0:
            chunk = f.read(min(1 << 20, left))
            if not chunk:
                break
            g.write(chunk)
            left -= len(chunk)
        g.flush()
        os.fsync(g.fileno())
    try:
        with open(tmp, "rb") as f:
            first = f.readline()
        rec = json.loads(first)
        if not (isinstance(rec, dict) and rec.get("type") == "system" and rec.get("subtype") == "compact_boundary"):
            raise OSError("the tail does not start at the boundary record")
    except (ValueError, OSError) as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise OSError("tail check failed: %s" % e)
    return tmp


def _cut(path: str, sid: str, st, off: int, n: int, rec: dict) -> str:
    """Write the archive of the prefix before line `n` and replace the transcript with its tail; the archive path is
    returned. Raises OSError; the transcript is left untouched when it changed meanwhile."""
    base = os.path.join(state.data_dir("transcripts", sid), "prefix-%s-to-line%d" % (_stamp(rec, st.st_mtime), n - 1))
    arch = _write_prefix(path, off, base)
    tmp = _write_tail(path, off, st.st_size)
    st3 = os.stat(path)
    if (st3.st_size, st3.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise OSError("the transcript changed during archiving — nothing cut")
    try:
        os.chmod(tmp, stat.S_IMODE(st.st_mode))
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise OSError(str(e))
    state.log("transcript", "archive %s lines 1..%d, %d -> %d bytes, archive %s"
              % (sid, n - 1, st.st_size, st.st_size - off, arch))
    return arch


def archive(arg: str, dry: bool = False, out=None) -> int:
    out = out or sys.stdout
    if claude.UUID.match(arg):
        sid = arg
    else:
        rec = recipe.read(arg) or {}
        sid = rec.get("session_id") if isinstance(rec.get("session_id"), str) else ""
        if not sid:
            print("aia transcript: no recipe with a session id for %r (give the transcript id)" % arg, file=sys.stderr)
            return 1
    path = claude.transcript(sid)
    if not path:
        print("aia transcript: no transcript for %s" % sid, file=sys.stderr)
        return 1
    for row in claude.live():
        if row.get("sessionId") == sid:
            print("aia transcript: %s is live (%s) — close it first" % (sid, row.get("status") or "?"), file=sys.stderr)
            return 1
    st = os.stat(path)
    found, total = boundary(path)
    st2 = os.stat(path)
    if (st.st_size, st.st_mtime_ns) != (st2.st_size, st2.st_mtime_ns) or total != st.st_size:
        print("aia transcript: the transcript changed while reading — try again", file=sys.stderr)
        return 1
    if found is None:
        print("aia transcript: no compact_boundary in the transcript — nothing to cut", file=sys.stderr)
        return 1
    off, n, rec = found
    if off == 0:
        print("aia transcript: the transcript already starts at a boundary — nothing to cut")
        return 0
    stamp = _stamp(rec, st.st_mtime)
    base = os.path.join(state.data_dir("transcripts", sid), "prefix-%s-to-line%d" % (stamp, n - 1))
    if dry:
        print("(dry) cut lines 1..%d (%d bytes) of %s into %s.jsonl.zst or .gz; tail %d bytes from line %d"
              % (n - 1, off, path, base, st.st_size - off, n))
        return 0
    try:
        arch = _cut(path, sid, st, off, n, rec)
    except OSError as e:
        print("aia transcript: %s" % e, file=sys.stderr)
        return 1
    print("%s: %s → %s (lines 1..%d archived); archive: %s"
          % (sid, _size(st.st_size), _size(st.st_size - off), n - 1, arch))
    return 0


def _over_mb(over_mb=None) -> float:
    if over_mb is None:
        try:
            from . import config
            over_mb = (config.load().get("transcript") or {}).get("archive_over_mb", DEFAULT_OVER_MB)
        except Exception:
            over_mb = DEFAULT_OVER_MB
    try:
        return float(over_mb)
    except (TypeError, ValueError):
        return DEFAULT_OVER_MB


def trim(sid: str, over_mb=None, dry: bool = False, known_dead: bool = False):
    """Lifecycle hook: archive the prefix before the last compact_boundary of the session's transcript when the prefix
    is at least `transcript.archive_over_mb` MB big (default 16; 0 turns it off) and the session is not live. Called by
    the paths that have just stopped the old process (known_dead — the live list is not asked again). Returns the
    archive path (with dry: the plan line), None when nothing was done. Never raises."""
    try:
        over = _over_mb(over_mb)
        if over <= 0 or not sid or not claude.UUID.match(sid):
            return None
        limit = int(over * (1 << 20))
        path = claude.transcript(sid)
        if not path:
            return None
        st = os.stat(path)
        if st.st_size < limit:
            return None
        found, total = boundary(path)
        if found is None or total != st.st_size:
            return None
        off, n, rec = found
        if off == 0 or off < limit:
            return None
        if not known_dead:
            for row in claude.live():
                if row.get("sessionId") == sid:
                    return None
        if dry:
            return "dry: %s: %s -> %s, lines 1..%d" % (sid, _size(st.st_size), _size(st.st_size - off), n - 1)
        return _cut(path, sid, st, off, n, rec)
    except Exception:
        return None


def ls(as_json: bool = False, out=None) -> int:
    """The archives under {data}/transcripts: per session its files and sizes (and the session's name from its tail)."""
    out = out or sys.stdout
    root = os.path.join(state.data_dir(), "transcripts")
    rows = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for sid in names:
        d = os.path.join(root, sid)
        if not os.path.isdir(d):
            continue
        files = []
        for fn in sorted(os.listdir(d)):
            try:
                files.append({"name": fn, "bytes": os.path.getsize(os.path.join(d, fn))})
            except OSError:
                pass
        if not files:
            continue
        title = claude.session_title(sid) if claude.UUID.match(sid) else ""
        rows.append({"sid": sid, "title": title, "files": files, "bytes": sum(f["bytes"] for f in files)})
    if as_json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    if not rows:
        print("no archived transcripts")
        return 0
    for r in rows:
        print("%s%s: %d file(s), %s" % (r["sid"], "  " + r["title"] if r["title"] else "", len(r["files"]), _size(r["bytes"])))
        for f in r["files"]:
            print("  %s  %s" % (f["name"], _size(f["bytes"])))
    return 0


def _size(n: int) -> str:
    if n >= 1 << 30:
        return "%.1f GB" % (n / (1 << 30))
    if n >= 1 << 20:
        return "%.1f MB" % (n / (1 << 20))
    return "%.1f KB" % (n / 1024.0)


def main(argv) -> int:
    argv = list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[0] == "ls":
        rest = argv[1:]
        extra = [a for a in rest if a != "--json"]
        if extra:
            print("usage: aia transcript ls [--json]", file=sys.stderr)
            return 2
        return ls("--json" in rest)
    if argv[0] != "archive":
        print("aia transcript: unknown subcommand %r\n\n%s" % (argv[0], __doc__.strip()), file=sys.stderr)
        return 2
    rest = argv[1:]
    dry = "--dry" in rest
    pos = [a for a in rest if a != "--dry"]
    if len(pos) != 1 or pos[0].startswith("-"):
        print("usage: aia transcript archive <name|sid> [--dry]", file=sys.stderr)
        return 2
    return archive(pos[0], dry=dry)
