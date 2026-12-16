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
        self.assertEqual(self.st([rec("user"), rec("assistant", "stop")]), {"status": "простой", "idle": 50})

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
        self.assertEqual(got, {"status": "простой", "idle": 9, "model": "M3.1-Flash", "ctx": 7})

    def test_no_journal_keeps_pane(self):
        got = M.info("w", pane_text=BOTTOM_B, map_path="/nonexistent", root=self.root)
        self.assertEqual(got, {"status": None, "idle": None, "model": "M3.1-Flash", "ctx": 7})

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


if __name__ == "__main__":
    unittest.main()
