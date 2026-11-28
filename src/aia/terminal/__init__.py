"""Terminal multiplexer adapters (terminal spec): find a Claude Code pane, read its input line, type into it, open tabs.

An adapter is picked from an environment (`ZELLIJ` / `TMUX`) — the caller's own, or a target process's — or forced by
config `terminal.adapter`. A pane address is a dict: {"adapter", "session", "pane"}.
"""

from __future__ import annotations

import os
import re
import time
from typing import Dict, List, Optional

from . import tmux as _tmux
from . import zellij as _zellij

RULE = re.compile(r"^\s*─{10,}")
PANE_N = re.compile(r"^Pane #\d+$")


def names_pane(title: str, name: str, sid: str = "", patterns: Optional[List[str]] = None) -> bool:
    """The pane title names session `name`: equal; a `claude … -n|--name <name>` launch line; a configured launcher
    pattern (`my-agent {name}`); or `claude … --resume <sid>` of the caller. A longer neighbour never matches."""
    if not title or not name:
        return False
    if title == name:
        return True
    m = re.search(r"(?:^|[\s/])claude(?:\s.*)?\s(?:-n|--name)\s+([^\s;&|]+)", title)
    if m and m.group(1) == name:
        return True
    for pat in patterns or []:
        if "{name}" not in pat:
            continue
        head, tail = pat.split("{name}", 1)
        rx = r"(?:^|[\s/])" + re.escape(head.strip()) + (r"\s+" if head.endswith(" ") else "") + r"([^\s;&|]+)"
        m = re.search(rx, title)
        if m and m.group(1) == name:
            return True
    if sid:
        m = re.search(r"--resume[\s=]+([0-9a-f-]{36})", title)
        if m and m.group(1) == sid:
            return True
    return False


def tab_names(tab: str, name: str) -> bool:
    """A tab name names the session: equal, or equal after a leading attention mark ("✋ worker")."""
    return bool(tab) and (tab == name or tab.split(" ", 1)[-1] == name)


def input_of_screen(screen: str) -> Optional[str]:
    """Text of Claude Code's input line: between the last two `────` rules, `❯` stripped. None — no frame on screen."""
    lines = screen.splitlines()
    rules = [i for i, l in enumerate(lines) if RULE.match(l)]
    if len(rules) < 2:
        return None
    a, b = rules[-2], rules[-1]
    out = []
    for l in lines[a + 1:b]:
        t = l.replace(" ", " ").strip()
        if t.startswith("❯"):
            t = t[1:]
        out.append(t.strip())
    return "".join(out)


ADAPTERS = {"zellij": _zellij.Zellij, "tmux": _tmux.Tmux}


def mux_of_process(pid: int) -> Optional[str]:
    """The multiplexer a process really runs in: its nearest ancestor that is a tmux or zellij server. None — /proc is
    not readable here (fall back to the environment); "" — readable, and no multiplexer above the process."""
    from .. import procs
    if not procs.alive(pid):
        return None
    for p in procs.ancestors(pid, 20):
        args = procs.cmdline(p)
        exe = os.path.basename(args[0]) if args else ""
        if exe == "tmux" or exe.startswith("tmux:"):
            return "tmux"
        if exe == "zellij":
            return "zellij"
    return ""


def detect(env: Dict[str, str], forced: str = "", pid: Optional[int] = None) -> str:
    """Adapter for a process. Environment variables are inherited: a tmux started from a zellij pane passes
    ZELLIJ_PANE_ID to everything inside it (2026-11-28: a request filed in tmux was typed into the zellij pane of the
    session that had started that tmux). So the process tree decides; the environment is only a fallback without /proc."""
    if forced in ADAPTERS:
        return forced
    tree = mux_of_process(pid) if pid else None
    if tree is not None:
        if tree == "zellij" and env.get("ZELLIJ_PANE_ID"):
            return "zellij"
        if tree == "tmux" and env.get("TMUX_PANE"):
            return "tmux"
        return ""
    if env.get("ZELLIJ") is not None and env.get("ZELLIJ_PANE_ID"):
        return "zellij"
    if env.get("TMUX") and env.get("TMUX_PANE"):
        return "tmux"
    return ""


def pane_of(adapter_name: str, env: Dict[str, str]) -> str:
    return env.get("ZELLIJ_PANE_ID", "") if adapter_name == "zellij" else env.get("TMUX_PANE", "")


def server_of(adapter_name: str, env: Dict[str, str]) -> str:
    """The multiplexer server the pane lives on: tmux socket path from `$TMUX` (`<socket>,<pid>,<n>`); zellij — ""."""
    if adapter_name == "tmux":
        return (env.get("TMUX") or "").split(",")[0]
    return ""


def get(name: str, cfg: dict, server: str = ""):
    adapter = ADAPTERS[name](cfg.get("terminal", {}))
    adapter.server = server
    adapter.env_drop = list((cfg.get("restart") or {}).get("env_drop") or [])
    return adapter


def own_pane(env: Dict[str, str]) -> str:
    return env.get("ZELLIJ_PANE_ID") or env.get("TMUX_PANE") or ""


def find(adapter, pane: str, name: str, env: Dict[str, str], sid: str = "", patterns=None) -> Optional[dict]:
    """Unambiguous pane address of session `name` with pane id `pane`; None if not found or ambiguous."""
    hits = [s for s in adapter.live_sessions() if names_pane(adapter.pane_title(s, pane) or "", name, sid, patterns)]
    if len(hits) == 1:
        return {"adapter": adapter.NAME, "server": adapter.server, "session": hits[0], "pane": pane, "seen": name}
    if hits:
        return None
    hits = [s for s in adapter.live_sessions() if tab_names(adapter.tab_of(s, pane) or "", name)]
    if len(hits) == 1:
        return {"adapter": adapter.NAME, "server": adapter.server, "session": hits[0], "pane": pane, "seen": name}
    hits = []
    # Fallback for an untitled pane only ("Pane #N"): a title with another name is SOMEONE ELSE's pane.
    own = adapter.env_session(env)
    if own and own in adapter.live_sessions():
        t = adapter.pane_title(own, pane) or ""
        if PANE_N.match(t):
            return {"adapter": adapter.NAME, "server": adapter.server, "session": own, "pane": pane, "seen": t}
    return None


def still_same(adapter, addr: dict, name: str, pid: str, start: str, sid: str = "", patterns=None) -> bool:
    """Before typing: the same Claude process still runs in this pane; else the title / tab still name the session,
    or the untitled pane is the same as at request time."""
    from .. import procs
    if pid and start and procs.start(int(pid)) == start and adapter.pane_of_env(procs.environ(int(pid))) == addr["pane"]:
        return True
    t = adapter.pane_title(addr["session"], addr["pane"]) or ""
    if names_pane(t, name, sid, patterns):
        return True
    seen = addr.get("seen") or ""
    if seen and PANE_N.match(seen) and t == seen:
        return True
    return tab_names(adapter.tab_of(addr["session"], addr["pane"]) or "", name)


def input_free(adapter, addr: dict, tries: int, pause: float, log=None) -> bool:
    for i in range(1, tries + 1):
        txt = input_of_screen(adapter.screen(addr["session"], addr["pane"]) or "")
        if txt == "":
            return True
        if log:
            log("input busy (try %d/%d): %r" % (i, tries, (txt or "")[:40]) if txt is not None
                else "no input frame on screen (try %d/%d)" % (i, tries))
        if i < tries:
            time.sleep(pause)
    return False


def type_line(adapter, addr: dict, text: str, shell: bool = False) -> bool:
    """Type a line and send it: into Claude Code's input (submit), or into a shell (`shell`: a plain Enter)."""
    send = adapter.enter if shell else adapter.submit
    return adapter.type_text(addr["session"], addr["pane"], text) and send(addr["session"], addr["pane"])
