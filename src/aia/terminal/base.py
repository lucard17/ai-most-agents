"""Common part of the adapters: running the multiplexer binary with a timeout, chunked typing."""

from __future__ import annotations

import os
import subprocess
import time
from typing import List, Optional


class Adapter:
    NAME = ""
    ENV_BIN = ""
    DEFAULT_BIN = ""

    def __init__(self, cfg: dict):
        self.chunk = int(cfg.get("chunk") or 64)
        self.chunk_pause = float(cfg.get("chunk_pause") or 0.03)
        self.bin = os.environ.get(self.ENV_BIN) or self.DEFAULT_BIN
        self.server = ""  # which server of the multiplexer (tmux socket path); "" — the default one
        self.env_drop: Optional[List[str]] = None  # restart.env_drop (None — from the config)

    def run(self, args: List[str], timeout: float = 3) -> Optional[str]:
        """stdout on exit 0, None on failure or timeout (a hung multiplexer is a failure, not a wait)."""
        try:
            from ..freshenv import without_markers
            # a server started by this call keeps its environment for every tab: never hand it the session's markers
            p = subprocess.run([self.bin] + args, capture_output=True, text=True, timeout=timeout,
                               env=without_markers(dict(os.environ), self.env_drop))
        except (OSError, subprocess.SubprocessError):
            return None
        return p.stdout if p.returncode == 0 else None

    def type_text(self, session: str, pane: str, text: str) -> bool:
        while text:
            piece, text = text[:self.chunk], text[self.chunk:]
            if not self.write(session, pane, piece):
                return False
            if text:
                time.sleep(self.chunk_pause)
        return True

    # per adapter
    def live_sessions(self) -> List[str]: raise NotImplementedError
    def pane_title(self, session: str, pane: str) -> Optional[str]: raise NotImplementedError
    def tab_of(self, session: str, pane: str) -> Optional[str]: raise NotImplementedError
    def screen(self, session: str, pane: str) -> Optional[str]: raise NotImplementedError
    # the same screen with SGR attributes when the multiplexer can give them; None — the adapter has only text
    def screen_styled(self, session: str, pane: str) -> Optional[str]: return None
    def write(self, session: str, pane: str, text: str) -> bool: raise NotImplementedError
    def enter(self, session: str, pane: str) -> bool: raise NotImplementedError
    # Submit the input of Claude Code: Ctrl+X Enter (chat:queueSubmit, bound by default) works whatever the person bound
    # Enter to — with "enter": "chat:newline" a bare Enter only adds a line. A shell or a dialog gets `enter`.
    def submit(self, session: str, pane: str) -> bool: raise NotImplementedError
    def env_session(self, env: dict) -> str: raise NotImplementedError
    def pane_of_env(self, env: dict) -> str: raise NotImplementedError
    def ensure(self, session: str) -> Optional[str]: raise NotImplementedError
    def tabs(self, session: str) -> List[str]: raise NotImplementedError
    def open_tab(self, session: str, name: str, cwd: str, command: str) -> Optional[str]: raise NotImplementedError
