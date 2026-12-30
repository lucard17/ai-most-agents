"""The tmux service starts before the desktop: the sessions in it learn the screen variables from the unit itself.

Copy in a session (Claude Code's native copy) asks the system clipboard through the session's own environment. The unit
runs at boot, ahead of the graphical session, so it carries no WAYLAND_DISPLAY / DISPLAY; the installed unit sets them
on the tmux server environment (27.12: the desktop clipboard got nothing, only the tmux buffer did). It also pins them
on the `agents` session itself and clears update-environment: otherwise a client attaching without a screen unsets them
in the session, and every window opened after that (Codex's X11 clipboard among them) sees no DISPLAY (30.12).
"""

import os
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UNIT = REPO / "deploy" / "systemd" / "tmux-agents.service"
INSTALL = REPO / "deploy" / "install.sh"


class TmuxUnit(unittest.TestCase):
    def test_the_server_environment_gets_the_screen(self):
        lines = UNIT.read_text().splitlines()
        posts = [l for l in lines if l.startswith("ExecStartPost=")]
        self.assertIn("ExecStartPost=@TMUX@ set-environment -g WAYLAND_DISPLAY @WAYLAND_DISPLAY@", posts)
        self.assertIn("ExecStartPost=@TMUX@ set-environment -g DISPLAY @DISPLAY@", posts)
        # before the session is usable: every set-environment comes after the server exists (new-session) and before the end
        self.assertLess([i for i, l in enumerate(lines) if l.startswith("ExecStart=")][0],
                        [i for i, l in enumerate(lines) if "set-environment" in l][0])

    def test_the_session_keeps_the_screen_against_a_headless_attach(self):
        # the session-scoped values and a cleared update-environment: a client attaching without DISPLAY (a browser
        # view, a service) would otherwise unset DISPLAY in the session, and every window opened later loses X11
        lines = UNIT.read_text().splitlines()
        posts = [l for l in lines if l.startswith("ExecStartPost=")]
        self.assertIn("ExecStartPost=@TMUX@ set-environment -t agents WAYLAND_DISPLAY @WAYLAND_DISPLAY@", posts)
        self.assertIn("ExecStartPost=@TMUX@ set-environment -t agents DISPLAY @DISPLAY@", posts)
        self.assertIn("ExecStartPost=@TMUX@ set-option -g update-environment AIA_UNSET_ENV", posts)

    def test_the_installer_fills_the_defaults(self):
        text = INSTALL.read_text()
        self.assertIn("@WAYLAND_DISPLAY@", text)
        self.assertIn("@DISPLAY@", text)
        self.assertIn("WAYLAND_DISPLAY:-wayland-0", text)
        self.assertIn("DISPLAY:-:0", text)


if __name__ == "__main__":
    unittest.main()
