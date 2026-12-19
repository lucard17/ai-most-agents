"""MiniMax Code (`mcode`) roles: entries of the ai-most wake list with `adapter = "mcode"`.

An `mcode` role is not a Claude session: no role file, no Claude transcript, no `claude agents --json` row. Its launch
line is the entry's `args` — `--cwd` (the directory the role runs in), `--model` (provider/model) and the flags the
harness takes (`--no-ptc`, `--append-system-prompt-file`, `--profile`, …); the flags only `mcode exec` knows
(`--permission`, `--max-steps`, `--timeout`, …) are dropped for the TUI. The session id the bridge maps for the role
(`{state}/adapters/mcode-sessions.json`, written by the session's own first hook) is resumed with
`mcode --session <id>`; a role without one opens a new conversation. A live role is a tmux window named after it whose
pane runs `minimax-code`. The journal tail
(`~/.minimax/v2/sessions/<y>/<m>/<d>/<time>-session_<base64url(id)>/messages.jsonl`) says whether a turn is running.

Sources: wake list `~/.config/aimost/wake.list` (env `AIA_MCODE_WAKE_LIST`, config `mcode.wake_list`), session map
(env `AIA_MCODE_SESSIONS`), journals (env `AIA_MCODE_ROOT`). Read-only; nothing here raises for a missing source.
"""

from __future__ import annotations

import base64
import glob
import json
import os
import re
import shlex
import time
from typing import List, Optional, Tuple

from . import config, terminal

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
COMMAND = "minimax-code"                          # pane_current_command of a live mcode window
DEFAULT_WAKE_LIST = "~/.config/aimost/wake.list"
DEFAULT_SESSIONS = "~/.local/state/aimost/adapters/mcode-sessions.json"
DEFAULT_ROOT = "~/.minimax/v2/sessions"
TAIL = 64 * 1024
TAIL_CAP = 1024 * 1024

# `mcode exec`-only flags (with a value, as `--flag value` or `--flag=value`): dropped from the TUI launch line; --cwd
# and --model/-m are read from them, the rest dropped
EXEC_VALUE = {"--cwd", "--permission", "--max-steps", "--timeout", "--output-format", "--output-last-message", "-o",
              "--output-schema", "--diagnostics-dir", "--input", "--input-format", "--file", "--prompt-mode",
              "--effort", "--config", "--session", "--model", "-m"}
EXEC_BOOL = {"--continue", "-c"}


def wake_list_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_MCODE_WAKE_LIST")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("mcode") or {}).get("wake_list") or DEFAULT_WAKE_LIST)
    return config.expand(raw, c.get("_root") or os.getcwd())


def map_path() -> str:
    return os.path.expanduser(os.environ.get("AIA_MCODE_SESSIONS") or DEFAULT_SESSIONS)


def sessions_root() -> str:
    return os.path.expanduser(os.environ.get("AIA_MCODE_ROOT") or DEFAULT_ROOT)


def _split_args(args: List[str]) -> Tuple[str, str, List[str]]:
    """(cwd, model, TUI flags) of an entry's args: `--cwd` and `--model` are read out, the exec-only flags dropped."""
    cwd = model = ""
    tui: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        flag, val, has = a, None, False
        if a.startswith("--") and "=" in a:
            flag, val = a.split("=", 1)
            has = True
        if a in EXEC_BOOL:
            i += 1
            continue
        if flag in EXEC_VALUE:
            if not has:
                if i + 1 >= len(args):
                    i += 1
                    continue
                val, i = args[i + 1], i + 2
            else:
                i += 1
            if flag == "--cwd":
                cwd = val or ""
            elif flag in ("--model", "-m"):
                model = val or ""
            continue
        tui.append(a)
        i += 1
    return cwd, model, tui


def roles(cfg: Optional[dict] = None) -> dict:
    """{role: {"cwd", "model", "args", "tui"}} for the wake-list entries with `adapter = "mcode"` ({} — unreadable)."""
    try:
        import tomllib
        with open(wake_list_path(cfg), "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError, ImportError):
        return {}
    entries = data.get("entry") if isinstance(data, dict) else None
    out = {}
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or e.get("adapter") != "mcode":
            continue
        name = e.get("name")
        if not isinstance(name, str) or not NAME.match(name):
            continue
        raw = e.get("args")
        args = [str(a) for a in raw if isinstance(a, (str, int, float))] if isinstance(raw, list) else []
        cwd, model, tui = _split_args(args)
        out.setdefault(name, {"cwd": cwd, "model": model, "args": args, "tui": tui,
                              "relaunch": str(e.get("relaunch") or "")})
    return out


def role(cfg: Optional[dict], name: str) -> Optional[dict]:
    return roles(cfg).get(name)


def session_map(path: Optional[str] = None) -> dict:
    """{role: session id} written by the bridge when the role's session first speaks (the map is shared with ai-most)."""
    try:
        with open(path or map_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(d, dict) else {}


def session_id(name: str, path: Optional[str] = None) -> Optional[str]:
    return session_map(path).get(name) or None


def role_of_session(sid: str, path: Optional[str] = None) -> str:
    """The mcode role mapped to session id `sid` ("" — none)."""
    if not sid:
        return ""
    for r, s in session_map(path).items():
        if s == sid:
            return r
    return ""


def calling_role(cfg: Optional[dict] = None) -> str:
    """The role of the shell this command runs in, only inside an mcode shell (a `__MAVIS_MCODE_TOOLS_*` variable is in
    the environment): the wake-list mcode entry whose `--cwd` is the cwd or the nearest directory above it ("" —
    not an mcode shell, or no role owns the directory)."""
    if not any(k.startswith("__MAVIS_MCODE_TOOLS_") for k in os.environ):
        return ""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        return ""
    best, found = "", ""
    for name, e in roles(cfg).items():
        d = e.get("cwd") or ""
        if not d:
            continue
        d = os.path.realpath(os.path.expanduser(d))
        if (cwd == d or cwd.startswith(d.rstrip(os.sep) + os.sep)) and len(d) > len(best):
            best, found = d, name
    return found


def calling_session_id(cfg: Optional[dict] = None) -> str:
    """The session id of the calling session for aia commands: `CLAUDE_CODE_SESSION_ID`, or in an mcode shell the
    session mapped to the role of the cwd ("" — neither)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if sid:
        return sid
    r = calling_role(cfg)
    return (session_id(r) or "") if r else ""


def launch_argv(cfg: Optional[dict], name: str, entry: Optional[dict] = None, model: str = "",
                extra=()) -> List[str]:
    """`mcode [--session <id>] [--model <m>] <TUI flags> <extra>`: the TUI resuming the role's session when there is one."""
    entry = entry if entry is not None else (role(cfg, name) or {})
    argv = ["mcode"]
    sid = session_id(name)
    if sid:
        argv += ["--session", sid]
    m = model or entry.get("model") or ""
    if m:
        argv += ["--model", m]
    return argv + list(entry.get("tui") or []) + list(extra or ())


def windows(cfg: dict, name: str) -> List[dict]:
    """Live tmux windows named `name` whose pane runs mcode: [{tsession, wid, pid}] (browser views `view-*` skipped)."""
    adapter = terminal.get("tmux", cfg)
    out = adapter.run(["list-windows", "-a", "-F",
                       "#{session_name}\t#{window_id}\t#{window_name}\t#{pane_pid}\t#{pane_current_command}"]) or ""
    out_list = []
    for ln in out.splitlines():
        p = (ln.split("\t") + ["", "", "", "", ""])[:5]
        if p[0].startswith("view-") or p[2] != name or p[4] != COMMAND:
            continue
        try:
            pid = int(p[3])
        except ValueError:
            pid = 0
        out_list.append({"tsession": p[0], "wid": p[1], "pid": pid})
    return out_list


def open_tab(cfg: dict, name: str, argv: List[str], wd: str) -> Tuple[Optional[str], str]:
    """(error, tmux target): a new window named `name` in the role's tmux session, in `wd`, running `argv` (the pane
    process becomes `minimax-code` through exec, so `windows` finds it)."""
    from . import tab
    adapter = tab.pick_adapter(cfg)
    target = tab.mux_session(cfg, name)
    cmd = "cd %s && exec %s" % (shlex.quote(wd), shlex.join([str(a) for a in argv]))
    err = adapter.open_tab(target, name, wd, cmd)
    return (err or None), target


def wait_live(cfg: dict, name: str, timeout: float) -> Optional[str]:
    """Wait for the role's window to appear; None — there, else the message for the person."""
    end = time.time() + timeout
    while True:
        if windows(cfg, name):
            return None
        if time.time() >= end:
            return "mcode did not appear in a tmux window within %d s — look at the tab (folder trust prompt? launch error?)" % timeout
        time.sleep(min(1.0, max(timeout, 0.02)))


# journal -------------------------------------------------------------------------------------------------------------

def journal_path(sid: Optional[str], root: Optional[str] = None) -> Optional[str]:
    """messages.jsonl of the session dir whose name ends with base64url(sid), else None."""
    if not sid:
        return None
    enc = base64.urlsafe_b64encode(sid.encode()).decode().rstrip("=")
    hits = glob.glob(os.path.join(glob.escape(root or sessions_root()), "*", "*", "*",
                                  "*-session_" + glob.escape(enc), "messages.jsonl"))
    return max(hits, key=os.path.getmtime) if hits else None


def _tail_lines(path: str) -> List[str]:
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        n = min(TAIL, max(1, size))
        while True:
            f.seek(max(0, size - n))
            data = f.read(n)
            lines = data.decode("utf-8", "replace").splitlines()
            if size <= n or n >= TAIL_CAP or len(lines) > 1:
                return lines
            n = min(n * 2, TAIL_CAP)


def status(name: str) -> Tuple[str, str]:
    """("idle"|"busy"|"unknown", why): the journal's last message tells whether a turn is running. An assistant message
    with a stopReason other than `toolUse` (stop, length, error, aborted…) ends the turn; a user / assistant / toolResult
    record last means a turn is running; no journal or an unreadable one is unknown (a close then needs --force)."""
    sid = session_id(name)
    p = journal_path(sid) if sid else None
    if not p:
        return "unknown", "mcode: state unknown (no session journal)"
    try:
        lines = _tail_lines(p)
    except OSError:
        return "unknown", "mcode: state unknown (journal unreadable)"
    for ln in reversed(lines):
        try:
            v = json.loads(ln)
        except ValueError:
            continue
        msg = v.get("message") if isinstance(v, dict) else None
        if not isinstance(msg, dict):
            continue
        role, reason = msg.get("role"), msg.get("stopReason")
        if role == "assistant" and isinstance(reason, str) and reason and reason != "toolUse":
            return "idle", reason[:40]
        if role in ("user", "assistant", "toolResult"):
            return "busy", "mcode: turn in progress (last journal record: %s)" % role
    return "unknown", "mcode: state unknown (journal has no messages)"
