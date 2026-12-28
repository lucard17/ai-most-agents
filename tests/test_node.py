"""aia node tree --json: the read-only view of this machine's agents for a polling panel."""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import cli, node

SID = "11111111-2222-3333-4444-555555555555"
NODE_KEYS = ("AIA_NODE_NAME", "AIA_SESSIONS", "AIA_INBOX")


class NodeTree(Isolated):
    def setUp(self):
        super().setUp()
        self._node_env = {k: os.environ.get(k) for k in NODE_KEYS}
        self.sessions = os.path.join(self.tmp, "sessions")
        self.inbox = os.path.join(self.tmp, "inbox")
        os.makedirs(self.sessions)
        os.makedirs(self.inbox)
        os.environ.update({"AIA_NODE_NAME": "host-a", "AIA_SESSIONS": self.sessions, "AIA_INBOX": self.inbox})
        self.fake_tmux()

    def tearDown(self):
        for k, v in self._node_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def fake_tmux(self):
        """A tmux that answers `list-windows -a -F …` with the rows set by set_windows and fails on anything else."""
        path = os.path.join(self.tmp, "tmux-list")
        with open(path, "w") as f:
            f.write("#!/usr/bin/env python3\nimport sys\n"
                    "if sys.argv[1:3] != ['list-windows', '-a']: sys.exit(1)\n"
                    "for l in open(%r): print(l.rstrip('\\n'))\n" % os.path.join(self.tmp, "windows.txt"))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        os.environ["AIA_TMUX"] = path

    def set_windows(self, rows):
        with open(os.path.join(self.tmp, "windows.txt"), "w") as f:
            f.write("\n".join("\t".join(r) for r in rows) + "\n")

    def live_session(self, name, pid, status="idle", updated_ago=120, sid=SID, tokens=None, model="claude-opus-4-7"):
        os.makedirs(os.path.join(self.tmp, "proc", str(pid)), exist_ok=True)
        with open(os.path.join(self.tmp, "proc", str(pid), "cmdline"), "wb") as f:
            f.write(b"claude\0--model\0" + model.encode() + b"\0")
        with open(os.path.join(self.tmp, "proc", str(pid), "environ"), "wb") as f:
            f.write(b"AIA_LAUNCHER=claude-x\0SECRET_TOKEN=do-not-print\0")
        with open(os.path.join(self.sessions, "%d.json" % pid), "w") as f:
            json.dump({"name": name, "pid": pid, "status": status, "sessionId": sid, "cwd": "/work/dir",
                       "statusUpdatedAt": int((time.time() - updated_ago) * 1000)}, f)
        if tokens:
            with open(os.path.join(self.tmp, "projects", "p", sid + ".jsonl"), "w") as f:
                f.write(json.dumps({"type": "assistant", "timestamp": "2026-12-15T10:00:00.000Z", "message": {
                    "model": model, "content": "SECRET MESSAGE TEXT",
                    "usage": {"input_tokens": 1, "cache_read_input_tokens": tokens - 1, "cache_creation_input_tokens": 0}}}) + "\n")

    def test_item_fields_from_tmux_session_and_transcript(self):
        self.set_windows([("agents", "@3", "\U0001F528 builder"), ("agents", "@4", "bash"), ("view-x", "@5", "builder")])
        self.live_session("builder", 4242, tokens=250_000)
        with open(os.path.join(self.inbox, "builder.jsonl"), "w") as f:
            f.write('{"text":"a"}\n{"text":"b"}\n{"text":"c"}\n')
        with open(os.path.join(self.inbox, "builder.cursor"), "w") as f:
            f.write("1")
        d = node.tree(now=time.time())
        self.assertEqual(d["node"], "host-a")
        self.assertEqual(len(d["items"]), 1)
        it = d["items"][0]
        self.assertEqual((it["name"], it["mark"], it["status"], it["window"]), ("builder", "\U0001F528", "working", "@3"))
        self.assertEqual((it["model"], it["ctx"], it["unread"], it["cwd"], it["launcher"]), ("opus", 25, 2, "/work/dir", "claude-x"))
        self.assertTrue(115 <= it["idle"] <= 130)

    def test_only_the_transcript_tail_is_read(self):
        self.set_windows([("agents", "@1", "builder")])
        self.live_session("builder", 4245, tokens=300_000)
        path = os.path.join(self.tmp, "projects", "p", SID + ".jsonl")
        with open(path) as f:
            last = f.read()
        pad = json.dumps({"type": "user", "message": {"content": "x" * 900}}) + "\n"
        with open(path, "w") as f:
            f.write(last * 1 + pad * 400 + last)          # ~360 KB: an old answer far from the end, the real one at the end
        self.assertGreater(os.path.getsize(path), 300_000)
        seen = []
        orig = node.claude.last_usage
        node.claude.last_usage = lambda p, tail=1024 * 1024: seen.append(tail) or orig(p, tail)
        try:
            it = node.tree()["items"][0]
        finally:
            node.claude.last_usage = orig
        self.assertEqual(seen, [node.USAGE_TAIL])
        self.assertLessEqual(node.USAGE_TAIL, 64 * 1024)
        self.assertEqual(it["ctx"], 30)

    def test_output_never_carries_message_text_or_environment_values(self):
        self.set_windows([("agents", "@1", "builder")])
        self.live_session("builder", 4243, tokens=1000)
        text = node.render(node.tree())
        self.assertNotIn("SECRET", text)
        self.assertNotIn("do-not-print", text)

    def test_status_from_session_file_when_the_window_has_no_mark(self):
        self.set_windows([("agents", "@1", "builder")])
        self.live_session("builder", 4244, status="waiting")
        self.assertEqual(node.tree()["items"][0]["status"], "waiting-you")

    def test_a_long_forgotten_shell_status_is_idle_not_working(self):
        """A session file says `shell` while a background shell lives; hours after the last change the session is not working."""
        self.set_windows([("agents", "@1", "stale"), ("agents", "@2", "fresh"), ("agents", "@3", "busy")])
        self.live_session("stale", 4245, status="shell", updated_ago=39000)
        self.live_session("fresh", 4246, status="shell", updated_ago=30)
        self.live_session("busy", 4247, status="busy", updated_ago=39000)
        st = {i["name"]: i["status"] for i in node.tree()["items"]}
        self.assertEqual(st, {"stale": "idle", "fresh": "working", "busy": "working"})

    def test_session_of_a_provider_config_dir_is_found(self):
        """A subscription provider's launcher sets its own CLAUDE_CONFIG_DIR: its registry is not in ~/.claude."""
        del os.environ["AIA_SESSIONS"]
        pdir = os.path.join(self.tmp, "providers", "claude", "claude")
        self.sessions = os.path.join(pdir, "sessions")
        os.makedirs(self.sessions)
        old = os.environ.get("AIA_CLAUDE_CONFIG_DIRS")
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([os.path.join(self.tmp, "main"), pdir])
        try:
            self.set_windows([("agents", "@1", "worker")])
            self.live_session("worker", 4300)
            it = node.tree()["items"][0]
        finally:
            if old is None:
                os.environ.pop("AIA_CLAUDE_CONFIG_DIRS", None)
            else:
                os.environ["AIA_CLAUDE_CONFIG_DIRS"] = old
        self.assertEqual((it["status"], it["launcher"]), ("idle", "claude-x"))

    def test_window_without_a_live_process_has_no_session_fields(self):
        self.set_windows([("agents", "@1", "\U0001F4A4 ghost")])
        with open(os.path.join(self.sessions, "9.json"), "w") as f:
            json.dump({"name": "ghost", "pid": 999999, "status": "idle"}, f)   # no /proc entry: the process is gone
        it = node.tree()["items"][0]
        self.assertEqual((it["status"], it["model"], it["ctx"], it["idle"], it["cwd"]), ("idle", "", None, None, ""))

    def test_bad_names_and_duplicates_are_skipped(self):
        self.set_windows([("a", "@1", "ok"), ("a", "@2", "bad name;rm"), ("b", "@3", "ok"), ("a", "@4", "zsh"), ("a", "@5", "x" * 61)])
        self.assertEqual([i["name"] for i in node.tree()["items"]], ["ok"])

    def test_item_count_and_size_are_capped(self):
        self.set_windows([("a", "@%d" % n, "agent-%d" % n) for n in range(node.MAX_ITEMS + 50)])
        d = node.tree()
        self.assertEqual(len(d["items"]), node.MAX_ITEMS)
        old = node.MAX_BYTES
        node.MAX_BYTES = 3000
        try:
            out = json.loads(node.render(d))
        finally:
            node.MAX_BYTES = old
        self.assertTrue(0 < len(out["items"]) < node.MAX_ITEMS)

    def test_no_tmux_means_empty_items(self):
        os.environ["AIA_TMUX"] = os.path.join(self.tmp, "no-such-binary")
        self.assertEqual(node.tree()["items"], [])

    def test_node_name_falls_back_to_the_host_name_and_is_sanitized(self):
        os.environ["AIA_NODE_NAME"] = "my node/1"
        self.assertEqual(node.node_name(), "my-node-1")
        del os.environ["AIA_NODE_NAME"]
        self.assertRegex(node.node_name(), r"^[A-Za-z0-9._-]+$")

    def test_cli_prints_json_and_refuses_other_arguments(self):
        self.set_windows([("agents", "@1", "builder")])
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cli.main(["node", "tree", "--json"]), 0)
            self.assertEqual(cli.main(["node", "tree", "--json", "--extra"]), 2)
            self.assertEqual(cli.main(["node", "kill", "builder"]), 2)
        self.assertEqual(json.loads(out.getvalue().splitlines()[0])["items"][0]["name"], "builder")
        self.assertIn("usage", err.getvalue())


class NodeRead(unittest.TestCase):
    """aia node read <path>: one text document of this node, the same JSON and rules as the panel's collectors/doc.py."""
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.home = os.path.join(self.tmp, "home")
        os.mkdir(self.home)
        self.old = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        self.f = self._mk("notes/a.md", "# Заголовок\n\nтекст *раз*\n")
        self.outside = os.path.join(self.tmp, "outside.txt")
        with open(self.outside, "w", encoding="utf-8") as f:
            f.write("outside")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _mk(self, rel, text="x", mode=0o644):
        p = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def test_reads_a_text_file_under_home_with_meta_and_cyrillic(self):
        r = node.read_doc(self.f)
        self.assertEqual((r["name"], r["path"], r["content"]), ("a.md", os.path.realpath(self.f), "# Заголовок\n\nтекст *раз*\n"))
        self.assertEqual((r["size"], r["mtime"]), (os.path.getsize(self.f), int(os.stat(self.f).st_mtime)))
        self.assertEqual(node.read_doc("~/notes/a.md")["name"], "a.md")           # ~ expands to the home

    def test_only_files_under_home_are_read(self):
        link = os.path.join(self.home, "link.md"); os.symlink(self.outside, link)
        for bad in ("", "notes/a.md", "/etc/hostname", self.outside, os.path.join(self.home, "..", "outside.txt"), link):
            self.assertIn("error", node.read_doc(bad), bad)
        self.assertIn("домашнем", node.read_doc(link)["error"])
        self.assertIn("каталог", node.read_doc(os.path.join(self.home, "notes"))["error"])
        self.assertIn("не найден", node.read_doc(os.path.join(self.home, "nope.md"))["error"])

    def test_binary_and_oversize_are_refused_with_meta(self):
        b = self._mk("bin.dat", "abc")
        with open(b, "wb") as f:
            f.write(b"abc\x00def")
        r = node.read_doc(b)
        self.assertIn("двоичный", r["error"]); self.assertNotIn("content", r)
        big = os.path.join(self.home, "big.txt")
        with open(big, "wb") as f:
            f.write(b"a" * (node.READ_MAX + 1))
        r = node.read_doc(big)
        self.assertIn("больше", r["error"]); self.assertEqual(r["size"], node.READ_MAX + 1)

    def test_secret_files_are_refused_unread(self):
        for rel in (".config/providers/p1/key", ".config/providers/p1/claude/key", "proj/.env", "proj/prod.env", ".netrc",
                    "proj/credentials.json", ".ssh/config", ".gnupg/pubring.kbx", ".config/aimost/bots/b.json"):
            r = node.read_doc(self._mk(rel, "TOPSECRET"))
            self.assertIn("secret file", r.get("error", ""), rel); self.assertNotIn("content", r, rel)
        self.assertIn("secret file", node.read_doc(self._mk("proj/api_token.txt", "t", 0o600))["error"])
        self.assertIn("content", node.read_doc(self._mk("proj/token-notes.md", "t")))   # not owner-only: allowed
        self.assertIn("content", node.read_doc(self._mk("proj/plain.txt", "x", 0o600)))  # owner-only, no secret word

    def test_cli_read_prints_json(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cli.main(["node", "read", self.f]), 0)
            self.assertEqual(cli.main(["node", "read"]), 2)
        self.assertEqual(json.loads(out.getvalue())["content"], "# Заголовок\n\nтекст *раз*\n")


if __name__ == "__main__":
    unittest.main()
