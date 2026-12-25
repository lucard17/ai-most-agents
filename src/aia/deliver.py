"""Reaching another session (decision D6): its pane, `--resume`, or the ai-most inbox — used by idle and restart.

locate(cfg, row)          → pane address of a live interactive session (from its process environment), or None
deliver(cfg, row, text)   → how the text went: "aimost" | "pane" | "resume" | "" (nowhere)
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Optional

from . import compact, locks, procs, terminal

TYPE_WAIT = 5.0      # seconds to wait for the session's lock before the typing counts as busy


def aimost() -> str:
    """Path of the ai-most CLI, or "" — `AIA_AIMOST=-` means "no bridge" (tests, or to opt out)."""
    v = os.environ.get("AIA_AIMOST")
    if v == "-":
        return ""
    return v or shutil.which("aimost") or ""


def inbox_put(role: str, text: str, sender: str = "aia", kind: str = "message", timeout: float = 20) -> bool:
    """Put one event into a role's ai-most inbox; False when there is no bridge or the call failed."""
    bridge = aimost()
    if not bridge or not role:
        return False
    try:
        r = subprocess.run([bridge, "inbox", "put", role, text, "--from", sender, "--kind", kind],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def locate(cfg: dict, row: dict) -> Optional[dict]:
    if row.get("harness") == "codex":
        from . import codex
        wins = codex.windows(cfg, row.get("name") or "")
        if not wins or not wins[0].get("pane"):
            return None
        w = wins[0]
        addr = {"adapter": "tmux", "server": "", "session": w["tsession"], "pane": w["pane"],
                "seen": row.get("name") or ""}
        if w.get("pid"):
            addr["pid"], addr["start"] = str(w["pid"]), procs.start(w["pid"])
        return addr
    pid = row.get("pid")
    if not pid:
        return None
    env = procs.environ(int(pid))
    name = terminal.detect(env, cfg["terminal"].get("adapter", ""), int(pid))
    if not name:
        return None
    adapter = terminal.get(name, cfg, terminal.server_of(name, env))
    pane = terminal.pane_of(name, env)
    addr = terminal.find(adapter, pane, row.get("name") or "", env, row.get("sessionId") or "",
                         cfg["terminal"].get("launcher_patterns") or [])
    if addr:
        addr["pid"], addr["start"] = str(pid), procs.start(int(pid))
    return addr


def type_into(cfg: dict, row: dict, lines: list, log) -> bool:
    """Type each line + Enter into the session's pane, only into an empty input. False — no pane or busy."""
    addr = locate(cfg, row)
    if not addr:
        return False
    name = row.get("name") or addr.get("seen") or ""
    try:      # "input is free" and the typing are one step: nobody else types into this session between them
        with locks.session(name, TYPE_WAIT, "typing into " + name):
            return type_at(cfg, addr, lines, log, row.get("harness") or "")
    except locks.Busy as e:
        log("session %s is busy (%s) — not typed" % (name, e))
        return False


def type_at(cfg: dict, addr: dict, lines: list, log, harness: str = "") -> bool:
    """The one "type into a free input" loop: for each line wait for an empty input line, then type it + Enter (the
    caller holds the session's lock). Codex's TUI has its own submit keys. False — busy input or the typing failed."""
    import time
    adapter = terminal.get(addr["adapter"], cfg, addr.get("server", ""))
    cc = cfg["compact"]
    if harness == "codex":
        from . import codex
        keys = codex.submit_keys(cfg)
        free, put = terminal.input_free_codex, lambda line: terminal.type_codex_line(adapter, addr, line, keys)
    else:
        free, put = terminal.input_free, lambda line: terminal.type_line(adapter, addr, line)
    for i, line in enumerate(lines):
        if i:
            time.sleep(cc["wake_delay"])
        if not free(adapter, addr, cc["busy_tries"], cc["busy_pause"], log) or not put(line):
            return False
    return True


def deliver(cfg: dict, row: dict, text: str, log, sender: str = "aia", use_bridge: bool = True) -> str:
    name = row.get("name") or ""
    bridge = aimost() if use_bridge else ""
    if bridge and name:
        try:
            if subprocess.run([bridge, "inbox", "put", name, text, "--from", sender, "--kind", "message"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=20).returncode == 0:
                return "aimost"
        except (OSError, subprocess.SubprocessError):
            pass
    if row.get("kind") == "background":
        if row.get("status") == "idle" and compact.relaunch_bg(cfg, row["sessionId"], row.get("cwd") or cfg["_root"],
                                                               name, text, log):
            return "resume"
        return ""
    if row.get("harness") == "opencode":
        from . import opencode
        st, _ = opencode.session_prompt(cfg, row.get("sessionId") or "", text, delivery="queue")
        return "api" if 200 <= st < 300 else ""
    return "pane" if type_into(cfg, row, [text], log) else ""
