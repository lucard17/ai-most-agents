"""zellij adapter. Panes come from `list-panes --json` (titles may contain spaces); sessions from `list-sessions -n`
without EXITED ones (list-panes on an exited session prints an error, not JSON). `ZELLIJ_SESSION_NAME` in an
environment goes stale when the session is renamed — it is only a fallback."""

from __future__ import annotations

import json
import os
import tempfile
from typing import List, Optional

from .base import Adapter

def layout(cwd: str, command: str) -> str:
    """tab-bar and status-bar are required: without them the tab has no switcher."""
    return """layout {
    pane size=1 borderless=true {
        plugin location="zellij:tab-bar"
    }
    pane command="bash" cwd=%s focus=true {
        args "-ic" %s
    }
    pane size=1 borderless=true {
        plugin location="zellij:status-bar"
    }
}
""" % (json.dumps(cwd), json.dumps(command))


class Zellij(Adapter):
    NAME = "zellij"
    ENV_BIN = "AIA_ZELLIJ"
    DEFAULT_BIN = "zellij"

    def live_sessions(self) -> List[str]:
        out = self.run(["list-sessions", "-n"]) or ""
        return [l.split()[0] for l in out.splitlines() if l.strip() and "EXITED" not in l]

    def _panes(self, session: str) -> list:
        out = self.run(["-s", session, "action", "list-panes", "--json", "-a"])
        try:
            data = json.loads(out or "[]")
        except ValueError:
            return []
        return [p for p in data if isinstance(p, dict) and not p.get("is_plugin")]

    def _pane(self, session: str, pane: str) -> Optional[dict]:
        for p in self._panes(session):
            if str(p.get("id")) == str(pane):
                return p
        return None

    def pane_title(self, session, pane):
        p = self._pane(session, pane)
        return p.get("title") if p else None

    def tab_of(self, session, pane):
        p = self._pane(session, pane)
        return p.get("tab_name") if p else None

    def screen(self, session, pane):
        return self.run(["-s", session, "action", "dump-screen", "-p", "terminal_%s" % pane])

    def write(self, session, pane, text):
        # `--`: a chunk starting with "-" would be read as a zellij flag
        return self.run(["-s", session, "action", "write-chars", "-p", "terminal_%s" % pane, "--", text]) is not None

    def enter(self, session, pane):
        return self.run(["-s", session, "action", "write", "-p", "terminal_%s" % pane, "13"]) is not None

    def submit(self, session, pane):
        return self.run(["-s", session, "action", "write", "-p", "terminal_%s" % pane, "24", "13"]) is not None

    def env_session(self, env):
        return env.get("ZELLIJ_SESSION_NAME", "")

    def pane_of_env(self, env):
        return env.get("ZELLIJ_PANE_ID", "") if env.get("ZELLIJ") is not None or env.get("ZELLIJ_PANE_ID") else ""

    def ensure(self, session):
        out = self.run(["list-sessions", "-n", "-s"]) or ""
        if session in [l.strip() for l in out.splitlines()]:
            return None
        if self.run(["attach", "--create-background", session], timeout=15) is None:
            return "zellij: cannot create session %s" % session
        return None

    def has_client(self, session) -> bool:
        # without an attached client zellij 0.46 silently creates no tab (new-tab answers 0)
        out = self.run(["-s", session, "action", "list-clients"], timeout=15)
        return bool(out and any(l.strip() for l in out.splitlines()[1:]))

    def tabs(self, session):
        out = self.run(["-s", session, "action", "query-tab-names"], timeout=15) or ""
        return [l for l in out.splitlines() if l]

    def open_tab(self, session, name, cwd, command):
        err = self.ensure(session)
        if err:
            return err
        if not self.has_client(session):
            return ("zellij session %s has no client attached — a tab will not be created; open it "
                    "(zellij attach %s) and repeat" % (session, session))
        fd, lay = tempfile.mkstemp(prefix="aia-layout-", suffix=".kdl")
        with os.fdopen(fd, "w") as f:
            f.write(layout(cwd, command))
        try:
            if self.run(["-s", session, "action", "new-tab", "--layout", lay, "--name", name, "--cwd", cwd],
                        timeout=15) is None:
                return "zellij: new-tab failed"
        finally:
            try:
                os.unlink(lay)
            except OSError:
                pass
        if name not in self.tabs(session):
            return "zellij: tab %s did not appear in %s" % (name, session)
        return None
