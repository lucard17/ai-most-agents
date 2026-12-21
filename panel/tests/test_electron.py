"""Static rules of the desktop app shell (`panel/electron/`, `deploy/install-panel-electron.sh`): the wrapper is
thin and loads only the local panel; what makes it a desktop app — tray, global Ctrl+Alt+P, single instance, close to
tray, the .desktop entry — stays in the files. A live check is `deploy/install-panel-electron.sh --check`."""
import json
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
APP = os.path.join(ROOT, "panel", "electron")
DEPLOY = os.path.join(ROOT, "deploy", "install-panel-electron.sh")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Electron(unittest.TestCase):
    def test_package_is_private_and_points_at_main(self):
        pkg = json.loads(read(os.path.join(APP, "package.json")))
        self.assertTrue(pkg.get("private"))
        self.assertEqual(pkg.get("main"), "main.js")
        self.assertIn("electron", pkg.get("dependencies") or {})
        self.assertTrue(os.path.isfile(os.path.join(APP, "main.js")))

    def test_the_shell_loads_only_the_local_panel(self):
        js = read(os.path.join(APP, "main.js"))
        self.assertIn("http://agents.localhost/", js)
        self.assertIn("AIA_PANEL_URL", js)
        self.assertIn("'agents.localhost', 'usage.localhost'", js)       # the usage dashboard iframe stays inside
        self.assertIn("setWindowOpenHandler", js)                        # links leave for the browser
        self.assertIn("will-navigate", js)
        self.assertIn("shell.openExternal", js)

    def test_desktop_behaviour_is_in_the_shell(self):
        js = read(os.path.join(APP, "main.js"))
        self.assertIn("requestSingleInstanceLock", js)
        self.assertIn("second-instance", js)
        self.assertIn("new Tray(", js)
        self.assertIn("globalShortcut.register('Control+Alt+P'", js)
        self.assertIn("globalShortcut.register('Control+Shift+P'", js)
        self.assertIn("KeyboardEvent('keydown',{key:'p',code:'KeyP',ctrlKey:true,altKey:true", js)  # the panel's own hotkey
        self.assertIn("win.hide()", js)                                   # close hides to the tray
        self.assertIn("quitting", js)
        self.assertIn("'--hidden'", js)
        self.assertIn("window.json", js)                                  # bounds and the last address survive restarts
        self.assertIn("did-navigate-in-page", js)                         # the hash state (section, layout) is saved
        self.assertIn("startUrl", js)
        self.assertIn("AIA_PANEL_URL", js)                                # an explicit address overrides and replaces it
        self.assertIn("if (SMOKE || !win", js)                            # the smoke run leaves the saved state alone
        self.assertIn("backgroundThrottling: false", js)
        self.assertIn("contextIsolation: true", js)
        self.assertIn("nodeIntegration: false", js)

    def test_icon_and_tray_assets_are_png(self):
        for name in ("icon.png", "tray.png"):
            with open(os.path.join(APP, "assets", name), "rb") as f:
                head = f.read(8)
            self.assertEqual(head[:4], b"\x89PNG", name)

    def test_desktop_entry_template_and_installer(self):
        desk = read(os.path.join(APP, "ai-most-agents-panel.desktop.in"))
        for needle in ("[Desktop Entry]", "Type=Application", "Exec=@EXEC@", "Icon=@ICON@",
                       "StartupWMClass=ai-most-agents-panel", "Terminal=false"):
            self.assertIn(needle, desk)
        sh = read(DEPLOY)
        self.assertTrue(os.access(DEPLOY, os.X_OK))
        self.assertIn("ai-most-agents-panel", sh)
        self.assertIn("node_modules/electron/install.js", sh)             # Electron 45 has no postinstall
        self.assertIn("--no-sandbox", sh)
        self.assertIn("chrome-sandbox", sh)                               # setuid root (0:4755) -> no --no-sandbox
        self.assertIn("0:4755", sh)
        self.assertIn("Chromium sandbox", sh)                             # the installer says whether it is on + how to turn it on
        self.assertIn("--ozone-platform=x11", sh)                         # XWayland: WM_CLASS + global grab
        self.assertIn("aia-panel", sh)
        for flag in ("--check", "--autostart", "--remove"):
            self.assertIn(flag, sh)
        self.assertIn("update-desktop-database", sh)


if __name__ == "__main__":
    unittest.main()
