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

    def test_provider_sessions_lists_live_sessions_by_the_providers_launcher(self):
        tree = {"groups": [{"name": "g", "items": [
            {"name": "a", "launcher": "claude-go", "live": True, "status": "простой"},
            {"name": "b", "launcher": "claude-tesla", "live": True, "status": "работает"},
            {"name": "c", "launcher": "codex", "status": "простой"},
            {"name": "d", "launcher": "claude-go", "live": False, "status": "не запущен"},
            {"name": "e", "launcher": "", "status": "простой"},
            {"name": "f", "launcher": "mcode", "status": "простой"},
        ]}]}
        self.assertEqual(actions.provider_sessions(tree),
                         {"go": ["a"], "tesla": ["b"], "codex": ["c"], "mcode": ["f"]})

    def test_ephemeral_names_reads_the_recipe_mark(self):
        old = os.environ.get("AIA_DATA_DIR")
        d = tempfile.mkdtemp()
        os.environ["AIA_DATA_DIR"] = d
        try:
            os.makedirs(os.path.join(d, "recipes"))
            with open(os.path.join(d, "recipes", "worker-1.json"), "w") as f:
                json.dump({"name": "worker-1", "ephemeral": True, "args": []}, f)
            with open(os.path.join(d, "recipes", "keeper.json"), "w") as f:
                json.dump({"name": "keeper", "args": []}, f)
            with open(os.path.join(d, "recipes", "broken.json"), "w") as f:
                f.write("{not json")
            self.assertEqual(actions.ephemeral_names(), {"worker-1"})
        finally:
            if old is None:
                os.environ.pop("AIA_DATA_DIR", None)
            else:
                os.environ["AIA_DATA_DIR"] = old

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

    def test_a_busy_refusal_of_the_engine_is_a_readable_error(self):
        old = actions._run
        actions._run = lambda argv, t: (3, "aia close: session deployer is busy: restart of deployer pid 5 since 21:04\n")
        try:
            r = actions.run("close", "deployer", "", False, N)
        finally:
            actions._run = old
        self.assertEqual(r["rc"], 3)
        self.assertTrue(r["out"].startswith("Занято"))
        self.assertIn("restart of deployer pid 5", r["out"])
        self.assertEqual(r["ask"], "")

    def test_claim_refuses_the_same_name_and_action_twice(self):
        actions.claim("x", "up")
        self.addCleanup(actions.release, "x", "up")
        with self.assertRaises(actions.AlreadyRunning):
            actions.claim("x", "up")
        actions.claim("x", "close")                           # another action on the same name is not the same click
        actions.release("x", "close")

    def test_clear_stale_leaves_the_window_when_the_session_is_locked(self):
        import subprocess as sp
        src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src")
        d = tempfile.mkdtemp()
        old_env = os.environ.get("AIA_STATE_DIR")
        os.environ["AIA_STATE_DIR"] = d
        holder = sp.Popen([sys.executable, "-c", "import time; from aia import locks; l=locks.session('busyname',0); l.__enter__(); "
                           "print('ok',flush=True); time.sleep(30)"], env=dict(os.environ, PYTHONPATH=src), stdout=sp.PIPE)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), b"ok")
        killed = []
        old = actions._kill_stale_windows
        actions._kill_stale_windows = lambda n: killed.append(n)
        try:
            actions._clear_stale("busyname")
        finally:
            actions._kill_stale_windows = old
            if old_env is None:
                os.environ.pop("AIA_STATE_DIR", None)
            else:
                os.environ["AIA_STATE_DIR"] = old_env
        self.assertEqual(killed, [])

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

    def test_config_argv_whitelist_and_dry(self):
        A = actions.AIA
        self.assertEqual(actions.build("config", "a-b", "", False, N, changes={"tiers": "20,35,50", "ping.pct": 60, "window": None}),
                         [A, "session", "set", "a-b", "tiers=20,35,50", "ping.pct=60", "window=default", "--json"])
        self.assertEqual(actions.build("config", "a-b", "", True, N, changes={"model": "m-x"}),
                         [A, "session", "set", "a-b", "model=m-x", "--json", "--dry"])

    def test_config_refusals(self):
        bad = [{}, None, [], {"role": "x"}, {"model": ""}, {"model": "  "}, {"model": "a\nb"}, {"model": "a\0b"}, {"model": "x" * 301},
               {"model": True}, {"model": ["a"]}, {"model": {"a": 1}}, {"ping.pct": 1.5}]
        for ch in bad:
            with self.assertRaises(ValueError, msg=repr(ch)[:60]):
                actions.build("config", "a-b", "", True, N, changes=ch)
        for name in ("zzz", "a b", "../x"):
            with self.assertRaises(ValueError, msg=name):
                actions.build("config", name, "", True, N, changes={"model": "m"})
        with self.assertRaises(ValueError):
            actions.build("config", "a-b", "go", True, N, changes={"model": "m"})          # provider rides in changes
        with self.assertRaises(ValueError):
            actions.build("config", "a-b", "", True, N, changes={"model": "m"}, force=True)
        with self.assertRaises(ValueError):
            actions.build("up", "a-b", "", True, N, changes={"model": "m"})                # changes only for config
        # a dict has each key once and only the engine's keys pass, so the count is bounded by the whitelist (no separate limit)
        self.assertLessEqual(len(actions.edit_keys()), 20)
        # the limit values pass
        self.assertEqual(len(actions.build("config", "a-b", "", True, N, changes={"home": "x" * 300})), 7)

    def test_config_keys_are_the_engines_list(self):
        sys.path.insert(0, actions.SRC)
        from aia import session_edit
        self.assertEqual(actions.edit_keys(), tuple(session_edit.KEYS))

    def test_force_for_restart_and_close(self):
        A = actions.AIA
        self.assertEqual(actions.build("restart", "a-b", "", False, N, force=True), [A, "restart", "run", "a-b", "--force"])
        self.assertEqual(actions.build("restart", "a-b", "", True, N, model="m-x", force=True), [A, "restart", "run", "a-b", "--model", "m-x", "--force", "--dry"])
        self.assertEqual(actions.build("close", "a-b", "", False, N, force=True), [A, "close", "a-b", "--yes", "--force"])
        self.assertEqual(actions.build("close", "a-b", "", True, N, force=True), [A, "close", "a-b", "--force"])
        for a in ("up", "compact", "forget"):
            with self.assertRaises(ValueError, msg=a):
                actions.build(a, "a-b", "", True, N, force=True)
        self.assertNotIn("--force", actions.build("restart", "a-b", "", False, N))

    def test_ask_marks_the_refusals_the_panel_asks_about(self):
        self.assertEqual(actions._ask("close", 1, "aia: a-b is not idle (status busy) — closing it would lose a turn; --force closes it anyway"), "force")
        self.assertEqual(actions._ask("restart", 1, "aia restart: a-b is not idle (background, state blocked) — --force restarts anyway"), "force")
        self.assertEqual(actions._ask("up", 1, "aia: a-b is already live (pid 1) — not started twice (restart: aia restart run a-b)"), "restart")
        self.assertEqual(actions._ask("close", 1, "aia: a-b is not live"), "")
        self.assertEqual(actions._ask("up", 0, "ok"), "")
        self.assertEqual(actions._ask("compact", 1, "not idle"), "")

    def test_config_journal_has_key_names_only_and_result_is_parsed(self):
        import sqlite3
        from collectors import registry
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        old = actions._run
        actions._run = lambda argv, t: (1, json.dumps({"applied": {}, "restart": [], "now": [], "errors": {"cwd": "no directory /secret/place"}}))
        try:
            r = actions.run("config", "a-b", "", False, N, db=db, changes={"cwd": "/secret/place", "ping.pct": "60"})
            d = actions.run("config", "a-b", "", True, N, db=db, changes={"cwd": "/secret/place"})
        finally:
            actions._run = old
        self.assertEqual(r["result"]["errors"], {"cwd": "no directory /secret/place"})
        rows = registry.recent(db, 5)
        self.assertEqual(len(rows), 1)                                 # the dry call writes nothing
        self.assertEqual((rows[0]["kind"], rows[0]["detail"], rows[0]["rc"]), ("config", "keys=cwd,ping.pct", 1))
        self.assertNotIn("secret", json.dumps(rows))
        self.assertIn("--dry", d["cmd"])

    def test_restart_force_is_journaled_as_a_word(self):
        import sqlite3
        from collectors import registry
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        calls = []
        old = actions._run
        actions._run = lambda argv, t: calls.append(argv) or (0, "ok")
        try:
            actions.run("restart", "a-b", "", False, N, db=db, force=True)
        finally:
            actions._run = old
        self.assertEqual(calls, [[actions.AIA, "restart", "run", "a-b", "--force"]])
        self.assertEqual(registry.recent(db, 1)[0]["detail"], "provider=- model=- force")

    def test_remote_refuses_config_and_force(self):
        item = {"name": "x@n", "remote_name": "x", "node": "n", "window": "w"}
        spec = {"actions": {"restart": ["echo", "{name}"]}}
        for kw in ({"changes": {"model": "m"}}, {"force": True}):
            with self.assertRaises(ValueError, msg=kw):
                actions.run_remote("restart", item, spec, **kw)
        with self.assertRaises(ValueError):
            actions.run_remote("config", item, spec, changes={"model": "m"})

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
            got = actions.provider_models()
            self.assertEqual(got["go"], ["m-base", "m-opus", "m-haiku", "m-ctx2", "m-ctx1"])
            self.assertNotIn("tesla", got)                                   # no profile — no entry (the plain claude alias has the engine's own list)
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
            self.assertEqual({k: v for k, v in actions.provider_models().items() if k != "claude"}, {})
        finally:
            if old is None:
                os.environ.pop("AI_DELEGATE_PROVIDERS_DIR", None)
            else:
                os.environ["AI_DELEGATE_PROVIDERS_DIR"] = old
            import shutil
            shutil.rmtree(d)

    def test_recipe_launcher_reads_the_recorded_launcher(self):
        import shutil
        d = tempfile.mkdtemp()
        old = os.environ.get("AIA_DATA_DIR")
        os.environ["AIA_DATA_DIR"] = d
        try:
            os.makedirs(os.path.join(d, "recipes"), exist_ok=True)
            with open(os.path.join(d, "recipes", "bg.json"), "w") as f:
                json.dump({"name": "bg", "launcher": "claude-minimax", "cwd": d, "args": []}, f)
            self.assertEqual(actions.recipe_launcher("bg"), "claude-minimax")
            self.assertEqual(actions.recipe_launcher("nobody"), "")
        finally:
            if old is None:
                os.environ.pop("AIA_DATA_DIR", None)
            else:
                os.environ["AIA_DATA_DIR"] = old
            shutil.rmtree(d, ignore_errors=True)

    def test_provider_defaults_from_the_profile_the_config_object_and_plain_claude(self):
        import shutil
        d, c = tempfile.mkdtemp(), tempfile.mkdtemp()
        old_d, old_c = os.environ.get("AI_DELEGATE_PROVIDERS_DIR"), os.environ.get("AIA_CONFIG_HOME")
        os.environ["AI_DELEGATE_PROVIDERS_DIR"], os.environ["AIA_CONFIG_HOME"] = d, c
        try:
            with open(os.path.join(c, "config.json"), "w") as f:
                json.dump({"providers": {"claude": "claude", "go": "claude-go", "minimax": "claude-minimax"},
                           "minimax": {"base_url": "https://api.minimax.io/anthropic", "model": "DeepSeek-Flash",
                                       "window": 400000}}, f)
            with open(os.path.join(d, "go.json"), "w") as f:
                json.dump({"model": "m-base"}, f)
            self.assertEqual(actions.provider_defaults(), {"claude": "sonnet", "go": "m-base", "minimax": "DeepSeek-Flash"})
        finally:
            for k, v in (("AI_DELEGATE_PROVIDERS_DIR", old_d), ("AIA_CONFIG_HOME", old_c)):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(c, ignore_errors=True)

    def test_the_service_path_gets_the_directories_claude_lives_in(self):
        """Live 2026-12-17: the panel service's bare PATH had no `claude`, so `session_show` saw every session as stopped."""
        d = tempfile.mkdtemp()
        old_path, old_env = os.environ.get("PATH"), actions.ENV_PATH
        try:
            os.environ["PATH"] = "/nonexistent-dir-for-test"
            actions.ENV_PATH = d + ":/nonexistent-other-dir"
            actions._ensure_path()
            parts = os.environ["PATH"].split(":")
            self.assertIn(d, parts)
            self.assertEqual(parts.count(d), 1)
            self.assertIn("/nonexistent-dir-for-test", parts)
            actions._ensure_path()                                  # idempotent
            self.assertEqual(os.environ["PATH"].split(":").count(d), 1)
        finally:
            actions.ENV_PATH = old_env
            os.environ["PATH"] = old_path or ""
            import shutil
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
