"""Claude Code from the outside: live sessions (`claude agents --json`), transcripts, names, usage, compactions.

The main config dir is `~/.claude`; a provider's own `claude/` folder (see providers.claude_dirs) is another Claude Code
config dir with its own sessions and transcripts. `$AIA_CLAUDE` replaces the `claude` binary (tests);
`$AIA_PROJECTS` replaces the projects dirs of all config dirs (one dir, as before).

A session that Claude Code continued in another process (an interactive session moved to the background, `--resume`
creating a new id) has a `continued-in` record at the tail of its transcript naming `continuedInSessionId`. While that
new session is live, the old one is a live process with a stale conversation: it stays in the live lists, marked
`superseded_in` (status "superseded"), and actions (restart, idle compaction, sleep, delivery, wake) leave it alone.
When the new session is not live, the old one is shown and handled as usual. Only the tail of the transcript is read
(`CONTINUED_TAIL` bytes, never the whole file — transcripts can be hundreds of megabytes).
"""

from __future__ import annotations

import glob
import contextlib
import json
import os
import re
import fnmatch
import subprocess
from typing import List, Optional, Tuple

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
CONTINUED_TAIL = 64 * 1024


def binary() -> str:
    return os.environ.get("AIA_CLAUDE") or "claude"


def user_path_dirs() -> List[str]:
    """User tool directories a systemd user unit's PATH lacks: ~/.local/bin and mise's shims — `claude` is a script
    there and needs them (live 20.12: `aia sleep` under the timer saw every live session as closed)."""
    home = os.path.expanduser("~")
    return [os.path.join(home, ".local", "bin"), os.path.join(home, ".local", "share", "mise", "shims")]


def ensure_path(path: str) -> str:
    """`path` (the caller's order kept) with the existing user tool dirs that are missing appended."""
    parts = [p for p in (path or "").split(os.pathsep) if p]
    for d in user_path_dirs():
        if d not in parts and os.path.isdir(d):
            parts.append(d)
    return os.pathsep.join(parts)


def run(args: List[str], timeout: float = 30, cwd: Optional[str] = None, env: Optional[dict] = None,
        env_drop: Optional[List[str]] = None, env_add: Optional[dict] = None,
        program: str = "") -> subprocess.CompletedProcess:
    """`claude <args>`; without `env` — this process's environment minus the calling session's markers (a session it
    starts must not think it is a child of ours, see freshenv.without_markers). `env_add` — variables to set in the
    started process whatever the environment came from. `program`: a launcher (a wrapper that runs claude) instead of
    the claude binary; "" or "claude" — the binary. The child's PATH gains the user tool dirs it lacks
    (`ensure_path`), so a unit's bare PATH still finds `claude` and what its wrappers call."""
    if env is None:
        from .freshenv import without_markers
        env = without_markers(dict(os.environ), env_drop)
    for k, v in (env_add or {}).items():
        if v is None:
            env.pop(k, None)  # a variable that must not be inherited
        else:
            env[k] = v
    env["PATH"] = ensure_path(env.get("PATH", ""))
    return subprocess.run([program if program and program != "claude" else binary()] + args, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env)


def _main_dir() -> str:
    return os.path.expanduser("~/.claude")


def config_dirs(cfg=None) -> List[str]:
    """Every Claude Code config dir: the main `~/.claude` first, then provider dirs (providers.claude_dirs)."""
    from . import providers
    return providers.claude_dirs(cfg)


def _registry_rows(d: str) -> list:
    """Live interactive sessions of the config dir `d` from Claude Code's own session registry
    (`<config dir>/sessions/<pid>.json`): a fresh session is NOT in `claude agents --json` until its first turn, but
    its registry record is written at start — an alive pid with the same process start (`procStart`) is a live session.
    Rows mirror the `agents --json` shape (`_registry: True`); a dead pid, a reused pid or a non-interactive record is
    skipped. Only `interactive` records: background spares live there too but are not user sessions."""
    from . import procs
    out = []
    try:
        names = os.listdir(os.path.join(d, "sessions"))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(d, "sessions", fn), encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("kind") != "interactive":
            continue
        pid, sid = rec.get("pid"), rec.get("sessionId")
        if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(sid, str) or not UUID.match(sid):
            continue
        if not procs.alive(pid):
            continue
        want, got = rec.get("procStart"), procs.start(pid)
        if isinstance(want, str) and want and got and want != got:
            continue  # the pid was reused by another process
        row = {k: rec.get(k) for k in ("pid", "cwd", "startedAt", "sessionId", "name", "status") if rec.get(k) is not None}
        row["kind"] = "interactive"
        row["_dir"] = d
        row["_registry"] = True
        out.append(row)
    return out


_SNAPSHOT: Optional[list] = None


@contextlib.contextmanager
def snapshot():
    """Inside the block every `agents()` call returns one reading taken at entry (a view that asks "is it live?" several
    times pays for `claude agents --json` once). Nested blocks reuse the outer reading."""
    global _SNAPSHOT
    if _SNAPSHOT is not None:
        yield
        return
    _SNAPSHOT = agents()
    try:
        yield
    finally:
        _SNAPSHOT = None


def agents(rows: Optional[list] = None) -> list:
    """Live sessions of every config dir, merged; each row carries `_dir` — the config dir it came from. A provider's
    own dir has its own supervisor: `claude agents --json` runs once per dir with `CLAUDE_CONFIG_DIR`. A fresh
    interactive session that the command does not list yet is taken from the dir's session registry (`_registry`)."""
    if rows is not None:
        return rows
    if _SNAPSHOT is not None:
        return _SNAPSHOT
    out: list = []
    main = os.path.realpath(_main_dir())
    for d in config_dirs():
        env_add = {"CLAUDE_CONFIG_DIR": None if os.path.realpath(d) == main else d}
        try:
            res = run(["agents", "--json"], timeout=20, env_add=env_add)
            data = json.loads(res.stdout or "[]")
        except (OSError, subprocess.SubprocessError, ValueError):
            data = []
        if not isinstance(data, list):
            continue
        for r in data:
            if isinstance(r, dict):
                r = dict(r)
                r["_dir"] = d
                out.append(r)
        seen_pid = {r.get("pid") for r in out if r.get("pid")}
        seen_sid = {r.get("sessionId") for r in out if r.get("sessionId")}
        for r in _registry_rows(d):
            if r["pid"] in seen_pid or r["sessionId"] in seen_sid:
                continue
            out.append(r)
            seen_pid.add(r["pid"])
            seen_sid.add(r["sessionId"])
    return _mark_superseded(out)


def continued_in(sid: str) -> str:
    """The session id the conversation was continued in, or "" — the `continued-in` record at the transcript's tail."""
    if not sid:
        return ""
    path = transcript(sid)
    return _continued_in(path) if path else ""


def _continued_in(path: str) -> str:
    """`continuedInSessionId` of the last `continued-in` record in the tail of a transcript; only the last
    `CONTINUED_TAIL` bytes are read (a transcript can be hundreds of megabytes)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - CONTINUED_TAIL)
            f.seek(start)
            raw = f.read(size - start)
    except OSError:
        return ""
    for line in reversed(raw.split(b"\n")):
        if b"continued-in" not in line:
            continue
        try:
            rec = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("type") == "continued-in":
            return str(rec.get("continuedInSessionId") or "")
    return ""


def _mark_superseded(rows: list) -> list:
    """Live rows whose conversation was continued in another live session carry `superseded_in` (the new session
    id). Only a live target counts: when the new session is gone the old one is shown and handled as usual."""
    live_sids = {r.get("sessionId") for r in rows
                 if isinstance(r, dict) and r.get("status") is not None and r.get("sessionId")}
    for r in rows:
        if not isinstance(r, dict) or r.get("status") is None or r.get("superseded_in"):
            continue
        sid = r.get("sessionId")
        if not sid:
            continue
        new = continued_in(sid)
        if new and new in live_sids:
            r["superseded_in"] = new
    return rows


def stop(row_or_id) -> None:
    """Stop a live session with `claude stop <id>` in its own config dir: a row from `agents()` carries `_dir`; a bare
    id is of the main dir."""
    row = row_or_id if isinstance(row_or_id, dict) else {}
    ident = row.get("id") or (row.get("sessionId") or "")[:8] if row else str(row_or_id or "")
    d = row.get("_dir") if isinstance(row, dict) else ""
    if d:
        env_add = {"CLAUDE_CONFIG_DIR": None if os.path.realpath(d) == os.path.realpath(_main_dir()) else d}
    elif os.environ.get("CLAUDE_CONFIG_DIR"):
        env_add = {"CLAUDE_CONFIG_DIR": None}
    else:
        env_add = None
    run(["stop", ident], timeout=30, env_add=env_add)


def live(rows: Optional[list] = None) -> list:
    """Live sessions: entries with a status (a stopped background session has none)."""
    return [r for r in (agents() if rows is None else rows) if r.get("status") is not None]


def by_name(name: str, rows: Optional[list] = None, include_superseded: bool = False) -> list:
    """Live rows of `name`; a superseded one (continued in another live session) is left out unless asked for."""
    out = [r for r in live(rows) if r.get("name") == name]
    return out if include_superseded else [r for r in out if not r.get("superseded_in")]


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


def busy_why(row: dict) -> str:
    """Why a live row is not idle: the background state (blocked, working) or the interactive status."""
    if row.get("kind") == "background":
        return "background, state %s" % (row.get("state") or "unknown")
    return "status %s" % (row.get("status") or "?")


def projects_dirs(cfg=None) -> List[str]:
    """The transcripts dirs: `$AIA_PROJECTS` (single, as before) or `<config dir>/projects` for every config dir."""
    env = os.environ.get("AIA_PROJECTS")
    if env:
        return [env]
    return [os.path.join(d, "projects") for d in config_dirs(cfg)]


def projects_dir(cfg=None) -> str:
    return projects_dirs(cfg)[0]


def transcripts(sid: str, cfg=None) -> List[Tuple[str, str]]:
    """Every transcript file of a session id, with the config dir it lives in: `[(path, config_dir)]`."""
    if not sid:
        return []
    env = os.environ.get("AIA_PROJECTS")
    if env:
        pairs = [(env, "")]
    else:
        pairs = [(os.path.join(d, "projects"), d) for d in config_dirs(cfg)]
    out: List[Tuple[str, str]] = []
    for pd, cd in pairs:
        for hit in sorted(glob.glob(os.path.join(pd, "*", sid + ".jsonl"))):
            out.append((hit, cd))
    return out


def transcript(sid: str) -> Optional[str]:
    """The transcript of a session id that is alive: the most recently modified one when a copy was left in another
    config dir (a moved session: the old copy in ~/.claude stops growing, the provider dir's copy keeps appending)."""
    hits = transcripts(sid)
    if not hits:
        return None
    try:
        return max(hits, key=lambda p: os.path.getmtime(p[0]))[0]
    except OSError:
        return hits[0][0]


def _lines(path: str, tail: int = 0):
    """JSON records of a transcript, one line at a time: a transcript may be hundreds of megabytes, never read it whole."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if tail and size > tail:
                f.seek(size - tail)
                f.readline()
            for raw in f:
                try:
                    yield json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
    except OSError:
        return


def _tail_lines(path: str, chunk: int = 1 << 20):
    """Raw lines of a file from the last to the first, read backwards in chunks (the last record without a whole read)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            rest = b""
            while pos > 0:
                step = min(chunk, pos)
                pos -= step
                f.seek(pos)
                parts = (f.read(step) + rest).split(b"\n")
                rest = b"" if pos == 0 else parts[0]
                for raw in reversed(parts[1:] if pos else parts):
                    if raw.strip():
                        yield raw
            if rest.strip():
                yield rest
    except OSError:
        return


def _title_of(path: str) -> str:
    """The last custom-title record of a transcript file ("" — none), read from its tail."""
    for raw in _tail_lines(path):
        if b"custom-title" not in raw:
            continue
        try:
            rec = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("type") == "custom-title" and rec.get("customTitle"):
            return str(rec["customTitle"])
    return ""


def session_title(sid: str) -> str:
    """Name of the session (/rename, -n): the last custom-title record of its transcript."""
    path = transcript(sid)
    return _title_of(path) if path else ""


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


# the context window of a session (context spec) -------------------------------------------------------------------------

WINDOW_MIN, WINDOW_MAX = 1000, 10_000_000
SLOT_KEY, MODEL_KEY = "CLAUDE_CODE_MAX_CONTEXT_TOKENS", "ANTHROPIC_MODEL"


def _positive(value) -> int:
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def _window_dir() -> str:
    from . import state
    return os.path.join(state.state_dir(), "window")  # a reader must not create it


def _ends_1m(model: str) -> bool:
    return (model or "").strip().lower().endswith("[1m]")


def _own_values() -> dict:
    """What this process's own environment says about the window: a number and a flag, never the environment itself."""
    return {"slot": _positive(os.environ.get(SLOT_KEY)), "model_1m": _ends_1m(os.environ.get(MODEL_KEY) or "")}


def remember_env(sid: str, pid: Optional[int]) -> None:
    """An in-session hook sees what idle and stats cannot (variables from Claude Code's settings files reach a hook's
    environment, not /proc/<pid>/environ): keep them by session id, with the claude process they belong to (pid and
    start time — a restarted session is another instance). Written only when changed, atomically; never raises."""
    from . import procs, state
    if not UUID.match(sid or ""):
        return
    data = dict(_own_values(), pid=int(pid) if pid else 0, start=procs.start(int(pid)) if pid else "")
    try:
        p = os.path.join(state.state_dir("window"), sid + ".env.json")
        try:
            with open(p, encoding="utf-8") as f:
                if json.load(f) == data:
                    return
        except (OSError, ValueError):
            pass
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def _recall(sid: str, pid: Optional[int]) -> dict:
    """What a hook kept for the session — unless it belongs to another instance of the process (a restart). A pid that
    is the background daemon's cannot tell: the cache then answers as it is."""
    from . import procs
    out = {"slot": 0, "model_1m": False}
    if not UUID.match(sid or ""):
        return out
    try:
        with open(os.path.join(_window_dir(), sid + ".env.json"), encoding="utf-8") as f:
            d = json.load(f)
        if pid and not procs.is_bg_daemon(int(pid)) and d.get("pid") and (
                d.get("pid") != int(pid) or d.get("start") != procs.start(int(pid))):
            return out
        out["slot"] = _positive(d.get("slot"))
        out["model_1m"] = d.get("model_1m") is True
    except (OSError, ValueError, AttributeError):
        pass
    return out


def _under_ceiling(cfg: dict, sid: str, settings: dict, model: str, w: int) -> int:
    """The settings window capped at the model's ceiling, as the launch builder caps it (`launch.ceiling_of`: the
    provider table, or the static rules of an OAuth subscription / plain Claude Code) — Claude Code really runs on the
    ceiling. The launcher comes from the recipe, the model from the session settings, else the observed `model`. No
    known ceiling: the window as is."""
    from . import launch, providers, recipe, session_settings
    try:
        rec = recipe.find_by_sid(sid) or {}
        program = str(rec.get("launcher") or "claude")
        profile = providers.profile_for(program, cfg) or {}
        m = session_settings.model_in(settings) or model
        m = launch.resolve_model(m, profile) if m else ""
        ceil, _src = launch.ceiling_of(cfg, program, profile, m) if m else (None, "")
    except Exception:
        return w
    return min(w, ceil) if ceil else w


def session_window(cfg: dict, sid: str, pid: Optional[int], tokens: int, model: str,
                   own_env: bool = False) -> Tuple[int, str]:
    """(window, source) — the one place that knows a session's context window. First source that answers:
    session (the person's setting) · process (its CLAUDE_CODE_MAX_CONTEXT_TOKENS) · model-1m (a `[1m]` model of its
    process) · config (`context.windows`) · model (the model name rule). (`AIA_CONTEXT_WINDOW`, `idle.window` and the
    `{state}/window/<sid>` file were removed: nothing writes them.) Public entry with the other effective values: `effective.window`.
    `pid` — the session's claude process (None: unknown). `own_env` — the caller is a hook inside the session: its own
    environment (it carries the settings files' env, which beats the launch env) comes before /proc and is kept per
    session id; every other caller (idle, stats) reads /proc and fills the gaps from what a hook kept. A pid that is the
    background daemon's says nothing about the session: only the kept values answer."""
    from . import procs, recipe, session_settings
    settings = session_settings.by_sid(sid)
    w = session_settings.window_in(settings)
    if w:
        return _under_ceiling(cfg, sid, settings, model, w), "session"
    aname = str((recipe.find_by_sid(sid) or {}).get("name") or "") if sid else ""
    asettings = session_settings.agent_layer(aname, cfg)[0] if aname else {}
    w = session_settings.window_in(asettings)
    if w:
        return _under_ceiling(cfg, sid, dict(asettings, **settings), model, w), "agent"
    daemon = bool(pid) and procs.is_bg_daemon(int(pid))
    env = procs.proc_env(int(pid), (SLOT_KEY, MODEL_KEY)) if pid and not daemon else {}
    argv_model = procs.model_arg(int(pid)) if pid and not daemon else ""
    if own_env:
        remember_env(sid, pid)
        own = _own_values()
        kept = {"slot": 0, "model_1m": False}
        slot = own["slot"] or _positive(env.get(SLOT_KEY))
        chosen = argv_model or os.environ.get(MODEL_KEY) or env.get(MODEL_KEY, "")
    else:
        kept = _recall(sid, pid)
        slot = _positive(env.get(SLOT_KEY))
        chosen = argv_model or env.get(MODEL_KEY, "")
    slot = slot or kept["slot"]
    if slot:
        return slot, "process"
    if _ends_1m(chosen) or (not chosen.strip() and kept["model_1m"]):
        return 1_000_000, "model-1m"
    rows = (cfg.get("context") or {}).get("windows") or []
    if model and isinstance(rows, (list, tuple)):
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) >= 2 and fnmatch.fnmatchcase(model, str(row[0])):
                n = _positive(row[1])
                if n:
                    return n, "config"
                break  # the first match answers; an invalid value skips the source
    return window(tokens, model), "model"
