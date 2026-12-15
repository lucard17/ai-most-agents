"""aia key: one token per agent in the key file; nothing but a fingerprint is ever printed."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

from aia import cli_key


class Keys(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aia-key-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.file = os.path.join(self.tmp, "keys.env")
        with open(self.file, "w") as f:
            f.write("# mine\nOTHER=keep-me\n")
        p = mock.patch.object(cli_key.config, "load", lambda *a, **k: {"deepseek": {"key_file": self.file, "key_var_template": "DEEPSEEK_KEY_{AGENT}"}})
        p.start()
        self.addCleanup(p.stop)

    def run_cmd(self, argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            rc = cli_key.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_set_adds_replaces_and_keeps_other_lines(self):
        rc, out, _ = self.run_cmd(["set", "chat-steward", "--stdin"], "sk-one\n")
        self.assertEqual(rc, 0)
        self.assertNotIn("sk-one", out)
        text = open(self.file).read()
        self.assertIn("DEEPSEEK_KEY_CHAT_STEWARD=sk-one", text)
        self.assertIn("# mine", text)
        self.assertIn("OTHER=keep-me", text)
        self.assertEqual(stat.S_IMODE(os.stat(self.file).st_mode), 0o600)
        self.run_cmd(["set", "chat-steward", "--stdin"], "sk-two\n")
        text = open(self.file).read()
        self.assertEqual(text.count("DEEPSEEK_KEY_CHAT_STEWARD="), 1)
        self.assertIn("=sk-two", text)

    def test_empty_or_spaced_tokens_are_refused(self):
        self.assertEqual(self.run_cmd(["set", "a", "--stdin"], "\n")[0], 1)
        self.assertEqual(self.run_cmd(["set", "a", "--stdin"], "two words\n")[0], 1)
        self.assertNotIn("DEEPSEEK_KEY_A", open(self.file).read())

    def test_rm_and_ls_never_print_a_token(self):
        self.run_cmd(["set", "a", "--stdin"], "sk-aaa\n")
        self.run_cmd(["set", "b", "--stdin"], "sk-aaa\n")           # the same token twice is pointed out
        rc, out, _ = self.run_cmd(["ls", "a", "b", "c"])
        self.assertNotIn("sk-aaa", out)
        self.assertIn("same token as a", out)
        self.assertIn("no token", out)
        rc, out, _ = self.run_cmd(["rm", "a"])
        self.assertEqual(rc, 0)
        self.assertNotIn("DEEPSEEK_KEY_A=", open(self.file).read())
        self.assertEqual(self.run_cmd(["rm", "a"])[0], 1)

    def test_a_bad_agent_name_is_refused(self):
        self.assertEqual(self.run_cmd(["set", "a b", "--stdin"], "x\n")[0], 2)


if __name__ == "__main__":
    unittest.main()
