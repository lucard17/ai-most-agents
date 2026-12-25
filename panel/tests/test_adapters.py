import os, re, subprocess, sys, tempfile, unittest
import unittest.mock as mock
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import adapters, params

def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


HERE = os.path.join(os.path.dirname(__file__), "..")


class Table(unittest.TestCase):
    def test_the_panel_table_is_the_cores_list_in_the_cores_order(self):
        from aia import harness
        self.assertEqual(adapters.NAMES, tuple(harness.ADAPTERS))
        self.assertEqual(set(adapters.TABLE), set(harness.ADAPTERS))

    def test_a_pane_command_finds_its_harness(self):
        self.assertEqual([adapters.command_of(c) for c in ("minimax-code", "codex", "opencode2", "opencode.exe", "claude", "")],
                         ["mcode", "codex", "opencode", "opencode", "", ""])

    def test_apply_window_asks_only_the_matching_collector(self):
        with mock.patch.object(adapters.codex, "cached_info", return_value={"status": "working"}) as c, \
             mock.patch.object(adapters.mcode, "cached_info", side_effect=AssertionError("not mcode")):
            it = adapters.apply_window({"name": "x"}, "codex", "x", "@1")
            c.assert_called_once_with("x", "@1")
        self.assertEqual((it["launcher"], it["status"]), ("codex", "working"))
        self.assertEqual(adapters.apply_window({"name": "y"}, "claude", "y", "@2"), {"name": "y"})

    def test_a_name_in_two_wake_lists_belongs_to_the_first_harness_of_the_core(self):
        from aia import harness
        class H:
            def __init__(self, r): self.r = r
            def roles(self, cfg=None): return self.r
        fake = {"mcode": H({}), "codex": H({"dup": {"model": "a"}}), "opencode": H({"dup": {"model": "b"}, "solo": {"model": "c"}})}
        with mock.patch.dict(harness.REGISTRY, fake):
            r = adapters.roles()
        self.assertEqual(r["dup"], ("codex", {"model": "a"}))
        self.assertEqual(r["solo"][0], "opencode")

    def test_a_stopped_role_item_has_the_stopped_code_and_the_harness(self):
        it = adapters.stopped_item("r", "opencode", {"model": "m"})
        self.assertEqual((it["status"], it["launcher"], it["live"], it["model"]), ("stopped", "opencode", False, "m"))


class Policy(unittest.TestCase):
    def check(self, h, action, **kw):
        return adapters.check_action("n", {"name": "n", "launcher": h}, action, **kw)

    def test_the_same_three_refusals_for_every_harness(self):
        for h in adapters.NAMES:
            self.assertIsNone(self.check(h, "restart", force=True))
            with self.assertRaisesRegex(ValueError, h + ": доступны только"):
                self.check(h, "config")
            with self.assertRaisesRegex(ValueError, h + " не сессия Claude"):
                self.check(h, "up", provider="go")
            with self.assertRaisesRegex(ValueError, h + " не сессия Claude"):
                self.check(h, "up", changes={})
            with self.assertRaisesRegex(ValueError, h + ": force"):
                self.check(h, "up", force=True)

    def test_a_claude_session_is_not_restricted(self):
        with mock.patch.object(adapters.harness, "of", side_effect=RuntimeError):
            self.assertIsNone(adapters.check_action("c", {"name": "c"}, "config", changes={"model": "x"}))

    def test_the_core_rule_decides_when_the_item_has_no_launcher(self):
        class H: name = "codex"
        with mock.patch.object(adapters.harness, "of", return_value=H()):
            with self.assertRaises(ValueError):
                adapters.check_action("c", None, "config")

    def test_the_cards_come_from_one_table(self):
        self.assertEqual(set(params.ADAPTER_CARDS), set(adapters.NAMES))
        for h in ("codex", "opencode"):
            p = params.build("n", {"name": "n", "launcher": h, "status": "idle", "ctx": 3}, None, None, None, None, [], {})
            self.assertEqual(p["source"], h)


class OneEngineImport(unittest.TestCase):
    def test_only_the_engine_module_touches_sys_path(self):
        files = [os.path.join(HERE, "server.py")] + [os.path.join(HERE, "collectors", f) for f in os.listdir(os.path.join(HERE, "collectors")) if f.endswith(".py")]
        for f in files:
            n = len(re.findall(r"sys\.path\.insert", _read(f)))
            want = 1 if os.path.basename(f) in ("_engine.py", "server.py") else 0     # server.py: its own folder, for `import collectors`
            self.assertEqual(n, want, f)

    def test_the_engine_module_puts_src_on_the_path_once(self):
        from collectors import _engine
        import importlib
        before = sys.path.count(_engine.SRC)
        importlib.reload(_engine)                                   # a second import adds nothing
        self.assertGreaterEqual(before, 1)
        self.assertEqual(sys.path.count(_engine.SRC), before)
        self.assertTrue(os.path.isdir(os.path.join(_engine.SRC, "aia")))

    def test_a_collector_imports_cleanly_with_no_path_help(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import collectors.limits, collectors.models, collectors.adapters" % HERE],
                           capture_output=True, text=True, env=env, cwd=tempfile.gettempdir())
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
