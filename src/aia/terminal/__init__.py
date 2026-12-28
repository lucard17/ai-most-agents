"""Terminal multiplexer adapters (terminal spec): find a Claude Code pane, read its input line, type into it, open tabs.

An adapter is picked from an environment (`TMUX`) — the caller's own, or a target process's — or forced by
config `terminal.adapter`. A pane address is a dict: {"adapter", "session", "pane"}.
"""

from __future__ import annotations

import os
import re
import time
from typing import Dict, List, Optional

from . import tmux as _tmux

RULE = re.compile(r"^\s*─{10,}")
PANE_N = re.compile(r"^Pane #\d+$")
SGR = re.compile(r"\x1b\[([0-9;:]*)m")
CSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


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


def _sgr_colors(params: str, dim: bool, reverse: bool):
    """New (dim, reverse) after one SGR parameter list; skips the arguments of 38/48/58 colour selectors."""
    codes = params.split(";") if params else ["0"]
    i = 0
    while i < len(codes):
        c = codes[i].split(":")[0]
        if c in ("38", "48", "58"):
            # 38;5;n or 38;2;r;g;b (a lone `2` here is not dim)
            if i + 1 < len(codes) and codes[i + 1] == "5":
                i += 3
            elif i + 1 < len(codes) and codes[i + 1] == "2":
                i += 5
            else:
                i += 1
            continue
        if c == "0":
            dim = reverse = False
        elif c == "2":
            dim = True
        elif c == "22":
            dim = False
        elif c == "7":
            reverse = True
        elif c == "27":
            reverse = False
        i += 1
    return dim, reverse


def input_of_styled_screen(styled: str) -> Optional[str]:
    """Like input_of_screen, for a screen captured with SGR attributes (`capture-pane -e`): text shown dim or in
    reverse video only (Claude Code's placeholder in the empty input, e.g. "Once fixed, resend your message") is not
    typed text. A plain screen without escapes works as input_of_screen."""
    lines = styled.splitlines()
    plain = [CSI.sub("", l) for l in lines]
    rules = [i for i, l in enumerate(plain) if RULE.match(l)]
    if len(rules) < 2:
        return None
    a, b = rules[-2], rules[-1]
    out = []
    solid = False
    for l in lines[a + 1:b]:
        dim = reverse = False
        cells = []
        i = 0
        while i < len(l):
            ch = l[i]
            if ch == "\x1b":
                m = SGR.match(l, i)
                if m:
                    dim, reverse = _sgr_colors(m.group(1), dim, reverse)
                    i = m.end()
                    continue
                m = CSI.match(l, i)
                i = m.end() if m else i + 1
                continue
            cells.append((ch, dim, reverse))
            i += 1
        text = "".join(c for c, _, _ in cells).replace(" ", " ").strip()
        if text.startswith("❯"):
            seen = ""
            while cells and (cells[0][0].isspace() or (not seen and cells[0][0] == "❯")):
                if cells[0][0] == "❯":
                    seen = "❯"
                cells.pop(0)
            while cells and cells[0][0].isspace():
                cells.pop(0)
            text = "".join(c for c, _, _ in cells).strip()
        while cells and cells[-1][0].isspace():
            cells.pop()
        if not text:
            continue
        out.append(text)
        if any(not d and not r for c, d, r in cells if not c.isspace()):
            solid = True
    total = "".join(out)
    if not total or not solid:
        return ""
    return total


ADAPTERS = {"tmux": _tmux.Tmux}


def mux_of_process(pid: int) -> Optional[str]:
    """The multiplexer a process really runs in: its nearest ancestor that is a tmux server. None — /proc is
    not readable here (fall back to the environment); "" — readable, and no multiplexer above the process."""
    from .. import procs
    if not procs.alive(pid):
        return None
    for p in procs.ancestors(pid, 20):
        args = procs.cmdline(p)
        exe = os.path.basename(args[0]) if args else ""
        if exe == "tmux" or exe.startswith("tmux:"):
            return "tmux"
    return ""


def detect(env: Dict[str, str], forced: str = "", pid: Optional[int] = None) -> str:
    """Adapter for a process. Environment variables are inherited by everything started inside a pane, so the process
    tree decides; the environment is only a fallback without /proc."""
    if forced in ADAPTERS:
        return forced
    tree = mux_of_process(pid) if pid else None
    if tree is not None:
        if tree == "tmux" and env.get("TMUX_PANE"):
            return "tmux"
        return ""
    if env.get("TMUX") and env.get("TMUX_PANE"):
        return "tmux"
    return ""


def pane_of(adapter_name: str, env: Dict[str, str]) -> str:
    return env.get("TMUX_PANE", "")


def server_of(adapter_name: str, env: Dict[str, str]) -> str:
    """The multiplexer server the pane lives on: tmux socket path from `$TMUX` (`<socket>,<pid>,<n>`)."""
    if adapter_name == "tmux":
        return (env.get("TMUX") or "").split(",")[0]
    return ""


def get(name: str, cfg: dict, server: str = ""):
    adapter = ADAPTERS[name](cfg.get("terminal", {}))
    adapter.server = server
    adapter.env_drop = list((cfg.get("restart") or {}).get("env_drop") or [])
    return adapter


def own_pane(env: Dict[str, str]) -> str:
    return env.get("TMUX_PANE") or ""


def find(adapter, pane: str, name: str, env: Dict[str, str], sid: str = "", patterns=None) -> Optional[dict]:
    """Pane address of session `name` with pane id `pane`; None if not found.
    A pane id is unique on its server and every call targets the pane by that id, so a pane that several sessions list
    (a window linked into another session) is still ONE pane: the first session that lists it is the address."""
    hits = [s for s in adapter.live_sessions() if names_pane(adapter.pane_title(s, pane) or "", name, sid, patterns)]
    if hits:
        return {"adapter": adapter.NAME, "server": adapter.server, "session": hits[0], "pane": pane, "seen": name}
    hits = [s for s in adapter.live_sessions() if tab_names(adapter.tab_of(s, pane) or "", name)]
    if hits:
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
        styled = adapter.screen_styled(addr["session"], addr["pane"]) if hasattr(adapter, "screen_styled") else None
        if styled is not None:
            txt = input_of_styled_screen(styled)
        else:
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


CODEX_PLACEHOLDER = "Ask Codex to do anything"


def codex_input_of_screen(screen: str) -> Optional[str]:
    """Text of Codex's composer: the last line starting with `›`; "" — empty (its placeholder is shown); None — no
    composer on screen (another screen or a dialog). A history line also starts with `›`, but the composer is below it.
    The composer is the left column only: the row ends at the panel's box-drawing border `│`, and with the right
    sidebar open the sidebar's own text follows it on the same row."""
    if not screen:
        return None
    for raw in reversed(screen.splitlines()):
        s = raw.replace(" ", " ").strip()
        if s.startswith("›"):
            text = s[1:].split("│", 1)[0].strip()   # the row ends at the left panel's border; sidebar text follows
            return "" if not text or text == CODEX_PLACEHOLDER else text
    return None


def input_free_codex(adapter, addr: dict, tries: int, pause: float, log=None) -> bool:
    for i in range(1, tries + 1):
        txt = codex_input_of_screen(adapter.screen(addr["session"], addr["pane"]) or "")
        if txt == "":
            return True
        if log:
            log("codex input busy (try %d/%d): %r" % (i, tries, (txt or "")[:40]) if txt is not None
                else "no codex composer on screen (try %d/%d)" % (i, tries))
        if i < tries:
            time.sleep(pause)
    return False


def type_codex_line(adapter, addr: dict, text: str, submit_keys=("enter",)) -> bool:
    """Type a line into Codex's composer and submit it with the first known submit key from its keymap."""
    if not adapter.type_text(addr["session"], addr["pane"], text):
        return False
    for k in (submit_keys or ("enter",)):
        k = str(k).lower()
        if k in ("enter", "return"):
            if adapter.enter(addr["session"], addr["pane"]):
                return True
        elif k in ("ctrl-enter", "control-enter"):
            if adapter.write(addr["session"], addr["pane"], "\x1b[13;5u"):  # kitty keyboard CSI u for Ctrl+Enter
                return True
        elif k in ("ctrl-m", "ctrl-j"):
            if adapter.write(addr["session"], addr["pane"], "\r" if k == "ctrl-m" else "\n"):
                return True
    return False


def _codex_slash_popup(screen: str, command: str) -> bool:
    """A slash-command popup line for `command` (`› /compact  summarize …`) is on screen."""
    for ln in (screen or "").splitlines():
        s = ln.strip()
        if not s.startswith("›"):
            continue
        rest = s[1:].strip()
        if rest.startswith(command):
            tail = rest[len(command):]
            if tail.startswith("  ") and tail.strip():
                return True
    return False


def type_codex_command(adapter, addr: dict, command: str) -> bool:
    """Run a bare slash command in Codex's TUI: type it alone, wait for the slash-command popup, then send Ctrl+Enter
    as a key event through the adapter's key encoder (`send_key "C-Enter"`). Codex 0.174 runs the command only from
    the popup: a trailing focus (`/compact <focus>`) is sent as an ordinary user message, raw `\\n` inserts a newline
    instead of running it, and raw CSI-u does nothing on the popup (while it does submit a normal prompt)."""
    if not adapter.type_text(addr["session"], addr["pane"], command):
        return False
    capture = getattr(adapter, "capture", None)
    end = time.time() + 0.6
    while time.time() < end:
        if capture is None:
            time.sleep(0.15)
            break
        if _codex_slash_popup(capture(addr["session"], addr["pane"]) or "", command):
            break
        time.sleep(0.02)
    sender = getattr(adapter, "send_key", None)
    if sender is not None:
        return sender(addr["session"], addr["pane"], "C-Enter")
    return adapter.write(addr["session"], addr["pane"], "\n")
