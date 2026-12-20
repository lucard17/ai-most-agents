"""Режим ящика ai-most у роли в панели: чтение файлов моста (`.global-mode`, `<role>.mode`, `wake.list`, боты) и
эффективный режим по правилам `aimost inbox mode`; поля inbox_mode* в элементе дерева и `/api/agents`."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import agent as A, inbox_mode as M


class T(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.inbox = os.path.join(self.tmp, "inbox")
        self.cfg = os.path.join(self.tmp, "config")
        self.wake = os.path.join(self.tmp, "wake.list")
        os.makedirs(self.inbox)
        os.makedirs(self.cfg)
        self._env = {k: os.environ.get(k) for k in ("AIMOST_INBOX_DIR", "AIMOST_CONFIG_DIR", "AIMOST_WAKE_LIST")}
        os.environ.update({"AIMOST_INBOX_DIR": self.inbox, "AIMOST_CONFIG_DIR": self.cfg, "AIMOST_WAKE_LIST": self.wake})

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def put(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_no_inbox_dir_means_no_bridge_and_no_fields(self):
        os.rmdir(self.inbox)
        self.assertIsNone(M.state("devops"))
        it = {"name": "devops"}
        self.assertIs(M.attach(it), it)
        self.assertNotIn("inbox_mode", it)

    def test_auto_defaults_to_cli_and_global_or_personal_wins(self):
        self.assertEqual(M.state("devops"), {"mode": "cli", "value": "auto", "source": "default", "global": "off"})
        self.put(os.path.join(self.inbox, "devops.mode"), "chat 1797675701\n")
        self.assertEqual(M.state("devops"), {"mode": "chat", "value": "chat", "source": "label", "global": "off"})
        self.put(os.path.join(self.inbox, ".global-mode"), "cli 1797675701\n")
        self.assertEqual(M.state("devops"), {"mode": "cli", "value": "chat", "source": "global", "global": "cli"})
        self.put(os.path.join(self.inbox, ".global-mode"), "chat 1\n")
        self.assertEqual(M.state("devops"), {"mode": "chat", "value": "chat", "source": "global", "global": "chat"})
        self.put(os.path.join(self.inbox, ".global-mode"), "auto 1\n")
        self.assertEqual(M.state("devops")["source"], "label")

    def test_global_cli_keeps_a_live_background_session_in_chat(self):
        self.put(os.path.join(self.inbox, ".global-mode"), "cli 1\n")
        self.assertEqual(M.state("devops", background=True),
                         {"mode": "chat", "value": "auto", "source": "background", "global": "cli"})
        self.assertEqual(M.state("devops", background=False)["mode"], "cli")

    def test_auto_derives_from_background_wake_list_bot_or_default(self):
        self.assertEqual(M.state("r", background=True)["source"], "background")
        self.assertEqual(M.state("r", background=True)["mode"], "chat")
        self.put(self.wake, 'version = 1\n\n[[entry]]\nname = "wakey"\nadapter = "claude"\n')
        self.assertEqual(M.state("wakey"), {"mode": "chat", "value": "auto", "source": "wake list", "global": "off"})
        self.put(os.path.join(self.inbox, ".modes", "botty"), "bot")
        self.assertEqual(M.state("botty")["source"], "own bot")
        self.put(os.path.join(self.cfg, "bots", "c1", "filey"), "")
        self.assertEqual(M.state("filey")["source"], "own bot")
        self.assertEqual(M.state("nobody")["source"], "default")

    def test_bad_files_and_names_are_ignored(self):
        self.put(os.path.join(self.inbox, "devops.mode"), "bogus 1\n")
        self.put(os.path.join(self.inbox, ".global-mode"), "bogus\n")
        self.put(self.wake, "not toml {{")
        self.assertEqual(M.role_mode("devops"), ("auto", None))
        self.assertEqual(M.global_mode(), ("off", None))
        self.assertEqual(M.wake_names(), set())
        self.assertEqual(M.state("../x"), {"mode": "cli", "value": "auto", "source": "default", "global": "off"})

    def test_attach_fills_the_tree_item_and_flat_carries_the_mode(self):
        self.put(self.wake, 'version = 1\n\n[[entry]]\nname = "wakey"\n')
        it = {"name": "wakey", "mux": "tmux"}
        M.attach(it)
        self.assertEqual((it["inbox_mode"], it["inbox_mode_value"], it["inbox_mode_src"]), ("chat", "auto", "wake list"))
        bg = {"name": "bg1", "mux": "bg"}
        M.attach(bg)
        self.assertEqual((bg["inbox_mode"], bg["inbox_mode_src"]), ("chat", "background"))
        role = {"name": "role1", "mux": "tmux"}
        M.attach(role, background=True)                  # a role session (--agent): the bridge counts it as background
        self.assertEqual((role["inbox_mode"], role["inbox_mode_src"]), ("chat", "background"))
        flat = A.flat({"groups": [{"name": "g", "items": [it]}]})
        self.assertEqual(flat[0]["inbox_mode"], "chat")


if __name__ == "__main__":
    unittest.main()
