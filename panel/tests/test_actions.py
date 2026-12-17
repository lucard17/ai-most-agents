import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import actions

N = {"a-b", "deployer"}

_CFG = tempfile.mkdtemp()      # the provider aliases come from the aia config: a private one for the tests
with open(os.path.join(_CFG, "config.json"), "w") as _f:
    json.dump({"providers": {"go": "claude-go", "tesla": "claude-tesla"}}, _f)
os.environ["AIA_CONFIG_HOME"] = _CFG


class T(unittest.TestCase):
    def test_aia_is_the_one_of_this_repo(self):
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(actions.AIA, os.path.join(repo, "bin", "aia"))
        self.assertTrue(os.path.exists(actions.AIA))
        self.assertFalse(hasattr(actions, "BIN"))
        self.assertNotIn("my-" + "workbench", open(actions.__file__).read())

    def test_providers_are_the_config_keys(self):
        self.assertEqual(actions.providers(), ["claude", "go", "tesla"])

    def test_up_and_restart_argv(self):
        A = actions.AIA
        self.assertEqual(actions.build("up", "deployer", "go", True, N), [A, "up", "deployer", "--provider", "go", "--dry"])
        self.assertEqual(actions.build("up", "deployer", "", False, N), [A, "up", "deployer"])
        self.assertEqual(actions.build("restart", "a-b", "", False, N), [A, "restart", "run", "a-b"])
        self.assertEqual(actions.build("restart", "a-b", "tesla", True, N), [A, "restart", "run", "a-b", "--provider", "tesla", "--dry"])

    def test_close_argv(self):
        A = actions.AIA
        self.assertEqual(actions.build("close", "deployer", "", True, N), [A, "close", "deployer"])
        self.assertEqual(actions.build("close", "deployer", "", False, N), [A, "close", "deployer", "--yes"])

    def test_compact_argv_is_aimost_inbox_put(self):
        self.assertIsNone(actions.build("compact", "deployer", "", True, N))              # показ без команды
        argv = actions.build("compact", "deployer", "", False, N)
        self.assertEqual(os.path.basename(argv[0]), "aimost")
        self.assertEqual(argv[1:], ["inbox", "put", "deployer", actions.COMPACT_TEXT.format(n="deployer"), "--from", actions.SENDER, "--kind", "message"])
        self.assertIsNone(actions.build("forget", "deployer", "", False, N))

    def test_compact_without_aimost_is_a_clear_error(self):
        old = actions.ENV_PATH, os.environ["PATH"]
        actions.ENV_PATH, os.environ["PATH"] = "/nonexistent", "/nonexistent"
        try:
            r = actions.run("compact", "deployer", "", False, N)
        finally:
            actions.ENV_PATH, os.environ["PATH"] = old
        self.assertEqual(r["rc"], 127)
        self.assertIn("aimost не найден", r["out"])

    def test_refusals(self):
        for a, n, p in [("rm", "deployer", ""), ("up", "x y", ""), ("up", "unknown", ""), ("up", "deployer", "evil"), ("up", "; ls", ""), ("up", "../x", ""),
                        ("close", "deployer", "go"), ("up", "deployer\n", "")]:
            with self.assertRaises(ValueError, msg=(a, n, p)):
                actions.build(a, n, p, True, N)

    def test_model_on_up_and_restart(self):
        A = actions.AIA
        M = "Qwen3/Flash-32B:@+[1m]"
        self.assertEqual(actions.build("up", "deployer", "", True, N, model=M),
                         [A, "up", "deployer", "--model", M, "--dry"])
        self.assertEqual(actions.build("restart", "a-b", "go", False, N, model="m-x"),
                         [A, "restart", "run", "a-b", "--provider", "go", "--model", "m-x"])
        self.assertEqual(actions.build("up", "deployer", "go", True, N, model="m-x"),
                         [A, "up", "deployer", "--provider", "go", "--model", "m-x", "--dry"])

    def test_model_is_refused_for_other_actions_and_bad_strings(self):
        for action in ("close", "compact", "forget"):
            with self.assertRaises(ValueError, msg=action):
                actions.build(action, "deployer", "", True, N, model="m-x")
        for bad in ("m x", "-x", "a;b", "m\n", "m" * 102):
            with self.assertRaises(ValueError, msg=bad):
                actions.build("up", "deployer", "", True, N, model=bad)

    def test_run_journals_the_model(self):
        import sqlite3
        from collectors import registry
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        calls = []
        old = actions._run
        actions._run = lambda argv, t: calls.append(argv) or (0, "ok")
        try:
            r = actions.run("restart", "deployer", "go", False, N, db=db, model="m-x")
        finally:
            actions._run = old
        self.assertEqual(r["rc"], 0)
        self.assertEqual(calls, [[actions.AIA, "restart", "run", "deployer", "--provider", "go", "--model", "m-x"]])
        self.assertEqual(registry.recent(db, 1)[0]["detail"], "provider=go model=m-x")

    def test_provider_models_from_profiles(self):
        d = tempfile.mkdtemp()
        old = os.environ.get("AI_DELEGATE_PROVIDERS_DIR")
        os.environ["AI_DELEGATE_PROVIDERS_DIR"] = d
        try:
            with open(os.path.join(d, "go.json"), "w") as f:
                json.dump({"model": "m-base", "env": {"ANTHROPIC_DEFAULT_OPUS_MODEL": "m-opus",
                                                      "ANTHROPIC_DEFAULT_SONNET_MODEL": "m-base",
                                                      "ANTHROPIC_DEFAULT_HAIKU_MODEL": "m-haiku"}}, f)
            with open(os.path.join(d, "go.aia.json"), "w") as f:
                json.dump({"max_context": {"m-ctx2": 300000, "m-base": 100000, "m-ctx1": 200000}}, f)
            self.assertEqual(actions.provider_models(),
                             {"go": ["m-base", "m-opus", "m-haiku", "m-ctx2", "m-ctx1"]})
        finally:
            if old is None:
                os.environ.pop("AI_DELEGATE_PROVIDERS_DIR", None)
            else:
                os.environ["AI_DELEGATE_PROVIDERS_DIR"] = old
            import shutil
            shutil.rmtree(d)

    def test_provider_models_without_profiles_is_empty(self):
        d = tempfile.mkdtemp()
        old = os.environ.get("AI_DELEGATE_PROVIDERS_DIR")
        os.environ["AI_DELEGATE_PROVIDERS_DIR"] = d
        try:
            self.assertEqual(actions.provider_models(), {})
        finally:
            if old is None:
                os.environ.pop("AI_DELEGATE_PROVIDERS_DIR", None)
            else:
                os.environ["AI_DELEGATE_PROVIDERS_DIR"] = old
            import shutil
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
