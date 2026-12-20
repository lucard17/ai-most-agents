"""Codex (`codex`) roles: entries of the ai-most wake list with `adapter = "codex"`.

A `codex` role is not a Claude session: no Claude transcript, no `claude agents --json` row. Its launch line is the
entry's `args` — `-C <dir>` (the directory the role runs in), `-m <model>` and Codex's own flags. The session id the
bridge maps for the role (`{state}/adapters/codex-sessions.json`, written by the session's own first hook when it speaks
to the bridge with `AIMOST_ROLE`) is resumed with `codex resume <id>`; a role without one opens a new conversation.
The role's tmux window runs `codex` from PATH (the user's wrapper carries the proxy and the node PATH) with
`AIMOST_ROLE=<role>` in its environment. A live role is a tmux window named after it whose pane runs `codex`; the turn
state comes from the tail of the session rollout `~/.codex/sessions/…/rollout-*<id>.jsonl` (`task_started` — busy,
`task_complete`/`turn_aborted` — idle).

Sources: wake list `~/.config/aimost/wake.list` (env `AIA_CODEX_WAKE_LIST`, config `codex.wake_list`), session map
(env `AIA_CODEX_SESSIONS`, config `codex.sessions_map`), rollouts (env `AIA_CODEX_ROOT`, config `codex.sessions_root`).
Read-only; nothing here raises for a missing source.
"""

from __future__ import annotations

import datetime
import glob
import json
import os
import re
import shlex
import time
from typing import List, Optional, Tuple

from . import config, terminal

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
COMMAND = "codex"
DEFAULT_WAKE_LIST = "~/.config/aimost/wake.list"
DEFAULT_SESSIONS = "~/.local/state/aimost/adapters/codex-sessions.json"
DEFAULT_ROOT = "~/.codex/sessions"
TAIL = 64 * 1024
TAIL_CAP = 1024 * 1024
STALE = 600
# flags with a value in an entry's args: -C/-m are read out for the TUI launch line
VALUE_FLAGS = {"-C", "--cd", "-m", "--model", "-c", "--config", "-p", "--profile", "--sandbox", "-s",
               "--ask-for-approval", "-a", "--enable", "--disable", "--color", "--output-last-message", "-o",
               "--output-schema", "--input-file", "--image", "-i", "--model-provider", "--add-dir"}


def _expand(raw: str, cfg: Optional[dict]) -> str:
    c = cfg if cfg is not None else config.load()
    return config.expand(raw, c.get("_root") or os.getcwd())


def wake_list_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_CODEX_WAKE_LIST")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("codex") or {}).get("wake_list") or DEFAULT_WAKE_LIST)
    return _expand(raw, c)


def map_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_CODEX_SESSIONS")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("codex") or {}).get("sessions_map") or DEFAULT_SESSIONS)
    return _expand(raw, c)


def sessions_root(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_CODEX_ROOT")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("codex") or {}).get("sessions_root") or DEFAULT_ROOT)
    return _expand(raw, c)


def _without_window_override(flags: List[str]) -> List[str]:
    """`flags` without a `-c/--config model_context_window=...` pair (a session window override replaces it)."""
    out: List[str] = []
    i = 0
    while i < len(flags):
        a = flags[i]
        nxt = flags[i + 1] if i + 1 < len(flags) else None
        if a in ("-c", "--config") and nxt is not None and str(nxt).startswith("model_context_window="):
            i += 2
            continue
        if (a.startswith("--config=") and a.split("=", 1)[1].startswith("model_context_window=")) or \
                (a.startswith("-c") and len(a) > 2 and a[2:].lstrip("=").startswith("model_context_window=")):
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def _split_args(args: List[str]) -> Tuple[str, str, List[str]]:
    """(cwd, model, TUI flags) of an entry's args: `-C`/`--cd` and `-m`/`--model` are read out, the rest kept."""
    cwd = model = ""
    tui: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        flag, val, has = a, None, False
        if a.startswith("--") and "=" in a:
            flag, val = a.split("=", 1)
            has = True
        elif a.startswith("-C") and len(a) > 2:
            flag, val, has = "-C", a[2:], True
        elif a.startswith("-m") and len(a) > 2:
            flag, val, has = "-m", a[2:], True
        if flag in VALUE_FLAGS:
            if not has:
                if i + 1 >= len(args):
                    i += 1
                    continue
                val, i = args[i + 1], i + 2
            else:
                i += 1
            if flag in ("-C", "--cd"):
                cwd = val or ""
                continue
            if flag in ("-m", "--model"):
                model = val or ""
                continue
            tui += [flag] + ([val] if val is not None else [])
            continue
        tui.append(a)
        i += 1
    return cwd, model, tui


def roles(cfg: Optional[dict] = None) -> dict:
    """{role: {"cwd", "model", "args", "tui"}} for the wake-list entries with `adapter = "codex"` ({} — unreadable)."""
    try:
        import tomllib
        with open(wake_list_path(cfg), "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError, ImportError):
        return {}
    entries = data.get("entry") if isinstance(data, dict) else None
    out = {}
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or e.get("adapter") != "codex":
            continue
        name = e.get("name")
        if not isinstance(name, str) or not NAME.match(name):
            continue
        raw = e.get("args")
        args = [str(a) for a in raw if isinstance(a, (str, int, float))] if isinstance(raw, list) else []
        cwd, model, tui = _split_args(args)
        out.setdefault(name, {"cwd": cwd, "model": model, "args": args, "tui": tui})
    return out


def role(cfg: Optional[dict], name: str) -> Optional[dict]:
    return roles(cfg).get(name)


def session_map(path: Optional[str] = None) -> dict:
    """{role: session id} written by the bridge when the role's session first speaks to it."""
    try:
        with open(path or map_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(d, dict) else {}


def session_id(name: str, path: Optional[str] = None) -> Optional[str]:
    return session_map(path).get(name) or None


def role_of_session(sid: str, path: Optional[str] = None) -> str:
    if not sid:
        return ""
    for r, s in session_map(path).items():
        if s == sid:
            return r
    return ""


def calling_role(cfg: Optional[dict] = None) -> str:
    """The role of a Codex shell: `AIMOST_ROLE` names it (set when the session starts); "" outside."""
    r = os.environ.get("AIMOST_ROLE") or ""
    return r if r and NAME.match(r) and role(cfg, r) is not None else ""


def calling_session_id(cfg: Optional[dict] = None) -> str:
    """The session id of the calling session: `CLAUDE_CODE_SESSION_ID`, or in a Codex session the one the bridge
    maps for `AIMOST_ROLE` ("" — neither)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if sid:
        return sid
    r = calling_role(cfg)
    return (session_id(r) or "") if r else ""


# The wake-up skill as Codex names it in its skill catalog (`ai-most-agents:wake-up` on this machine): Codex skills
# are invoked by a `$` mention, not a slash command.
WAKE_SKILL = "$ai-most-agents:wake-up"
DEFAULT_SUBMIT = ("enter",)


def config_path() -> str:
    """Codex's config file: `AIA_CODEX_CONFIG`, else `$CODEX_HOME/config.toml`, else `~/.codex/config.toml`."""
    env = os.environ.get("AIA_CODEX_CONFIG")
    if env:
        return os.path.expanduser(env)
    return os.path.join(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"), "config.toml")


def submit_keys(cfg: Optional[dict] = None) -> List[str]:
    """The composer's submit key names from `tui.keymap.composer.submit` in Codex's config (default `["enter"]`)."""
    try:
        import tomllib
        with open(config_path(), "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError, ImportError):
        return list(DEFAULT_SUBMIT)
    node = data
    for k in ("tui", "keymap", "composer"):
        node = node.get(k) if isinstance(node, dict) else None
    raw = node.get("submit") if isinstance(node, dict) else None
    if isinstance(raw, str) and raw:
        return [raw]
    if isinstance(raw, (list, tuple)) and raw:
        return [str(x) for x in raw]
    return list(DEFAULT_SUBMIT)


def launch_argv(cfg: Optional[dict], name: str, entry: Optional[dict] = None, model: str = "",
                extra=()) -> List[str]:
    """`codex [-C <dir>] [-m <m>] --no-daemon <flags>`, or `codex resume -C <dir> [-m <m>] --no-daemon <flags> <id>`
    when the role is mapped. `--no-daemon` keeps the TUI from attaching to the shared managed app-server daemon: a
    turn and its hooks would run in that daemon's environment (no `AIMOST_ROLE`, another proxy) instead of the
    window's."""
    entry = entry if entry is not None else (role(cfg, name) or {})
    from . import session_settings
    settings = session_settings.codex_of(name)
    sid = session_id(name)
    m = model or session_settings.model_in(settings) or entry.get("model") or ""
    cwd = entry.get("cwd") or ""
    flags = [str(a) for a in (entry.get("tui") or [])] + list(extra or ())
    if "--no-daemon" not in flags:
        flags = ["--no-daemon"] + flags
    w = session_settings.window_in(settings)
    if w:
        flags = _without_window_override(flags) + ["-c", "model_context_window=%d" % w]
    opts: List[str] = []
    if cwd:
        opts += ["-C", cwd]
    if m:
        opts += ["-m", m]
    opts += flags
    if sid:
        return ["codex", "resume"] + opts + [sid]
    return ["codex"] + opts


def windows(cfg: dict, name: str) -> List[dict]:
    """Live tmux windows named `name` whose pane runs `codex`: [{tsession, wid, pid, pane}] (browser views skipped)."""
    adapter = terminal.get("tmux", cfg)
    out = adapter.run(["list-windows", "-a", "-F",
                       "#{session_name}\t#{window_id}\t#{window_name}\t#{pane_pid}\t#{pane_current_command}\t#{pane_id}"]) or ""
    out_list = []
    for ln in out.splitlines():
        p = (ln.split("\t") + ["", "", "", "", "", ""])[:6]
        if p[0].startswith("view-") or p[2] != name or p[4] not in (COMMAND, "node"):
            continue
        try:
            pid = int(p[3])
        except ValueError:
            pid = 0
        out_list.append({"tsession": p[0], "wid": p[1], "pid": pid, "pane": p[5]})
    return out_list


def open_tab(cfg: dict, name: str, argv: List[str], wd: str) -> Tuple[Optional[str], str]:
    """(error, tmux target): the role's window in its tmux session, in `wd`, running `argv` with `AIMOST_ROLE`."""
    from . import tab
    adapter = tab.pick_adapter(cfg)
    target = tab.mux_session(cfg, name)
    cmd = "cd %s && exec %s" % (shlex.quote(wd), shlex.join(["env", "AIMOST_ROLE=" + name] + [str(a) for a in argv]))
    err = adapter.open_tab(target, name, wd, cmd)
    return (err or None), target


def wait_live(cfg: dict, name: str, timeout: float) -> Optional[str]:
    end = time.time() + timeout
    while True:
        if windows(cfg, name):
            return None
        if time.time() >= end:
            return "codex did not appear in a tmux window within %d s — look at the tab (login? hooks? launch error?)" % timeout
        time.sleep(min(1.0, max(timeout, 0.02)))


# rollouts ------------------------------------------------------------------------------------------------------------

def find_rollout(sid: Optional[str], root: Optional[str] = None) -> Optional[str]:
    """Newest rollout file of session `sid` under the Codex sessions root, else None."""
    if not sid:
        return None
    pat = os.path.join(glob.escape(root or sessions_root()), "*", "*", "*", "rollout-*%s*.jsonl" % glob.escape(sid))
    hits = glob.glob(pat)
    if not hits:
        hits = glob.glob(os.path.join(glob.escape(root or sessions_root()), "**", "rollout-*%s*.jsonl" % glob.escape(sid)),
                         recursive=True)
    return max(hits, key=lambda p: os.path.getmtime(p)) if hits else None


def _tail_lines(path: str) -> Tuple[List[str], float]:
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        n = TAIL
        while True:
            f.seek(max(0, size - n))
            data = f.read(n)
            lines = data.decode("utf-8", "replace").splitlines()
            if size <= n or n >= TAIL_CAP or len(lines) > 1:
                break
            n *= 2
    return lines, os.path.getmtime(path)


def _parse(ln: str):
    try:
        v = json.loads(ln)
        return v if isinstance(v, dict) else None
    except ValueError:
        return None


def _rev_lines(path: str, chunk: int = TAIL):
    """Lines of a file from last to first, read backwards in chunks (the file is never read whole)."""
    with open(path, "rb") as f:
        f.seek(0, 2)
        pos = f.tell()
        tail = b""
        while pos > 0:
            n = min(chunk, pos)
            pos -= n
            f.seek(pos)
            parts = (f.read(n) + tail).split(b"\n")
            tail = parts[0]
            for ln in reversed(parts[1:]):
                if ln:
                    yield ln
        if tail:
            yield tail


def _turn_record(d: dict) -> Optional[dict]:
    """A rollout record as a Claude-like record for the Stop-hook checks (assistant text, tool calls, a question)."""
    typ = d.get("type")
    p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
    if typ == "response_item":
        pt = p.get("type")
        if pt == "message" and p.get("role") == "assistant":
            content = p.get("content")
            blocks = [{"type": "text", "text": b.get("text")} for b in content
                      if isinstance(b, dict) and isinstance(b.get("text"), str)] if isinstance(content, list) else []
            if blocks:
                return {"type": "assistant", "message": {"content": blocks}}
        if pt in ("function_call", "custom_tool_call"):
            name = p.get("name")
            if isinstance(name, str) and name:
                return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name}]}}
    if typ == "event_msg" and p.get("type") == "item_completed":
        it = p.get("item") if isinstance(p.get("item"), dict) else {}
        itype = str(it.get("type") or "").lower()
        if "requestuserinput" in itype or "request_user_input" in itype:
            return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "request_user_input"}]}}
    return None


def turn_records(path: Optional[str]) -> List[dict]:
    """Claude-like records of the last Codex turn (from the last `event_msg/task_started` on), read backwards from
    the end of the rollout: assistant messages, tool calls, a `request_user_input` question."""
    if not path:
        return []
    out: List[dict] = []
    try:
        for raw in _rev_lines(path):
            d = _parse(raw.decode("utf-8", "replace"))
            if not d:
                continue
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            if d.get("type") == "event_msg" and p.get("type") == "task_started":
                break
            rec = _turn_record(d)
            if rec:
                out.append(rec)
    except OSError:
        return []
    out.reverse()
    return out


STATUS_MARKERS = (b'"task_started"', b'"task_complete"', b'"turn_aborted"', b'"token_count"',
                  b'"turn_context"', b'"token_usage_record"')


def rollout_status(path: Optional[str], now: Optional[float] = None) -> dict:
    """{status, idle, model, tokens, window} from a rollout, scanning backwards until the facts are found: the
    nearest turn event (task_started → busy while the file is fresh; task_complete/turn_aborted → idle; it may be
    megabytes behind the end in a long turn), model from the last turn_context / token_usage_record, tokens — the
    context of the last token_count (`last_token_usage.total_tokens`, else input + output: input already includes
    cached), window — its `model_context_window`."""
    none = {"status": None, "idle": None, "model": None, "tokens": None, "window": None}
    if not path:
        return none
    try:
        mtime = os.path.getmtime(path)
        age = max(0, int((now if now is not None else time.time()) - mtime))
        out = dict(none)
        seen_status = False
        for raw in _rev_lines(path):
            if not any(m in raw for m in STATUS_MARKERS):
                continue
            d = _parse(raw.decode("utf-8", "replace"))
            if not d:
                continue
            typ = d.get("type")
            p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            if typ == "turn_context" and out["model"] is None:
                m = p.get("model")
                if isinstance(m, str) and m:
                    out["model"] = m
            elif typ == "token_usage_record" and out["model"] is None:
                m = p.get("model")
                if isinstance(m, str) and m:
                    out["model"] = m
            elif typ == "event_msg":
                pt = p.get("type")
                if pt == "token_count":
                    info = p.get("info") if isinstance(p.get("info"), dict) else {}
                    if out["window"] is None:
                        w = info.get("model_context_window")
                        if not isinstance(w, (int, float)) or isinstance(w, bool) or w <= 0:
                            w = p.get("model_context_window")
                        if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
                            out["window"] = int(w)
                    if out["tokens"] is None:
                        u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else {}
                        tot = u.get("total_tokens")
                        if isinstance(tot, (int, float)) and not isinstance(tot, bool) and tot >= 0:
                            out["tokens"] = int(tot)
                        else:
                            nums = [u.get(k) for k in ("input_tokens", "output_tokens")]
                            nums = [v for v in nums if isinstance(v, (int, float)) and not isinstance(v, bool)]
                            if nums:
                                out["tokens"] = int(sum(nums))
                elif not seen_status and pt == "task_started":
                    seen_status = True
                    out["status"] = "busy" if age <= STALE else None
                    out["idle"] = None
                elif not seen_status and pt in ("task_complete", "turn_aborted"):
                    seen_status = True
                    out["status"] = "idle"
                    out["idle"] = age
            if seen_status and out["model"] is not None and out["tokens"] is not None:
                break
        return out
    except OSError:
        return none


def _event_ts(v) -> Optional[int]:
    """The unix second of an event's ISO timestamp ("2026-12-19T20:24:42.582Z"); None for anything else."""
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.datetime.fromisoformat(v.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()
    return int(d.timestamp())


def rollout_limits(path: Optional[str]) -> dict:
    """The account's rate limits as the newest `event_msg/token_count` of a rollout saw them:
    {at, limit_id, limit_name, primary, secondary, credits, plan_type} ({} when the rollout has none).
    `primary`/`secondary` are {used_percent, window_minutes, resets_at} for the plan's account-wide windows."""
    if not path:
        return {}
    try:
        lines, mtime = _tail_lines(path)
    except OSError:
        return {}
    for ln in reversed(lines):
        d = _parse(ln)
        if not d or d.get("type") != "event_msg":
            continue
        p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        if p.get("type") != "token_count":
            continue
        rl = p.get("rate_limits")
        if not isinstance(rl, dict):
            continue
        out = {"at": _event_ts(d.get("timestamp")) or int(mtime)}
        for k in ("limit_id", "limit_name", "primary", "secondary", "credits", "plan_type"):
            if k in rl:
                out[k] = rl[k]
        return out
    return {}


def status(name: str, now: Optional[float] = None) -> Tuple[str, str]:
    """("idle"|"busy"|"unknown", why): the turn state from the tail of the role's rollout."""
    sid = session_id(name)
    if not sid:
        return "unknown", "codex: no session mapped for the role"
    p = find_rollout(sid)
    if not p:
        return "unknown", "codex: no rollout for session %s" % sid[:8]
    st = rollout_status(p, now)
    if st["status"] == "busy":
        return "busy", "codex: turn in progress"
    if st["status"] == "idle":
        return "idle", "codex: idle %d s" % (st["idle"] or 0)
    return "unknown", "codex: state unknown (rollout has no task events)"


def session_info(name: str, now: Optional[float] = None) -> dict:
    """Status, model and tokens of the role's mapped session (for the panel); {status: None} without data."""
    sid = session_id(name)
    p = find_rollout(sid) if sid else None
    info = rollout_status(p, now) if p else {"status": None, "idle": None, "model": None, "tokens": None,
                                             "window": None}
    info["sid"] = sid
    return info
