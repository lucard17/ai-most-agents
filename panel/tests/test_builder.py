"""The «new agent» form: argv of `aia tab open`, the name and directory checks, the role listing."""
import json, os, shutil, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import actions, registry

_CFG = tempfile.mkdtemp()
_ROLES = tempfile.mkdtemp()
with open(os.path.join(_ROLES, "builder.md"), "w") as f:
    f.write("---\nname: builder\ndescription: Builds things\n  and more\n---\nbody\n")
with open(os.path.join(_ROLES, "longone.md"), "w") as f:
    f.write("---\ndescription: " + "x" * 300 + "\n---\n")
with open(os.path.join(_ROLES, "plain.md"), "w") as f:
    f.write("no frontmatter\n")
with open(os.path.join(_ROLES, "notes.txt"), "w") as f:
    f.write("not a role\n")
with open(os.path.join(_CFG, "config.json"), "w") as f:
    json.dump({"providers": {"go": "claude-go"}, "tab": {"agent_dirs": [_ROLES, "/nonexistent-dir-for-test"]}}, f)


def setUpModule():      # the config is private to these tests: test_actions sets its own at import time
    global _OLD
    _OLD = os.environ.get("AIA_CONFIG_HOME")
    os.environ["AIA_CONFIG_HOME"] = _CFG


def tearDownModule():
    if _OLD is None:
        os.environ.pop("AIA_CONFIG_HOME", None)
    else:
        os.environ["AIA_CONFIG_HOME"] = _OLD


A = actions.AIA
ROLES = ["builder", "plain"]
TAKEN = {"taken", "deployer"}


class Roles(unittest.TestCase):
    def test_listing(self):
        r = {x["name"]: x["description"] for x in actions.list_roles()}
        self.assertEqual(sorted(r), ["builder", "longone", "plain"])
        self.assertEqual(r["builder"], "Builds things")        # the first line only
        self.assertEqual(r["plain"], "")
        self.assertEqual(len(r["longone"]), 160)

    def test_role_starting_with_a_dash_is_skipped(self):
        d = tempfile.mkdtemp()
        for n in ("-x.md", "ok.md", "bad name.md"):
            open(os.path.join(d, n), "w").close()
        try:
            self.assertEqual([x["name"] for x in actions.list_roles([d])], ["ok"])
        finally:
            shutil.rmtree(d)

    def test_first_dir_wins_and_sorted(self):
        other = tempfile.mkdtemp()
        with open(os.path.join(other, "builder.md"), "w") as f:
            f.write("---\ndescription: shadowed\n---\n")
        try:
            got = actions.list_roles([_ROLES, other])
            self.assertEqual([x["name"] for x in got], ["builder", "longone", "plain"])
            self.assertEqual(got[0]["description"], "Builds things")
        finally:
            shutil.rmtree(other)


class New(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def b(self, kind, name, role="", dir="", provider="", model=""):
        return actions.build_new(kind, name, role, dir, provider, TAKEN, ROLES, model=model)

    def test_role_form(self):
        self.assertEqual(self.b("role", "builder-2", role="builder"),
                         [A, "tab", "open", "builder", "--session", "agents", "--name", "builder-2", "--new"])

    def test_dir_form(self):
        self.assertEqual(self.b("dir", "scratch", dir=self.d),
                         [A, "tab", "open", "scratch", "--session", "agents", "--cwd", self.d, "--new"])

    def test_dir_tilde_is_expanded(self):
        argv = self.b("dir", "scratch", dir="~")
        self.assertEqual(argv[argv.index("--cwd") + 1], os.path.expanduser("~"))

    def test_bad_names(self):
        for n in ["", "a b", "x;ls", "$(id)", "a/b", "../x", "-x", "UPPER", "n\n", "a" * 61, "`id`", "a|b", "a&b", "a'b"]:
            with self.assertRaises(ValueError, msg=n):
                self.b("dir", n, dir=self.d)

    def test_existing_name(self):
        for kind in ("role", "dir"):
            with self.assertRaises(ValueError) as c:
                self.b(kind, "taken", role="builder", dir=self.d)
            self.assertIn("занято", str(c.exception))

    def test_missing_dir(self):
        for d in ["", "/nonexistent-dir-for-test", os.path.join(self.d, "nope"), "relative/dir", "bad\0dir"]:
            with self.assertRaises(ValueError, msg=d):
                self.b("dir", "scratch", dir=d)

    def test_dir_is_a_file(self):
        p = os.path.join(self.d, "f")
        open(p, "w").close()
        with self.assertRaises(ValueError):
            self.b("dir", "scratch", dir=p)

    def test_dir_metacharacters_stay_one_argv_item(self):
        odd = os.path.join(self.d, "a b;$(id)")
        os.mkdir(odd)
        argv = self.b("dir", "scratch", dir=odd)
        self.assertEqual(argv[argv.index("--cwd") + 1], odd)       # no shell: the whole path is one item
        self.assertEqual(len(argv), 9)

    def test_role_must_be_listed(self):
        for r in ["", "nope", "../x", "builder;ls", "taken"]:
            with self.assertRaises(ValueError, msg=r):
                self.b("role", "fresh", role=r)

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            self.b("shell", "fresh", dir=self.d)

    def test_provider_unknown(self):
        with self.assertRaises(ValueError):
            self.b("dir", "scratch", dir=self.d, provider="evil")

    def test_a_known_provider_rides_as_a_flag_of_tab_open(self):
        self.assertEqual(self.b("dir", "scratch", dir=self.d, provider="go"),
                         [A, "tab", "open", "scratch", "--session", "agents", "--cwd", os.path.normpath(self.d), "--new", "--provider", "go"])
        self.assertEqual(self.b("role", "builder-2", role="builder", provider="go")[-2:], ["--provider", "go"])
        self.assertNotIn("--provider", self.b("role", "builder-3", role="builder"))

    def test_model_rides_as_a_claude_arg_for_role_and_dir(self):
        M = "Qwen3/Flash-32B:@+[1m]"
        self.assertEqual(self.b("role", "builder-2", role="builder", model=M),
                         [A, "tab", "open", "builder", "--session", "agents", "--name", "builder-2", "--new", "--", "--model", M])
        self.assertEqual(self.b("dir", "scratch", dir=self.d, model=M),
                         [A, "tab", "open", "scratch", "--session", "agents", "--cwd", os.path.normpath(self.d), "--new", "--", "--model", M])
        self.assertEqual(self.b("dir", "scratch", dir=self.d, provider="go", model=M)[-5:],
                         ["--provider", "go", "--", "--model", M])

    def test_bad_model_is_refused(self):
        for bad in ("m x", "-x", "a;b", "m\n", "m" * 102):
            with self.assertRaises(ValueError, msg=bad):
                self.b("dir", "scratch", dir=self.d, model=bad)

    def test_run_new_dry_shows_the_model(self):
        r = actions.run_new("dir", "scratch", dir=self.d, dry=True, taken=TAKEN, roles=ROLES, model="m-x")
        self.assertIn("-- --model m-x", r["cmd"])
        self.assertIn("-- --model m-x", r["out"])

    def test_run_dry_shows_the_command_and_does_not_run(self):
        calls = []
        old = actions._run
        actions._run = lambda argv, t: calls.append(argv) or (0, "")
        try:
            r = actions.run_new("dir", "scratch", dir=self.d, dry=True, taken=TAKEN, roles=ROLES)
        finally:
            actions._run = old
        self.assertEqual(calls, [])
        self.assertEqual(r["cmd"], "aia tab open scratch --session agents --cwd %s --new" % self.d)
        self.assertIn("возможен вопрос о доверии папке", r["out"])

    def test_failure_text_names_the_trust_question_and_logs_rc_as_is(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        old = actions._run
        actions._run = lambda argv, t: (1, "no live session after 40 s")
        try:
            r = actions.run_new("dir", "scratch", dir=self.d, dry=False, taken=TAKEN, db=db, roles=ROLES)
        finally:
            actions._run = old
        self.assertEqual(r["rc"], 1)
        self.assertIn("проверьте вкладку: возможен вопрос о доверии папке", r["out"])
        self.assertEqual(registry.recent(db, 1)[0]["rc"], 1)

    def test_timeout_is_journaled_and_raised(self):
        import subprocess
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        def boom(argv, t):
            raise subprocess.TimeoutExpired(argv, t)
        old = actions._run
        actions._run = boom
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                actions.run_new("dir", "scratch", dir=self.d, dry=False, taken=TAKEN, db=db, roles=ROLES)
        finally:
            actions._run = old
        j = registry.recent(db, 1)[0]
        self.assertEqual((j["kind"], j["name"], j["rc"]), ("new", "scratch", 124))

    def test_run_confirm_runs_and_writes_the_journal(self):
        db = sqlite3.connect(":memory:", check_same_thread=False)
        registry.init(db, tempfile.mkdtemp())
        calls = []
        old = actions._run
        actions._run = lambda argv, t: calls.append(argv) or (0, "ok")
        try:
            r = actions.run_new("dir", "scratch", dir=self.d, dry=False, taken=TAKEN, db=db, roles=ROLES)
        finally:
            actions._run = old
        self.assertEqual(calls, [[A, "tab", "open", "scratch", "--session", "agents", "--cwd", self.d, "--new"]])
        self.assertEqual(r["rc"], 0)
        j = registry.recent(db, 1)[0]
        self.assertEqual((j["kind"], j["name"], j["rc"]), ("new", "scratch", 0))
        self.assertNotIn(self.d, j["detail"])


if __name__ == "__main__":
    unittest.main()
