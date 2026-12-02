"""Claude Code from the outside: live sessions (`claude agents --json`), transcripts, names, usage, compactions.

`$AIA_CLAUDE` replaces the `claude` binary (tests); `$AIA_PROJECTS` replaces ~/.claude/projects.
"""

from __future__ import annotations

import glob
import json
import os
import re
import subprocess
from typing import List, Optional

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def binary() -> str:
    return os.environ.get("AIA_CLAUDE") or "claude"


def run(args: List[str], timeout: float = 30, cwd: Optional[str] = None, env: Optional[dict] = None,
        env_drop: Optional[List[str]] = None, env_add: Optional[dict] = None) -> subprocess.CompletedProcess:
    """`claude <args>`; without `env` — this process's environment minus the calling session's markers (a session it
    starts must not think it is a child of ours, see freshenv.without_markers). `env_add` — variables to set in the
    started process whatever the environment came from."""
    if env is None:
        from .freshenv import without_markers
        env = without_markers(dict(os.environ), env_drop)
    if env_add:
        env.update(env_add)
    return subprocess.run([binary()] + args, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)


def agents() -> list:
    try:
        out = run(["agents", "--json"], timeout=20).stdout
        data = json.loads(out or "[]")
        return data if isinstance(data, list) else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def live(rows: Optional[list] = None) -> list:
    """Live sessions: entries with a status (a stopped background session has none)."""
    return [r for r in (agents() if rows is None else rows) if r.get("status") is not None]


def by_name(name: str, rows: Optional[list] = None) -> list:
    return [r for r in live(rows) if r.get("name") == name]


def by_sid(sid: str, rows: Optional[list] = None) -> Optional[dict]:
    for r in (agents() if rows is None else rows):
        if r.get("sessionId") == sid:
            return r
    return None


def is_idle(row: dict) -> bool:
    """Interactive: status idle. Background: status idle and its turn is done (`state` done)."""
    if row.get("kind") == "background":
        return row.get("status") == "idle" and row.get("state") == "done"
    return row.get("status") == "idle"


def projects_dir() -> str:
    return os.environ.get("AIA_PROJECTS") or os.path.expanduser("~/.claude/projects")


def transcript(sid: str) -> Optional[str]:
    hits = sorted(glob.glob(os.path.join(projects_dir(), "*", sid + ".jsonl")))
    return hits[0] if hits else None


def _lines(path: str, tail: int = 0):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if tail and size > tail:
                f.seek(size - tail)
                f.readline()
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return
    for line in data.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def session_title(sid: str) -> str:
    """Name of the session (/rename, -n): the last custom-title record of its transcript."""
    path = transcript(sid)
    title = ""
    if path:
        for rec in _lines(path):
            if rec.get("type") == "custom-title" and rec.get("customTitle"):
                title = rec["customTitle"]
    return title


def boundaries(sid: str) -> int:
    path = transcript(sid)
    if not path:
        return 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return sum(1 for line in f if '"compact_boundary"' in line)
    except OSError:
        return 0


def last_usage(path: str, tail: int = 1024 * 1024) -> dict:
    """Last answer with usage: tokens (input + cache read + cache creation), model, unix time, cache ttl (s).

    The ttl follows the last write into the cache (1h or 5m); a turn that only read the cache keeps the previous ttl and
    restarts its clock (`ts`)."""
    out = {"tokens": 0, "model": "", "ts": 0, "ttl": 0}
    for rec in _lines(path, tail):
        msg = rec.get("message") or {}
        u = msg.get("usage") if isinstance(msg, dict) else None
        if not u or not rec.get("timestamp"):
            continue
        out["tokens"] = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (
            u.get("cache_creation_input_tokens") or 0)
        out["model"] = msg.get("model") or out["model"]
        out["ts"] = iso_ts(rec["timestamp"])
        cc = u.get("cache_creation") or {}
        out["ttl"] = 3600 if cc.get("ephemeral_1h_input_tokens") else 300 if cc.get(
            "ephemeral_5m_input_tokens") else out["ttl"] or 3600
    return out


def iso_ts(value: str) -> int:
    import datetime
    try:
        return int(datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def window(tokens: int, model: str, override: int = 0) -> int:
    if override and override > 0:
        return override
    if any(t in (model or "").lower() for t in ("opus", "fable", "mythos")) or tokens > 200_000:
        return 1_000_000
    return 200_000
