import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import params

SECRET = "sk-ant-SECRETSECRETSECRETSECRET1234567890"


def rows(p):
    """{label: value} over all groups of a params object."""
    return {r["label"]: r["value"] for g in p["groups"] for r in g["rows"]}


def group(p, title):
    return {r["label"]: r["value"] for g in p["groups"] if g["title"] == title for r in g["rows"]}


def dump(p):
    return json.dumps(p, ensure_ascii=False)


class Argv(unittest.TestCase):
    def test_bypass_and_basic(self):
        a = params.parse_argv(["/x/bin/claude", "--dangerously-skip-permissions", "-n", "ai-playbooks", "--resume", "eca5d068", "--model", "sonnet"])
        self.assertEqual(a["program"], "claude")
        self.assertEqual(a["permission_mode"], "bypass")
        self.assertEqual(a["name"], "ai-playbooks")
        self.assertEqual(a["resume"], "eca5d068")
        self.assertEqual(a["model"], "sonnet")

    def test_permission_mode_flag_and_default(self):
        self.assertEqual(params.parse_argv(["claude", "--permission-mode", "plan"])["permission_mode"], "plan")
        self.assertEqual(params.parse_argv(["claude", "--permission-mode=acceptEdits"])["permission_mode"], "acceptEdits")
        self.assertIsNone(params.parse_argv(["claude", "-n", "x"])["permission_mode"])

    def test_agent_equals_forms_and_effort(self):
        a = params.parse_argv(["claude", "--agent=deployer", "--effort", "high", "--name=n1", "-r", "sid"])
        self.assertEqual((a["agent"], a["effort"], a["name"], a["resume"]), ("deployer", "high", "n1", "sid"))

    def test_settings_inline_json_and_file(self):
        a = params.parse_argv(["claude", "--settings", '{"env":{"ANTHROPIC_AUTH_TOKEN":"%s"}}' % SECRET, "--settings", "/h/.claude/providers/go.json"])
        self.assertEqual(a["settings"], ["inline JSON", "go.json"])
        self.assertNotIn(SECRET, json.dumps(a))
        self.assertEqual(params.parse_argv(["claude", "--settings=/a/b/c.json"])["settings"], ["c.json"])

    def test_variadic_tools_dirs_mcp_plugin(self):
        a = params.parse_argv(["claude", "--allowedTools", "Bash", "Read", "--disallowed-tools", "Write", "--add-dir", "/a", "/b",
                               "--plugin-dir", "/p/one", "--mcp-config", "/m/x.json", "--mcp-config", '{"a":1}', "-n", "q"])
        self.assertEqual(a["allowed_tools"], ["Bash", "Read"])
        self.assertEqual(a["disallowed_tools"], ["Write"])
        self.assertEqual(a["add_dir"], ["/a", "/b"])
        self.assertEqual(a["plugin_dir"], ["/p/one"])
        self.assertEqual(a["mcp_config"], ["x.json", "inline JSON"])
        self.assertEqual(a["name"], "q")

    def test_other_flags_raw_truncated_and_masked(self):
        a = params.parse_argv(["claude", "--verbose", "--append-system-prompt", "x" * 300, "--foo", SECRET, "--bg"])
        other = a["other"]
        self.assertIn("--verbose", other)
        self.assertIn("--bg", other)
        self.assertTrue(all(len(o) <= 100 for o in other), other)
        self.assertNotIn(SECRET, dump(a))

    def test_trunc(self):
        self.assertEqual(len(params.clean("a" * 200)), 80)
        self.assertTrue(params.clean("a" * 200).endswith("…"))
        self.assertEqual(params.clean('{"k": 1}'), "inline JSON")
        self.assertEqual(params.clean(SECRET), "скрыто")
        self.assertEqual(params.clean("ok"), "ok")

    def test_empty(self):
        a = params.parse_argv([])
        self.assertIsNone(a["program"])
        self.assertEqual(a["other"], [])


class Env(unittest.TestCase):
    def test_allowlist_drops_everything_else(self):
        e = {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1000000", "AIA_CONTEXT_TIERS": "60 75 80", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "80",
             "AIA_LAUNCHER": "claude-go", "ANTHROPIC_MODEL": "m1", "HOME": "/home/x", "PATH": "/bin", "SSH_AUTH_SOCK": "/s",
             "GITHUB_TOKEN": "t", "RANDOM": "1"}
        r = params.env_view(e)
        self.assertEqual(r["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertEqual(r["AIA_CONTEXT_TIERS"], "60 75 80")
        self.assertEqual(r["AIA_LAUNCHER"], "claude-go")
        for k in ("HOME", "PATH", "SSH_AUTH_SOCK", "GITHUB_TOKEN", "RANDOM"):
            self.assertNotIn(k, r)

    def test_deny_beats_allow(self):
        e = {"ANTHROPIC_AUTH_TOKEN": SECRET, "ANTHROPIC_API_KEY": SECRET, "CLAUDE_CODE_OAUTH_TOKEN": SECRET, "AIA_SECRET": "s",
             "DEEPSEEK_API_KEY": SECRET, "AIA_PASSWORD": "p", "MP_COOKIE": "c", "AIA_X_AUTH": "a", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "5"}
        r = params.env_view(e)
        self.assertEqual(list(r), ["CLAUDE_CODE_MAX_CONTEXT_TOKENS"])
        self.assertNotIn(SECRET, dump(r))

    def test_base_url_host_only(self):
        r = params.env_view({"ANTHROPIC_BASE_URL": "https://user:pw@api.example.com:8443/v1/path?token=%s#f" % SECRET})
        self.assertEqual(r["ANTHROPIC_BASE_URL"], "api.example.com")
        self.assertNotIn(SECRET, dump(r))
        self.assertEqual(params.env_view({"ANTHROPIC_BASE_URL": "garbage"}).get("ANTHROPIC_BASE_URL"), "скрыто")

    def test_value_secret_masked_even_if_name_ok(self):
        r = params.env_view({"AIA_NOTE": SECRET, "ANTHROPIC_MODEL": "x" * 200})
        self.assertEqual(r["AIA_NOTE"], "скрыто")
        self.assertEqual(len(r["ANTHROPIC_MODEL"]), 80)

    def test_settings_env_merged_under_environ(self):
        argv = ["claude", "--settings", json.dumps({"env": {"AIA_CONTEXT_TIERS": "1 2 3", "ANTHROPIC_AUTH_TOKEN": SECRET, "HOME": "/h"}})]
        se = params.settings_env(argv)
        r = params.env_view(dict(se, AIA_CONTEXT_TIERS="9 9 9"))
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", r)
        self.assertEqual(r["AIA_CONTEXT_TIERS"], "9 9 9")
        self.assertEqual(params.env_view(se)["AIA_CONTEXT_TIERS"], "1 2 3")

    def test_provider(self):
        self.assertEqual(params.provider({"AIA_LAUNCHER": "claude-go"}, "claude", {}), "claude-go")
        self.assertIn("api.deepseek.com", params.provider({"ANTHROPIC_BASE_URL": "api.deepseek.com"}, "claude", {}))
        self.assertEqual(params.provider({}, "claude", {}), "Anthropic")


class Settings(unittest.TestCase):
    def test_effective(self):
        user = {"permissions": {"defaultMode": "default"}, "statusLine": {"type": "command", "command": "bash ~/.claude/statusline-command.sh --token abc"},
                "hooks": {"Stop": [{}, {}], "PreToolUse": [{}]}, "enabledPlugins": {"a@m": True, "b@m": False}, "env": {"ANTHROPIC_AUTH_TOKEN": SECRET}}
        proj = {"permissions": {"defaultMode": "acceptEdits"}, "hooks": {"Stop": [{}]}, "enabledPlugins": {"c@m": True}}
        r = params.settings_view([user, proj])
        self.assertEqual(r["default_mode"], "acceptEdits")
        self.assertEqual(r["status_line"], "statusline-command.sh")
        self.assertEqual(r["hooks"], 4)
        self.assertEqual(r["plugins"], ["a@m", "c@m"])
        self.assertNotIn(SECRET, dump(r))
        self.assertNotIn("abc", dump(r))

    def test_empty_and_garbage(self):
        r = params.settings_view([{}, None, "x", {"hooks": 3, "enabledPlugins": []}])
        self.assertIsNone(r["default_mode"])
        self.assertEqual(r["hooks"], 0)
        self.assertEqual(r["plugins"], [])

    def test_files_read_and_cached(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "s.json")
        json.dump({"permissions": {"defaultMode": "plan"}}, open(p, "w"))
        self.assertEqual(params.read_settings_files([p, os.path.join(d, "none.json")]), [{"permissions": {"defaultMode": "plan"}}])
        json.dump({"permissions": {"defaultMode": "x"}}, open(p, "w"))
        self.assertEqual(params.read_settings_files([p])[0]["permissions"]["defaultMode"], "plan")   # within the TTL
        params._file_cache.clear()
        self.assertEqual(params.read_settings_files([p])[0]["permissions"]["defaultMode"], "x")


REC = {"name": "ai-playbooks", "session_id": "eca5d068-cd21-4455-abef-31379d10acaf", "cwd": "/w/ai-playbooks", "agent": None,
       "kind": "interactive", "args": ["--model", "sonnet"], "user_set": ["launcher"], "env_read": True, "launcher": "claude-go",
       "command": "cd /w/ai-playbooks && claude-go --model sonnet -n ai-playbooks --resume eca5d068"}
ARGV = ["/x/bin/claude", "--dangerously-skip-permissions", "-n", "ai-playbooks", "--resume", "eca5d068-cd21-4455-abef-31379d10acaf", "--model", "sonnet",
        "--settings", "/h/p/go.json", "--agent", "builder"]
ENV = {"AIA_CONTEXT_TIERS": "60 75 80", "ANTHROPIC_BASE_URL": "https://api.example.com/v1", "ANTHROPIC_AUTH_TOKEN": SECRET, "HOME": "/home/me"}
ITEM = {"name": "ai-playbooks", "model": "sonnet", "launcher": "", "tsession": "agents", "status": "работает", "idle": 12}
SESS = {"pid": 89212, "sid": "eca5d068-cd21-4455-abef-31379d10acaf", "cwd": "/w/ai-playbooks", "version": "2.1.0", "started_ago": 3600, "status_ago": 12}


class Build(unittest.TestCase):
    def live(self, **kw):
        a = dict(name="ai-playbooks", item=ITEM, sess=SESS, argv=ARGV, env=ENV, recipe=REC, settings=[{"permissions": {"defaultMode": "default"}}],
                 extras={"home": "/h/home1", "tiers": "60 75 80", "reminders": 2})
        a.update(kw)
        return params.build(**a)

    def test_live_groups(self):
        p = self.live()
        self.assertEqual(p["source"], "live")
        self.assertFalse(p["by_recipe"])
        launch = group(p, "Запуск")
        self.assertEqual(launch["Программа"], "claude")
        self.assertEqual(launch["Роль (--agent)"], "builder")
        self.assertEqual(launch["Имя (-n)"], "ai-playbooks")
        self.assertEqual(launch["pid"], "89212")
        self.assertEqual(launch["Тип"], "interactive")
        self.assertEqual(launch["tmux"], "agents:ai-playbooks")
        self.assertEqual(group(p, "Модель")["Модель"], "sonnet")
        self.assertEqual(group(p, "Права")["Режим"], "bypass")
        self.assertEqual(group(p, "Настройки и плагины")["--settings"], ["go.json"])
        self.assertEqual(group(p, "Окружение")["AIA_CONTEXT_TIERS"], "60 75 80")
        self.assertEqual(group(p, "Окружение")["ANTHROPIC_BASE_URL"], "api.example.com")
        self.assertEqual(group(p, "Рецепт")["Команда"], REC["command"])
        self.assertEqual(group(p, "Рецепт")["Заданы вручную"], ["launcher"])
        self.assertEqual(group(p, "Прочее")["Дом (pin)"], "/h/home1")

    def test_permission_default_says_by_settings(self):
        p = self.live(argv=["claude", "-n", "x"])
        self.assertEqual(group(p, "Права")["Режим"], "по настройкам: default")
        p = self.live(argv=["claude", "-n", "x"], settings=[])
        self.assertEqual(group(p, "Права")["Режим"], "по настройкам")

    def test_no_secrets_anywhere(self):
        p = self.live(argv=ARGV + ["--settings", json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": SECRET}}), "--x", SECRET])
        s = dump(p)
        self.assertNotIn(SECRET, s)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", s)
        self.assertNotIn("/home/me", s)

    def test_unset_is_none(self):
        p = self.live(env={}, recipe=None, extras={})
        self.assertIsNone(group(p, "Окружение").get("CLAUDE_CODE_MAX_CONTEXT_TOKENS", None))
        self.assertIsNone(group(p, "Рецепт")["Команда"])

    def test_stopped_from_recipe_only(self):
        p = params.build(name="ai-playbooks", item={"name": "ai-playbooks", "status": "не запущен"}, sess=None, argv=None, env=None, recipe=REC,
                         settings=[], extras={"home": None})
        self.assertEqual(p["source"], "recipe")
        self.assertTrue(p["by_recipe"])
        self.assertEqual(group(p, "Запуск")["Программа"], "claude-go")
        self.assertEqual(group(p, "Запуск")["Каталог"], "/w/ai-playbooks")
        self.assertEqual(group(p, "Модель")["Модель"], "sonnet")
        self.assertNotIn("Окружение", [g["title"] for g in p["groups"]])
        self.assertNotIn("pid", group(p, "Запуск"))

    def test_stopped_no_recipe(self):
        p = params.build(name="zz", item={"name": "zz"}, sess=None, argv=None, env=None, recipe=None, settings=[], extras={})
        self.assertEqual(p["source"], "none")
        self.assertEqual(p["groups"], [])

    def test_mcode(self):
        it = {"name": "mcode-demo", "launcher": "mcode", "model": "M3.1-Flash", "ctx": 7, "status": "простой", "idle": 292, "tsession": "agents"}
        p = params.build(name="mcode-demo", item=it, sess=None, argv=None, env=None, recipe=None, settings=[], extras={},
                         mcode={"sid": "session-abc", "journal": "/r/2026/12/16/10-session_YWJj/messages.jsonl"})
        self.assertEqual(p["source"], "mcode")
        r = rows(p)
        self.assertEqual(r["Модель"], "M3.1-Flash")
        self.assertEqual(r["Контекст занят, %"], "7")
        self.assertEqual(r["Статус"], "простой")
        self.assertEqual(r["Сессия журнала"], "session-abc")
        self.assertEqual(r["Каталог журнала"], "10-session_YWJj")
        self.assertNotIn("/r/2026", dump(p))

    def test_extras_reminders_and_flags(self):
        p = self.live(recipe=dict(REC, launcher_unknown=True, provider_vars=["FOO"]))
        r = group(p, "Прочее")
        self.assertEqual(r["Напоминаний"], "2")
        self.assertEqual(r["Пороги контекста"], "60 75 80")
        self.assertIn("launcher_unknown", r["Флаги рецепта"])


if __name__ == "__main__":
    unittest.main()
