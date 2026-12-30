"""Reaching another session (decision D6): its pane, `--resume`, or the ai-most inbox — used by idle and restart.

locate(cfg, row)          → pane address of a live interactive session (from its process environment), or None
deliver(cfg, row, text)   → how the text went: "aimost" | "pane" | "resume" | "" (nowhere)
"""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import Optional

from . import compact, harness, locks, procs, terminal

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


def wake_add(name: str, relaunch: str = "", timeout: float = 20) -> bool:
    """Add `name` to the ai-most wake registry (`aimost wake add`); False when there is no bridge or the call failed."""
    bridge = aimost()
    if not bridge or not name:
        return False
    argv = [bridge, "wake", "add", name] + (["--relaunch", relaunch] if relaunch else [])
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def locate(cfg: dict, row: dict) -> Optional[dict]:
    h = harness.get(row.get("harness") or "")
    if h.locates_by_window:
        return h.window_addr(cfg, row)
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
    if row.get("superseded_in"):
        log("session %s was continued in %s — not typing into the old one" % (
            row.get("name") or "?", row["superseded_in"]))
        return False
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


def type_one(cfg: dict, addr: dict, line: str, log, harness_name: str = "", command: bool = False) -> str:
    """Type ONE line into the pane once its input line is empty: "" typed, "busy" the input never became free, "failed"
    the adapter did not type. Codex's TUI has its own submit keys; `command` (Codex) runs a bare slash command
    through its popup. The caller holds the session's lock."""
    adapter = terminal.get(addr["adapter"], cfg, addr.get("server", ""))
    h = harness.get(harness_name)
    if not h.pane_free(adapter, addr, cfg["compact"], log):
        return "busy"
    ok = h.pane_put(cfg, adapter, addr, line, command)
    return "" if ok else "failed"


def type_at(cfg: dict, addr: dict, lines: list, log, harness: str = "") -> bool:
    """The one "type into a free input" loop: for each line wait for an empty input line, then type it + Enter (the
    caller holds the session's lock). False — busy input or the typing failed."""
    import time
    for i, line in enumerate(lines):
        if i:
            time.sleep(cfg["compact"]["wake_delay"])
        if type_one(cfg, addr, line, log, harness):
            return False
    return True


def deliver(cfg: dict, row: dict, text: str, log, sender: str = "aia", use_bridge: bool = True) -> str:
    if row.get("superseded_in"):
        log("session %s was continued in %s — not delivering to the old one" % (
            row.get("name") or "?", row["superseded_in"]))
        return ""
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
    via = harness.get(row.get("harness") or "").prompt(cfg, row, text)
    if via is not None:
        return via
    return "pane" if type_into(cfg, row, [text], log) else ""
