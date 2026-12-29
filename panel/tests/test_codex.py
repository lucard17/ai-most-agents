"""Codex roles: facts from the rollout (collector) and the stopped stand-in in the tree."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import codex as ccodex

SID = "01a25545-3a54-7c41-b84b-7a2782274390"


class Collector(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("AIA_CODEX_SESSIONS", "AIA_CODEX_ROOT")}
        os.environ["AIA_CODEX_SESSIONS"] = os.path.join(self.tmp, "map.json")
        os.environ["AIA_CODEX_ROOT"] = os.path.join(self.tmp, "root")
        with open(os.environ["AIA_CODEX_SESSIONS"], "w") as f:
            json.dump({"cx": SID}, f)
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "12", "19")
        os.makedirs(d)
        self.roll = os.path.join(d, "rollout-2026-12-19T23-00-00-%s.jsonl" % SID)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write(self, events):
        with open(self.roll, "w") as f:
            for e in events:
                f.write(json.dumps(e) + "\n")

    def test_busy_and_idle_come_from_the_rollout(self):
        self.write([{"type": "turn_context", "payload": {"model": "gpt-6"}},
                    {"type": "event_msg", "payload": {"type": "token_count", "info": {
                        "model_context_window": 258400, "last_token_usage": {
                            "input_tokens": 210710, "cached_input_tokens": 210132, "output_tokens": 129,
                            "total_tokens": 210839}}}},
                    {"type": "event_msg", "payload": {"type": "task_started"}}])
        d = ccodex.info("cx")
        self.assertEqual((d["status"], d["model"], d["ctx"], d["tokens"]), ("working", "gpt-6", 82, 210839))
        self.assertEqual(d["ctx_window"], 258400)
        it = {}
        ccodex.apply(it, d)
        self.assertEqual((it["ctx"], it["tokens"]), (82, 210839))
        self.assertEqual(it["ctx_window"], 258400)
        self.write([{"type": "event_msg", "payload": {"type": "task_complete"}}])
        self.assertEqual(ccodex.info("cx")["status"], "idle")

    def test_no_map_or_rollout_is_no_data(self):
        self.assertEqual(ccodex.info("nobody")["status"], None)
        os.unlink(os.environ["AIA_CODEX_SESSIONS"])
        self.assertEqual(ccodex.info("cx")["status"], None)


class Params(unittest.TestCase):
    def test_codex_card_shows_the_context_percent(self):
        from collectors import params
        p = params._codex("cx", {"model": "gpt-6", "status": "working", "ctx": 82, "tokens": 210839})
        rows = {r["label"]: r["value"] for r in p["groups"][0]["rows"]}
        self.assertEqual(rows["Контекст занят, %"], "82")
        self.assertEqual(rows["Токенов в контексте"], 210839)


class Tree(unittest.TestCase):
    def setUp(self):
        import server
        from collectors import registry
        self.server, self.registry = server, registry
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("AIA_CODEX_WAKE_LIST", "AIA_MCODE_WAKE_LIST", "AIA_CODEX_SESSIONS")}
        wl = os.path.join(self.tmp, "wake.list")
        with open(wl, "w") as f:
            f.write('version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s", "-m", "gpt-6"]\n' % self.tmp)
        os.environ["AIA_CODEX_WAKE_LIST"] = wl
        os.environ["AIA_CODEX_SESSIONS"] = os.path.join(self.tmp, "map.json")
        empty = os.path.join(self.tmp, "none.list")
        open(empty, "w").close()
        os.environ["AIA_MCODE_WAKE_LIST"] = empty
        self.old = (server.DB, server.POLL, server.tmux_items, server.sess_index)
        server._cache.clear()
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, self.tmp)
        server.POLL = None
        server.sess_index = lambda: {}
        server.tmux_items = lambda idx: []

    def tearDown(self):
        s = self.server
        s.DB, s.POLL, s.tmux_items, s.sess_index = self.old
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_a_stopped_codex_role_is_a_stand_in_and_not_a_registered_agent(self):
        items = [i for g in self.server.build_tree()["groups"] for i in g["items"]]
        it = next(i for i in items if i["name"] == "cx-role")
        self.assertEqual((it["launcher"], it["model"], it["live"]), ("codex", "gpt-6", False))
        self.assertNotIn("cx-role", self.registry.agents(self.server.DB))


if __name__ == "__main__":
    unittest.main()
