"""OpenCode V2 roles: facts from the V2 service (collector), params card and the stopped stand-in in the tree."""

import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import opencode as coopencode

SID = "ses_abc123"


class Collector(unittest.TestCase):
    def test_info_maps_status_model_context_and_idle(self):
        from aia import opencode
        info = {"id": SID, "title": "oc", "model": {"id": "big-pickle", "providerID": "opencode"},
                "time": {"idle": 1000.0 * 1000}}  # idle at t=1000 s (ms epoch)
        usage = {"window": {"measured": 9000, "limit": 160000,
                            "model": {"id": "big-pickle", "providerID": "opencode"}}}
        for st, label in (("busy", "работает"), ("waiting", "ждёт вас"), ("idle", "простой")):
            with mock.patch.object(opencode, "session_id", return_value=SID), \
                    mock.patch.object(opencode, "session_info", return_value=info), \
                    mock.patch.object(opencode, "session_usage", return_value=usage), \
                    mock.patch.object(opencode, "status", return_value=(st, "why")):
                d = coopencode.info("oc", now=1060)
            self.assertEqual(d["status"], label, st)
            self.assertEqual((d["model"], d["ctx"], d["tokens"]), ("opencode/big-pickle", 6, 9000))
        self.assertEqual(d["idle"], 60)

    def test_no_session_or_no_service_is_no_data(self):
        from aia import opencode
        with mock.patch.object(opencode, "session_id", return_value=None):
            d = coopencode.info("nobody")
        self.assertEqual((d["status"], d["detail"]), (None, "нет сессии"))
        with mock.patch.object(opencode, "session_id", return_value=SID), \
                mock.patch.object(opencode, "session_info", return_value=None):
            d = coopencode.info("oc")
        self.assertEqual((d["status"], d["detail"]), (None, "сервис не отвечает"))

    def test_apply_to_item(self):
        it = {"name": "oc", "mark": "", "status": "—"}
        coopencode.apply(it, {"status": "работает", "idle": None, "model": "M", "ctx": 3, "tokens": 100})
        self.assertEqual((it["status"], it["mark"], it["model"], it["ctx"], it["tokens"], it["launcher"]),
                         ("работает", "🔨", "M", 3, 100, "opencode"))
        it = {"name": "oc", "mark": "", "status": "—"}
        coopencode.apply(it, {"status": "простой", "idle": 12, "model": None, "ctx": None})
        self.assertEqual((it["status"], it["mark"], it["idle"]), ("простой", "💤", 12))


class Params(unittest.TestCase):
    def test_opencode_card_shows_the_context_percent(self):
        from collectors import params
        p = params._opencode("oc", {"model": "opencode/big-pickle", "status": "работает", "ctx": 6, "tokens": 9000})
        rows = {r["label"]: r["value"] for r in p["groups"][0]["rows"]}
        self.assertEqual(p["source"], "opencode")
        self.assertEqual(rows["Контекст занят, %"], "6")
        self.assertEqual(rows["Токенов в контексте"], 9000)
        self.assertEqual(rows["Программа"], "opencode2")


class TmuxItems(unittest.TestCase):
    def test_opencode_window_enriched_and_claude_untouched(self):
        import subprocess
        import server
        out = "agents\t@1\toc-w\t0\topencode2\nagents\t@2\tother\t1\tclaude\n"
        real_run, real_info = subprocess.run, coopencode.cached_info
        server.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out)
        coopencode.cached_info = lambda name, wid: {"status": "работает", "idle": None, "model": "opencode/big-pickle",
                                                    "ctx": 6}
        self.addCleanup(setattr, subprocess, "run", real_run)
        self.addCleanup(setattr, coopencode, "cached_info", real_info)
        items = {i["name"]: i for i in server.tmux_items({})}
        self.assertEqual(items["oc-w"]["launcher"], "opencode")
        self.assertEqual(items["oc-w"]["ctx"], 6)
        self.assertNotIn("launcher", items["other"])


class Tree(unittest.TestCase):
    def setUp(self):
        import server
        from collectors import registry
        self.server, self.registry = server, registry
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("AIA_OPENCODE_WAKE_LIST", "AIA_CODEX_WAKE_LIST", "AIA_MCODE_WAKE_LIST")}
        wl = os.path.join(self.tmp, "wake.list")
        with open(wl, "w") as f:
            f.write('version = 1\n\n[[entry]]\nname = "oc-role"\nadapter = "opencode"\n'
                    'args = ["--cwd", "%s", "-m", "opencode/big-pickle", "--agent", "oc-role"]\n' % self.tmp)
        os.environ["AIA_OPENCODE_WAKE_LIST"] = wl
        empty = os.path.join(self.tmp, "none.list")
        open(empty, "w").close()
        os.environ["AIA_CODEX_WAKE_LIST"] = empty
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

    def test_a_stopped_opencode_role_is_a_stand_in_and_not_a_registered_agent(self):
        items = [i for g in self.server.build_tree()["groups"] for i in g["items"]]
        it = next(i for i in items if i["name"] == "oc-role")
        self.assertEqual((it["launcher"], it["model"], it["live"]), ("opencode", "opencode/big-pickle", False))
        self.assertNotIn("oc-role", self.registry.agents(self.server.DB))


if __name__ == "__main__":
    unittest.main()
