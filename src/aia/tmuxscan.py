"""tmuxscan — the tmux presence of a named role, shared by the mcode, codex and opencode adapters.

`windows` lists the live windows named after the role whose pane runs a command the harness owns (`is_mine(cmd)`),
`open_tab` opens the role's window, `wait_live` waits for it. The harness only supplies `is_mine`, an optional
environment for the pane and the wording of the timeout message.
"""
from __future__ import annotations

import shlex
import time
from typing import Callable, List, Optional, Tuple

from . import terminal

_FORMAT = "#{session_name}\t#{window_id}\t#{window_name}\t#{pane_pid}\t#{pane_current_command}\t#{pane_id}"


def windows(cfg: dict, name: str, is_mine: Callable[[str], bool], pane: bool = False) -> List[dict]:
    """Live tmux windows named `name` whose pane command satisfies `is_mine`: [{tsession, wid, pid[, pane]}]
    (browser views `view-*` skipped; no tmux is an empty list)."""
    out = terminal.get("tmux", cfg).run(["list-windows", "-a", "-F", _FORMAT]) or ""
    found = []
    for ln in out.splitlines():
        p = (ln.split("\t") + [""] * 6)[:6]
        if p[0].startswith("view-") or p[2] != name or not is_mine(p[4]):
            continue
        try:
            pid = int(p[3])
        except ValueError:
            pid = 0
        row = {"tsession": p[0], "wid": p[1], "pid": pid}
        if pane:
            row["pane"] = p[5]
        found.append(row)
    return found


def open_tab(cfg: dict, name: str, argv: List[str], wd: str,
             env: Optional[dict] = None) -> Tuple[Optional[str], str]:
    """(error, tmux target): a new window `name` in the role's tmux session, in `wd`, running `argv` through exec
    (with `env` set first when given)."""
    from . import tab
    adapter = tab.pick_adapter(cfg)
    target = tab.mux_session(cfg, name)
    line = [str(a) for a in argv]
    if env:
        line = ["env"] + ["%s=%s" % kv for kv in env.items()] + line
    cmd = "cd %s && exec %s" % (shlex.quote(wd), shlex.join(line))
    err = adapter.open_tab(target, name, wd, cmd)
    return (err or None), target


def wait_live(live: Callable[[], list], timeout: float, fail: str) -> Optional[str]:
    """Wait until `live()` is non-empty: None — there, else `fail % timeout` (the message for the person)."""
    end = time.time() + timeout
    while True:
        if live():
            return None
        if time.time() >= end:
            return fail % timeout
        time.sleep(min(1.0, max(timeout, 0.02)))
