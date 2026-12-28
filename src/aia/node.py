"""aia node tree --json — what this machine's agents look like, for a panel that polls it over ssh (read-only).

  aia node tree --json     one JSON object on stdout:
      {"node": <name>, "ts": <unix time>, "items": [{name, mark, status, model, ctx, idle, unread, cwd, window, launcher}]}
  aia node read <path>     one text document of this node for the panel's file viewer: the same JSON the panel's
                           /api/doc answers ({path, name, size, mtime, content} or {error, …}); absolute path inside the
                           home directory, secret files refused before reading, binary/over 2 MB refused

The tree command takes no other arguments and writes nothing: it reads the tmux windows, the live session files and the
tail of each transcript, and prints only these fields (never message text, environment values or keys). At most
MAX_ITEMS items and MAX_BYTES of output.

Environment (tests and odd layouts): `$AIA_NODE_NAME` (else the host name), `$AIA_TMUX` (tmux binary),
`$AIA_SESSIONS` (replaces ~/.claude/sessions), `$AIA_INBOX` (replaces ~/.local/state/aimost/inbox), `$AIA_PROC`,
`$AIA_PROJECTS` (as everywhere in aia).

TODO: panel/server.py still has its own copy of this reading (sess_index, tmux_items, ctx_pct); fold the panel onto
these functions once the node format has settled.
"""

from __future__ import annotations

import fnmatch
import glob
import json
import os
import re
import socket
import subprocess
import sys
import time
from typing import Dict, List, Optional

from . import claude, config, effective, procs

MAX_ITEMS = 200
MAX_BYTES = 256 * 1024
USAGE_TAIL = 64 * 1024   # how much of a transcript's end is read per agent
READ_MAX = 2 * 1024 * 1024      # same limit as the panel's collectors/doc.py
SECRET_DIRS = (".ssh", ".gnupg", os.path.join(".config", "aimost", "bots"))
SECRET_WORDS = ("key", "token", "secret")
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")
WINDOW_RE = re.compile(r"^@[0-9]{1,9}\Z")
# the mark a hook puts in front of a tmux window name -> neutral status word
MARKS = {"\U0001F528": "working", "✋": "waiting-you", "\U0001F4A4": "idle", "⏳": "waiting-others"}
SESSION_STATUS = {"busy": "\U0001F528", "shell": "\U0001F528", "idle": "\U0001F4A4", "waiting": "✋"}
SHELLS = ("bash", "shell", "zsh", "sh")
SHELL_STALE = 600   # seconds: a `shell` status this old is a forgotten background shell, not work


def node_name() -> str:
    name = os.environ.get("AIA_NODE_NAME") or socket.gethostname()
    return re.sub(r"[^A-Za-z0-9._-]", "-", name)[:40] or "node"


def _inbox_dir() -> str:
    return os.environ.get("AIA_INBOX") or os.path.expanduser("~/.local/state/aimost/inbox")


def _sessions_dirs() -> List[str]:
    """`$AIA_SESSIONS` alone, else the `sessions/` of every Claude config dir (a subscription provider's launcher sets
    its own CLAUDE_CONFIG_DIR, so its registry is not in `~/.claude`)."""
    if os.environ.get("AIA_SESSIONS"):
        return [os.environ["AIA_SESSIONS"]]
    return [os.path.join(d, "sessions") for d in claude.config_dirs()]


def session_index() -> Dict[str, dict]:
    """name -> {status, updated (ms), pid, sid} from the live session files (a file whose process is gone is skipped)."""
    out = {}
    files = [f for d in _sessions_dirs() for f in sorted(glob.glob(os.path.join(d, "*.json")))]
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                j = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(j, dict):
            continue
        pid = j.get("pid")
        if j.get("name") and isinstance(pid, int) and os.path.exists(os.path.join(procs.root(), str(pid))):
            out[str(j["name"])] = {"status": j.get("status"), "updated": j.get("statusUpdatedAt") or j.get("updatedAt"),
                                   "pid": pid, "sid": j.get("sessionId"), "cwd": j.get("cwd")}
    return out


def tmux_windows() -> List[tuple]:
    """[(session, window id, window name)] of every tmux session; `view-*` sessions are browser views, not agents."""
    try:
        out = subprocess.run([os.environ.get("AIA_TMUX") or "tmux", "list-windows", "-a", "-F",
                              "#{session_name}\t#{window_id}\t#{window_name}"],
                             capture_output=True, text=True, timeout=4, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        sname, wid, wname = (line.split("\t") + ["", "", ""])[:3]
        if sname and not sname.startswith("view-"):
            rows.append((sname, wid, wname))
    return rows


def _unread(name: str) -> int:
    base = os.path.join(_inbox_dir(), name)
    try:
        with open(base + ".jsonl", "rb") as f:
            n = sum(1 for _ in f)
    except OSError:
        return 0
    try:
        with open(base + ".cursor", encoding="utf-8") as f:
            cur = int(f.read().strip() or 0)
    except (OSError, ValueError):
        cur = 0
    return max(0, n - cur)


def _short_model(m: str) -> str:
    for k in ("opus", "sonnet", "haiku", "fable"):
        if k in m.lower():
            return k
    return m.split("/")[-1][:24]


def _split(wname: str) -> tuple:
    """Window name -> (mark, agent name): the hook's mark (one emoji) in front of the name, or none."""
    raw = wname.strip()
    mark = raw[:1] if raw[:1] in MARKS else ""
    return mark, (raw[1:].strip() if mark else raw)


def _item(wid: str, mark: str, name: str, si: Optional[dict], cfg: dict, now: float) -> dict:
    if not mark and si:  # no mark (the hook did not run): the status from the session file
        status = si.get("status") or ""
        upd = si.get("updated")
        if status == "shell" and isinstance(upd, (int, float)) and upd and now - upd / 1000 > SHELL_STALE:
            status = "idle"
        mark = SESSION_STATUS.get(status, "")
    it = {"name": name, "mark": mark, "status": MARKS.get(mark, "unknown"), "model": "", "ctx": None, "idle": None,
          "unread": _unread(name), "cwd": "", "window": wid if WINDOW_RE.match(wid) else "", "launcher": ""}
    if si:
        pid = si["pid"]
        sid = si.get("sid") if isinstance(si.get("sid"), str) else ""
        it["cwd"] = str(si.get("cwd") or "")[:200]
        it["launcher"] = str(procs.environ(pid).get("AIA_LAUNCHER", ""))[:40]
        model = procs.model_arg(pid)
        if isinstance(si.get("updated"), (int, float)) and si["updated"]:
            it["idle"] = max(0, int(now - si["updated"] / 1000))
        path = claude.transcript(sid) if claude.UUID.match(sid) else None
        if path:
            u = claude.last_usage(path, tail=USAGE_TAIL)
            model = u["model"] if u["model"] and not u["model"].startswith("<") else model
            if u["tokens"]:
                win, _ = effective.window(cfg, sid, pid, u["tokens"], u["model"])
                it["ctx"] = round(100 * u["tokens"] / win) if win else None
        it["model"] = _short_model(model) if model else ""
    return it


def tree(now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    cfg = config.load(os.path.expanduser("~"))
    idx = session_index()
    items, seen = [], set()
    for _sname, wid, wname in tmux_windows():
        mark, name = _split(wname)
        if not NAME_RE.match(name) or name in SHELLS or name in seen:
            continue
        seen.add(name)
        items.append(_item(wid, mark, name, idx.get(name), cfg, now))
        if len(items) >= MAX_ITEMS:
            break
    return {"node": node_name(), "ts": int(now), "items": items}


def render(data: dict) -> str:
    """JSON text within MAX_BYTES: items are dropped from the end until it fits."""
    while True:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(text.encode("utf-8")) <= MAX_BYTES or not data["items"]:
            return text
        data["items"] = data["items"][: len(data["items"]) // 2]


def _is_secret(p: str, home: str) -> bool:
    """The same rule as the panel's collectors/doc.py: credentials, keys and tokens are refused before any read."""
    rel = os.path.relpath(p, home)
    parts = rel.split(os.sep)
    name = parts[-1].lower()
    for d in SECRET_DIRS:
        dp = d.split(os.sep)
        if parts[:len(dp)] == dp:
            return True
    if len(parts) >= 4 and parts[:2] == [".config", "providers"] and "key" in parts[3:]:
        return True
    if name == ".env" or fnmatch.fnmatch(name, "*.env") or name == ".netrc" or name.startswith("credentials"):
        return True
    try:
        st = os.stat(p)
    except OSError:
        return False
    return (st.st_mode & 0o077) == 0 and any(w in name for w in SECRET_WORDS)


def read_doc(path: str, max_bytes: int = READ_MAX) -> dict:
    """One text document for the panel's file viewer (the same JSON and rules as panel/collectors/doc.py)."""
    raw = (path or "").strip() if isinstance(path, str) else ""
    if not raw:
        return {"error": "нужен путь к документу"}
    if not (raw.startswith("/") or raw.startswith("~/")):
        return {"error": "нужен абсолютный путь (или ~/…)", "path": raw}
    home = os.path.realpath(os.path.expanduser("~"))
    try:
        p = os.path.realpath(os.path.expanduser(raw))
    except (OSError, ValueError):
        return {"error": "неверный путь", "path": raw}
    if p != home and not p.startswith(home + os.sep):
        return {"error": "только файлы в домашнем каталоге", "path": raw}
    name = os.path.basename(p) or p
    if _is_secret(p, home):
        return {"error": "secret file — not shown", "path": raw}
    try:
        st = os.stat(p)
    except OSError:
        return {"error": "файл не найден", "path": p, "name": name}
    meta = {"path": p, "name": name, "size": st.st_size, "mtime": int(st.st_mtime)}
    if os.path.isdir(p):
        return {"error": "это каталог", **meta}
    if not os.path.isfile(p):
        return {"error": "не обычный файл", **meta}
    if st.st_size > max_bytes:
        return {"error": "файл больше %d МБ — не показан" % (max_bytes // (1024 * 1024)), **meta}
    try:
        with open(p, "rb") as f:
            data = f.read(max_bytes + 1)
    except OSError:
        return {"error": "не удалось прочитать файл", **meta}
    if len(data) > max_bytes:
        return {"error": "файл больше %d МБ — не показан" % (max_bytes // (1024 * 1024)), **meta}
    if b"\x00" in data:
        return {"error": "двоичный файл — не показан", **meta}
    return {**meta, "content": data.decode("utf-8", errors="replace")}


def main(argv: List[str]) -> int:
    if argv == ["tree", "--json"]:
        print(render(tree()))
        return 0
    if len(argv) == 2 and argv[0] == "read":
        print(json.dumps(read_doc(argv[1]), ensure_ascii=False))
        return 0
    print("usage: aia node tree --json | aia node read <path>", file=sys.stderr)
    return 2
