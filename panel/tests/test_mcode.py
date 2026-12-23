import base64, json, os, shutil, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import mcode as M

BOTTOM_A = "/tmp/x │ ◇ Reply with the single word ready. │ Auto │ ✦ DeepSeek-Flash-1214 · Effort default │ Context 95% left"
BOTTOM_B = "✦ M3.1-Flash · Context 93% left"
SID = "mvs_0123456789abcdef"


def rec(role, stop=None, ts=1000):
    m = {"role": role, "content": [{"type": "text", "text": "x"}], "timestamp": ts}
    if stop:
        m["stopReason"] = stop
    return json.dumps({"message_id": "m", "turn_id": "t", "message": m})


class Fs(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)

    def journal(self, lines, sid=SID, raw=None):
        enc = base64.urlsafe_b64encode(sid.encode()).decode().rstrip("=")
        d = os.path.join(self.root, "2026", "12", "16", f"07-49-56-693-session_{enc}")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "messages.jsonl")
        with open(p, "w") as f:
            f.write(raw if raw is not None else "\n".join(lines) + "\n")
        return p


class Pane(unittest.TestCase):
    def test_long_form(self):
        self.assertEqual(M.parse_pane("noise\n" + BOTTOM_A + "\n\n"), {"model": "DeepSeek-Flash-1214", "ctx": 5})

    def test_short_form(self):
        self.assertEqual(M.parse_pane(BOTTOM_B), {"model": "M3.1-Flash", "ctx": 7})

    def test_no_context(self):
        self.assertEqual(M.parse_pane("just a prompt\n> "), {"model": None, "ctx": None})
        self.assertEqual(M.parse_pane(""), {"model": None, "ctx": None})
        self.assertEqual(M.parse_pane(None), {"model": None, "ctx": None})


class Status(Fs):
    def st(self, lines):
        p = self.journal(lines)
        return M.journal_status(p, now=os.path.getmtime(p) + 50)

    def test_user_last_works(self):
        self.assertEqual(self.st([rec("assistant", "stop"), rec("user")]), {"status": "работает", "idle": None})

    def test_assistant_stop_idle(self):
        self.assertEqual(self.st([rec("user"), rec("assistant", "stop")]), {"status": "простой", "idle": 50, "detail": "stop"})

    def test_tool_use_and_no_stop_work(self):
        self.assertEqual(self.st([rec("user"), rec("assistant", "toolUse")])["status"], "работает")
        self.assertEqual(self.st([rec("user"), rec("assistant")])["status"], "работает")

    def test_empty_corrupt_missing(self):
        none = {"status": None, "idle": None}
        self.assertEqual(M.journal_status(self.journal([], raw=""), now=1), none)
        self.assertEqual(M.journal_status(self.journal([], raw="{broken\n\x00\xff"), now=1), none)
        self.assertEqual(M.journal_status(os.path.join(self.root, "nope"), now=1), none)
        self.assertEqual(M.journal_status(None, now=1), none)

    def test_big_file_last_record_found_from_tail(self):
        p = self.journal([], raw="\n".join([rec("user")] * 3000 + [rec("assistant", "stop")]) + "\n")
        self.assertGreater(os.path.getsize(p), 200_000)
        self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 1)["status"], "простой")

    def test_tail_only(self):
        p = self.journal([], raw="\n".join([rec("user")] * 3000 + [rec("assistant", "stop")]) + "\n")
        got = []
        real = open

        def spy(*a, **k):
            fh = real(*a, **k)
            orig = fh.read
            fh.read = lambda n=-1: (got.append(n), orig(n))[1]
            return fh
        M._open = spy
        self.addCleanup(setattr, M, "_open", open)
        M.journal_status(p, now=1)
        self.assertTrue(got and all(0 < n <= 70_000 for n in got), got)


class Lookup(Fs):
    def test_find_dir_by_base64url(self):
        p = self.journal([rec("user")])
        self.assertEqual(M.find_journal(SID, root=self.root), p)
        self.assertIsNone(M.find_journal("mvs_other", root=self.root))
        self.assertIsNone(M.find_journal("", root=self.root))
        self.assertIsNone(M.find_journal(SID, root=os.path.join(self.root, "none")))

    def test_session_id_map(self):
        f = os.path.join(self.root, "map.json")
        with open(f, "w") as fh:
            fh.write(json.dumps({"mcode-a": SID}))
        self.assertEqual(M.session_id("mcode-a", path=f), SID)
        self.assertIsNone(M.session_id("zzz", path=f))
        self.assertIsNone(M.session_id("a", path=os.path.join(self.root, "none")))


class Info(Fs):
    def test_info_combines(self):
        p = self.journal([rec("user"), rec("assistant", "stop")])
        f = os.path.join(self.root, "map.json")
        with open(f, "w") as fh:
            fh.write(json.dumps({"w": SID}))
        got = M.info("w", pane_text=BOTTOM_B, map_path=f, root=self.root, now=os.path.getmtime(p) + 9)
        self.assertEqual(got, {"status": "простой", "idle": 9, "model": "M3.1-Flash", "ctx": 7, "detail": "stop"})

    def test_no_journal_keeps_pane(self):
        got = M.info("w", pane_text=BOTTOM_B, map_path="/nonexistent", root=self.root)
        self.assertEqual(got, {"status": None, "idle": None, "model": "M3.1-Flash", "ctx": 7, "detail": "нет сессии"})

    def test_env_overrides(self):
        os.environ["AIA_MCODE_SESSIONS"] = "/x/map.json"
        os.environ["AIA_MCODE_ROOT"] = "/x/root"
        self.addCleanup(os.environ.pop, "AIA_MCODE_SESSIONS", None)
        self.addCleanup(os.environ.pop, "AIA_MCODE_ROOT", None)
        self.assertEqual(M.map_path(), "/x/map.json")
        self.assertEqual(M.sessions_root(), "/x/root")


class Enrich(unittest.TestCase):
    def test_apply_to_item(self):
        it = {"name": "w", "mark": "", "status": "—"}
        M.apply(it, {"status": "работает", "idle": None, "model": "M", "ctx": 3})
        self.assertEqual((it["status"], it["mark"], it["model"], it["ctx"], it["launcher"]), ("работает", "🔨", "M", 3, "mcode"))
        it = {"name": "w", "mark": "", "status": "—"}
        M.apply(it, {"status": None, "idle": None, "model": "M", "ctx": None})
        self.assertEqual((it["status"], it["model"], it["launcher"]), ("—", "M", "mcode"))
        self.assertNotIn("ctx", it)

    def test_item_keeps_idle_when_present(self):
        it = {"name": "w", "mark": "", "status": "—"}
        M.apply(it, {"status": "простой", "idle": 12, "model": None, "ctx": None})
        self.assertEqual((it["status"], it["mark"], it["idle"]), ("простой", "💤", 12))


class TmuxItems(unittest.TestCase):
    def test_mcode_window_enriched_and_claude_untouched(self):
        import subprocess
        import server
        out = "agents\t@1\tmcode-w\t0\tminimax-code\nagents\t@2\tother\t1\tclaude\n"
        real_run, real_info = subprocess.run, M.cached_info
        server.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out)
        M.cached_info = lambda name, wid: {"status": "работает", "idle": None, "model": "M3.1-Flash", "ctx": 7}
        self.addCleanup(setattr, server.subprocess, "run", real_run)
        self.addCleanup(setattr, M, "cached_info", real_info)
        items = {i["name"]: i for i in server.tmux_items({})}
        w = items["mcode-w"]
        self.assertEqual((w["launcher"], w["status"], w["model"], w["ctx"]), ("mcode", "работает", "M3.1-Flash", 7))
        self.assertEqual(items["other"]["status"], "—")
        self.assertNotIn("launcher", items["other"])


class Registry(unittest.TestCase):
    """build_tree: an mcode window is not a Claude agent — no registry row, no play button after it closes."""

    def setUp(self):
        import sqlite3
        import server
        from collectors import registry
        self.server, self.registry = server, registry
        os.environ["AIA_MCODE_WAKE_LIST"] = os.path.join(tempfile.mkdtemp(), "nonewake.list")
        self.addCleanup(os.environ.pop, "AIA_MCODE_WAKE_LIST", None)
        os.environ["AIA_CODEX_WAKE_LIST"] = os.path.join(tempfile.mkdtemp(), "nonewake.list")
        self.addCleanup(os.environ.pop, "AIA_CODEX_WAKE_LIST", None)
        self.old = (server.DB, server.POLL, server.tmux_items, server.sess_index)
        server._cache.clear()
        server.DB = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(server.DB, tempfile.mkdtemp())
        server.POLL = None
        server.sess_index = lambda: {}
        self.addCleanup(lambda: setattr(server, "DB", self.old[0]))
        self.addCleanup(lambda: setattr(server, "POLL", self.old[1]))
        self.addCleanup(lambda: setattr(server, "tmux_items", self.old[2]))
        self.addCleanup(lambda: setattr(server, "sess_index", self.old[3]))

    def names(self):
        return [i["name"] for g in self.server.build_tree()["groups"] for i in g["items"]]

    def test_mcode_not_touched_in_registry_and_leaves_no_stand_in(self):
        mc = {"name": "mc", "mark": "", "status": "работает", "mux": "tmux", "launcher": "mcode", "window": "@9", "model": "M", "ctx": 3}
        self.server.tmux_items = lambda idx: [dict(mc)]
        self.assertEqual(self.names(), ["mc"])
        self.assertNotIn("mc", self.registry.agents(self.server.DB))
        self.server.tmux_items = lambda idx: []                     # the window closed
        self.assertNotIn("mc", self.names())

    def test_claude_item_still_touched(self):
        self.server.sess_index = lambda: {"c": {}}
        self.server.tmux_items = lambda idx: [{"name": "c", "mark": "", "status": "простой", "mux": "tmux", "model": "m"}]
        self.names()
        self.assertIn("c", self.registry.agents(self.server.DB))

    def test_a_stopped_ephemeral_session_is_forgotten_from_the_registry(self):
        import json as _json
        d = tempfile.mkdtemp()
        os.environ["AIA_DATA_DIR"] = d
        self.addCleanup(os.environ.pop, "AIA_DATA_DIR", None)
        os.makedirs(os.path.join(d, "recipes"))
        with open(os.path.join(d, "recipes", "worker-7.json"), "w") as f:
            f.write(_json.dumps({"name": "worker-7", "ephemeral": True, "args": []}))
        self.registry.touch(self.server.DB, ["worker-7"])
        self.registry.touch(self.server.DB, ["keeper"])
        self.assertNotIn("worker-7", self.names())                 # stopped ephemeral: no "не запущен" stand-in
        self.assertNotIn("worker-7", self.registry.agents(self.server.DB))
        self.assertIn("keeper", self.names())                      # ordinary stopped agent stays
        self.registry.touch(self.server.DB, ["worker-7"])
        self.server.sess_index = lambda: {"worker-7": {}}
        self.server.tmux_items = lambda idx: [{"name": "worker-7", "mark": "", "status": "простой", "mux": "tmux", "model": "m"}]
        self.assertEqual(self.names().count("worker-7"), 1)        # live ephemeral is shown as usual

    def test_claude_role_name_reused_by_mcode_window_still_shown(self):
        self.registry.touch(self.server.DB, ["x"])                  # known Claude role, not running
        self.server.tmux_items = lambda idx: [{"name": "x", "mark": "", "status": "—", "mux": "tmux", "launcher": "mcode", "window": "@9", "model": "M"}]
        self.assertEqual(self.names().count("x"), 1)

    def wake(self, body):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "wake.list")
        with open(f, "w") as fh:
            fh.write(body)
        os.environ["AIA_MCODE_WAKE_LIST"] = f

    def test_stopped_mcode_role_from_the_wake_list_is_shown_with_play(self):
        self.wake('[[entry]]\nname = "mc-role"\nadapter = "mcode"\nargs = ["--cwd", "/tmp/x", "--model", "minimax/DeepSeek-Flash", "--no-ptc"]\n')
        self.server.tmux_items = lambda idx: []
        items = [i for g in self.server.build_tree()["groups"] for i in g["items"] if i["name"] == "mc-role"]
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual((it["launcher"], it["live"], it["status"], it["model"]), ("mcode", False, "не запущен", "minimax/DeepSeek-Flash"))
        self.assertNotIn("mc-role", self.registry.agents(self.server.DB))      # not a Claude agent: never in the registry

    def test_a_live_mcode_window_is_not_doubled_by_the_wake_list_role(self):
        self.wake('[[entry]]\nname = "mc-role"\nadapter = "mcode"\nargs = ["--cwd", "/tmp/x", "--model", "m", "--no-ptc"]\n')
        self.server.tmux_items = lambda idx: [{"name": "mc-role", "mark": "🔨", "status": "работает", "mux": "tmux", "launcher": "mcode",
                                               "window": "@9", "model": "m", "ctx": 3}]
        self.assertEqual(self.names().count("mc-role"), 1)

    def test_a_stopped_mcode_role_in_the_registry_is_shown_once_as_mcode(self):
        # saving categories with a `rank` puts a shown-only mcode role into `agents` (pos); the tree must still
        # show it once — as the wake-list role with launcher mcode, not as both a known agent and an mcode role
        self.wake('[[entry]]\nname = "mc-role"\nadapter = "mcode"\nargs = ["--cwd", "/tmp/x", "--model", "m", "--no-ptc"]\n')
        self.server.tmux_items = lambda idx: []
        self.registry.set_groups(self.server.DB, {"order": ["g"], "assign": {}, "rank": ["mc-role"]}, shown={"mc-role"})
        self.assertIn("mc-role", self.registry.agents(self.server.DB))
        items = [i for g in self.server.build_tree()["groups"] for i in g["items"] if i["name"] == "mc-role"]
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["launcher"], items[0]["status"]), ("mcode", "не запущен"))

    def test_tmux_items_skips_mcode_for_a_claude_session(self):
        import subprocess
        import server
        out = "agents\t@1\tw\t0\tminimax-code\n"
        real_run, real_info = subprocess.run, M.cached_info
        server.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out)
        M.cached_info = lambda name, wid: self.fail("must not be called")
        self.addCleanup(setattr, server.subprocess, "run", real_run)
        self.addCleanup(setattr, M, "cached_info", real_info)
        items = server.tmux_items({"w": {"status": "idle", "pid": 1, "sid": None, "updated": None}})
        self.assertNotEqual(items[0].get("launcher"), "mcode")


class Stale(Fs):
    def test_tool_result_last_recent_works_old_unknown(self):
        p = self.journal([rec("user"), rec("assistant", "toolUse"), rec("toolResult")])
        self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 30)["status"], "работает")
        self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 601), {"status": None, "idle": None})

    def test_user_and_tooluse_stale_unknown(self):
        for last in (rec("user"), rec("assistant", "toolUse")):
            p = self.journal([rec("assistant", "stop"), last])
            self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 700)["status"], None)

    def test_stop_stays_idle_however_old(self):
        p = self.journal([rec("user"), rec("assistant", "stop")])
        self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 7200), {"status": "простой", "idle": 7200, "detail": "stop"})

    def test_last_record_longer_than_tail(self):
        big = json.dumps({"message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "x" * 200_000}]}})
        p = self.journal([rec("user"), big])
        self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 1)["status"], "простой")


class Reasons(Fs):
    def test_any_reason_but_tooluse_is_idle_with_raw_detail(self):
        for r in ("length", "error", "aborted", "somethingNew"):
            p = self.journal([rec("user"), rec("assistant", r)])
            self.assertEqual(M.journal_status(p, now=os.path.getmtime(p) + 5), {"status": "простой", "idle": 5, "detail": r})

    def test_weird_reason_values_do_not_crash(self):
        for r in (5, ["x"], {"a": 1}, ""):
            p = self.journal([rec("user"), json.dumps({"message": {"role": "assistant", "stopReason": r}})])
            self.assertIn(M.journal_status(p, now=os.path.getmtime(p) + 1)["status"], ("работает", "простой", None))

    def test_no_session_entry_label_and_pane_kept(self):
        f = os.path.join(self.root, "map.json")
        with open(f, "w") as fh:
            fh.write("{}")
        got = M.info("w", pane_text=BOTTOM_B, map_path=f, root=self.root)
        self.assertEqual((got["status"], got["detail"], got["model"]), (None, "нет сессии", "M3.1-Flash"))
        it = M.apply({"name": "w", "mark": "", "status": "—"}, got)
        self.assertEqual((it["status"], it["detail"]), ("—", "нет сессии"))


class PathCache(Fs):
    def setUp(self):
        super().setUp()
        M._paths.clear()

    def test_dir_found_once_and_forgotten_with_the_window(self):
        p = self.journal([rec("user")])
        n = []
        real = M.glob.glob
        M.glob.glob = lambda *a, **k: (n.append(1), real(*a, **k))[1]
        self.addCleanup(setattr, M.glob, "glob", real)
        self.assertEqual(M.find_journal_cached("@1", SID, root=self.root), p)
        self.assertEqual(M.find_journal_cached("@1", SID, root=self.root), p)
        self.assertEqual(len(n), 1)
        M.forget_except({"@2"})
        self.assertNotIn("@1", M._paths)


if __name__ == "__main__":
    unittest.main()
