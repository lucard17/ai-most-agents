"""tmux adapter. A pane is its global id (`%12`, `$TMUX_PANE`); a session is a tmux session name. Claude Code sets the
terminal title, which tmux keeps as `pane_title`. The server is the socket of the session's own `$TMUX` (`-S`), so a
session on a non-default server (`tmux -L x`) is reached there; `$AIA_TMUX_SOCKET` forces one (`-L`, tests)."""

from __future__ import annotations

import os
from typing import List, Optional

from .base import Adapter

SEP = "\t"


class Tmux(Adapter):
    NAME = "tmux"
    ENV_BIN = "AIA_TMUX"
    DEFAULT_BIN = "tmux"

    def run(self, args, timeout=3):
        sock = os.environ.get("AIA_TMUX_SOCKET")
        if sock:
            return super().run(["-L", sock] + args, timeout)
        return super().run((["-S", self.server] if self.server else []) + args, timeout)

    def live_sessions(self) -> List[str]:
        """Sessions of one group share their windows and panes (a browser view = `new-session -t <name>`), so a pane
        would be found in every one of them — "not found unambiguously". One session per group: the oldest."""
        out = self.run(["list-sessions", "-F", SEP.join(["#{session_name}", "#{session_group}", "#{session_created}"])]) or ""
        keep, first = [], {}
        for line in out.splitlines():
            parts = line.split(SEP)
            if not parts[0]:
                continue
            name, group, made = parts[0], parts[1] if len(parts) > 1 else "", parts[2] if len(parts) > 2 else "0"
            if not group:
                keep.append(name)
                continue
            try:
                t = int(made)
            except ValueError:
                t = 0
            if group not in first or t < first[group][0]:
                first[group] = (t, name)
        return keep + [n for _, n in sorted(first.values())]

    def _pane(self, session: str, pane: str) -> Optional[List[str]]:
        out = self.run(["list-panes", "-s", "-t", "=" + session + ":", "-F",
                        SEP.join(["#{pane_id}", "#{window_name}", "#{pane_title}"])]) or ""
        for line in out.splitlines():
            parts = line.split(SEP, 2)
            if len(parts) == 3 and parts[0] == pane:
                return parts
        return None

    def pane_title(self, session, pane):
        p = self._pane(session, pane)
        return p[2] if p else None

    def tab_of(self, session, pane):
        p = self._pane(session, pane)
        return p[1] if p else None

    def screen(self, session, pane):
        return self.run(["capture-pane", "-p", "-t", pane])

    def screen_styled(self, session, pane):
        return self.run(["capture-pane", "-e", "-p", "-t", pane])

    def write(self, session, pane, text):
        return self.run(["send-keys", "-t", pane, "-l", "--", text]) is not None

    def enter(self, session, pane):
        return self.run(["send-keys", "-t", pane, "Enter"]) is not None

    def send_key(self, session, pane, key):
        """Send a named key through tmux's key encoder (`C-Enter`, `Tab`, …): the pane's keyboard mode (kitty) applies."""
        return self.run(["send-keys", "-t", pane, key]) is not None

    def submit(self, session, pane):
        return self.run(["send-keys", "-t", pane, "C-x", "Enter"]) is not None

    def env_session(self, env):
        pane = env.get("TMUX_PANE")
        if not pane:
            return ""
        out = self.run(["display-message", "-p", "-t", pane, "#{session_name}"]) or ""
        return out.strip()

    def pane_of_env(self, env):
        return env.get("TMUX_PANE", "")

    def ensure(self, session):
        if session in self.live_sessions():
            return None
        if self.run(["new-session", "-d", "-s", session], timeout=15) is None:
            return "tmux: cannot create session %s" % session
        return None

    def tabs(self, session):
        out = self.run(["list-windows", "-t", "=" + session + ":", "-F", "#{window_name}"]) or ""
        return [l for l in out.splitlines() if l]

    def open_tab(self, session, name, cwd, command):
        err = self.ensure(session)
        if err:
            return err
        if self.run(["new-window", "-t", "=" + session + ":", "-n", name, "-c", cwd, "bash", "-ic", command],
                    timeout=15) is None:
            return "tmux: new-window failed"
        return None
