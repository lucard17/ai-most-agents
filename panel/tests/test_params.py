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
        r = params.env_view({"AIA_LAUNCHER": SECRET, "ANTHROPIC_MODEL": "x" * 200})
        self.assertEqual(r["AIA_LAUNCHER"], "скрыто")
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


# one name per deny rule: dropping any single rule from params must fail one of these
DENY_TABLE = ["MP_APIKEY", "MP_PASSWD", "MP_PGPASS", "MP_PRIVATE_X", "MP_CREDS", "MP_SECRETS", "MP_OAUTHX", "MP_TOKEN", "MP_AUTH", "MP_COOKIE",
              "MP_PW", "MP_JWT", "MP_DSN", "MP_WEBHOOK", "MP_HEADERS", "MP_BEARER", "MP_GITLAB_TOKEN", "DEEPSEEK_KEY_1", "mp_token", "MP_DATABASE_PASSWORD"]


class Deny(unittest.TestCase):
    def test_each_rule_has_a_name(self):
        for n in DENY_TABLE:
            self.assertTrue(params._denied(n), n)

    def test_allowed_names_not_denied(self):
        for n in sorted(params.ENV_ALLOW) + ["ANTHROPIC_DEFAULT_SONNET_MODEL"]:
            self.assertFalse(params._denied(n), n)

    def test_hidden_in_view_with_secret_values(self):
        env = {n: SECRET for n in DENY_TABLE}
        env.update(MP_DATABASE_URL="postgres://u:" + SECRET + "@db.example.com/x", ANTHROPIC_BEDROCK_BASE_URL="https://u:" + SECRET + "@h.example.com/p",
                   ANTHROPIC_CUSTOM_HEADERS="x-api-key: " + SECRET, MP_UNKNOWN="visible?", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        r = params.env_view(env)
        self.assertEqual(r, {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"})
        self.assertNotIn(SECRET, dump(r))

    def test_allowlist_only(self):
        self.assertEqual(params.env_view({"MP_UNKNOWN": "1", "AIA_WHATEVER": "2", "CLAUDE_FOO": "3"}), {})
        r = params.env_view({"ANTHROPIC_DEFAULT_OPUS_MODEL": "m", "MP_DIR": "/d", "DEEPSEEK_MODEL": "x", "CLAUDE_CODE_SUBAGENT_MODEL": "y"})
        self.assertEqual(len(r), 4)

    def test_url_value_reduced_to_host_for_any_variable(self):
        r = params.env_view({"ANTHROPIC_MODEL": "https://u:pw@models.example.com:9/p?q=" + SECRET, "MP_DIR": "file:///home/x"})
        self.assertEqual(r["ANTHROPIC_MODEL"], "models.example.com")
        self.assertNotIn(SECRET, dump(r))


class ArgvSecrets(unittest.TestCase):
    def test_denied_flag_value_hidden(self):
        for argv in (["claude", "--api-key", SECRET], ["claude", "--token=" + SECRET], ["claude", "--auth-header", "Bearer abcdefghijkl"], ["claude", "--password", "hunter2"]):
            a = params.parse_argv(argv)
            self.assertNotIn(SECRET, dump(a))
            self.assertNotIn("hunter2", dump(a))
            self.assertNotIn("abcdefghijkl", dump(a))
            self.assertEqual(len(a["other"]), 1)
            self.assertIn("скрыто", a["other"][0])

    def test_prompts_show_only_length(self):
        a = params.parse_argv(["claude", "-p", "tell me the secret hunter2", "--append-system-prompt", "abc", "--system-prompt=zzzz", "fix the bug now"])
        s = dump(a)
        for w in ("hunter2", "abc", "zzzz", "fix the bug"):
            self.assertNotIn(w, s)
        self.assertEqual(a["other"], ["-p <26 знаков>", "--append-system-prompt <3 знаков>", "--system-prompt=<4 знаков>", "<15 знаков>"])

    def test_variadic_does_not_swallow_positional(self):
        a = params.parse_argv(["claude", "--add-dir", "/a", "do the thing"])
        self.assertEqual(a["add_dir"], ["/a"])
        self.assertEqual(a["other"], ["<12 знаков>"])
        a = params.parse_argv(["claude", "--mcp-config", "/m/x.json", "fix it please"])
        self.assertEqual(a["mcp_config"], ["x.json"])
        self.assertEqual(a["other"], ["<13 знаков>"])

    def test_url_in_argv_reduced(self):
        a = params.parse_argv(["claude", "--foo", "https://u:pw@h.example.com/x?t=" + SECRET])
        self.assertEqual(a["other"], ["--foo h.example.com"])

    def test_safe_command_word_by_word(self):
        c = params.safe_command("cd /w && claude --api-key " + SECRET + " -p 'hello hunter2' --token=abc --model sonnet")
        for w in (SECRET, "hunter2", "abc"):
            self.assertNotIn(w, c)
        self.assertIn("--model sonnet", c)
        self.assertIn("&&", c)
        self.assertIn("<13 знаков>", c)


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

    def test_launch_layers_and_warnings(self):
        """«Сборка запуска»: which layer set provider/model/window/thresholds; a window clamp is a visible warning."""
        layers = [{"key": "provider", "value": "claude-go", "layer": "provider"}, {"key": "model", "value": "m-flash", "layer": "provider"},
                  {"key": "window", "value": "1000000", "layer": "tiers"}, {"key": "thresholds", "value": "15 25 35", "layer": "tiers"},
                  {"key": "apiKeyHelper", "value": SECRET, "layer": "provider"}]
        p = self.live(extras={"layers": layers, "launch_warnings": ["window 2000000 requested, 1000000 applied: ceiling of m-flash"],
                              "launch_errors": ["claude-x: no provider profile"]})
        g = group(p, "Сборка запуска")
        self.assertEqual(g["Окно контекста"], "1000000 (tiers)")
        self.assertEqual(g["Пороги"], "15 25 35 (tiers)")
        self.assertEqual(g["Модель"], "m-flash (provider)")
        self.assertEqual(g["Провайдер"], "claude-go (provider)")
        self.assertIn("ceiling of m-flash", dump(g["Предупреждения"]))
        self.assertIn("no provider profile", dump(g["Ошибки"]))
        self.assertNotIn(SECRET, dump(p))            # only the known keys are shown, masked as everything else
        self.assertNotIn("apiKeyHelper", dump(g))

    def test_no_layers_no_group(self):
        self.assertNotIn("Сборка запуска", [g["title"] for g in self.live()["groups"]])


    def test_launch_layers_show_session_window_and_tiers(self):
        layers = [{"key": "window", "value": "800000", "layer": "session"},
                  {"key": "thresholds", "value": "10 20 30", "layer": "session"}]
        p = self.live(extras={"home": None, "tiers": "10 20 30", "ping": "remind (session), pct 60", "reminders": 0,
                              "layers": layers})
        g = group(p, "Сборка запуска")
        self.assertEqual(g["Окно контекста"], "800000 (session)")
        self.assertEqual(g["Пороги"], "10 20 30 (session)")
        prochee = group(p, "Прочее")
        self.assertEqual(prochee["Пороги контекста"], "10 20 30")
        self.assertEqual(prochee["Пинг"], "remind (session), pct 60")

    def isolated(self):
        import shutil, tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        keys = ("AIA_DATA_DIR", "AIA_STATE_DIR", "AIA_CONFIG_HOME", "CLAUDE_PROJECT_DIR", "AIA_CLAUDE", "AIA_PROC")
        old = {k: os.environ.get(k) for k in keys}
        def restore():
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.addCleanup(restore)
        for sub in ("data/recipes", "state", "config", "project/.claude/agents", "proc", "bin"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        os.environ.update({
            "AIA_DATA_DIR": os.path.join(d, "data"),
            "AIA_STATE_DIR": os.path.join(d, "state"),
            "AIA_CONFIG_HOME": os.path.join(d, "config"),
            "CLAUDE_PROJECT_DIR": os.path.join(d, "project"),
            "AIA_PROC": os.path.join(d, "proc"),
        })
        with open(os.path.join(d, "config", "config.json"), "w") as f:
            json.dump({"tab": {"agent_dirs": ["{project}/.claude/agents"]}}, f)
        return d

    def recipe(self, d, name, sid, agent=None, settings=None):
        rec = {"name": name, "session_id": sid, "cwd": d, "agent": agent, "kind": "interactive",
               "args": [], "user_set": []}
        if settings is not None:
            rec["settings"] = settings
        with open(os.path.join(d, "data", "recipes", name + ".json"), "w") as f:
            json.dump(rec, f)

    def agents(self, d, rows):
        path = os.path.join(d, "bin", "claude")
        with open(path, "w") as f:
            f.write("#!/usr/bin/env python3\nimport json\nprint(json.dumps(%r))\n" % rows)
        os.chmod(path, 0o755)
        os.environ["AIA_CLAUDE"] = path

    def role(self, d, name, mode):
        with open(os.path.join(d, "project", ".claude", "agents", name + ".md"), "w") as f:
            f.write("---\nname: %s\nidle-compact: %s\n---\nx\n" % (name, mode))

    def proc(self, d, pid, argv):
        pdir = os.path.join(d, "proc", str(pid))
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "cmdline"), "wb") as f:
            f.write(b"".join(a.encode() + b"\0" for a in argv))

    def test_extras_for_uses_recipe_settings(self):
        d = self.isolated()
        self.agents(d, [])
        self.recipe(d, "p1", "22222222-2222-3333-4444-555555555555", agent=None,
                    settings={"tiers": [10, 20, 30], "window": 800000, "ping": {"mode": "remind", "pct": 60}})
        ex = params.extras_for("p1", "22222222-2222-3333-4444-555555555555")
        self.assertEqual(ex["tiers"], "10 20 30")
        self.assertEqual(ex["ping"], "remind (session), pct 60")
        layers = {(l["key"], l["layer"]): l["value"] for l in ex["layers"]}
        self.assertEqual(layers[("window", "session")], "800000")
        self.assertEqual(layers[("thresholds", "session")], "10 20 30")

    def test_extras_for_ping_mode_of_a_custom_named_role(self):
        d = self.isolated()
        sid = "33333333-2222-3333-4444-555555555555"
        self.role(d, "builder", "off")
        self.proc(d, 321, ["claude", "--agent", "builder", "-n", "custom"])
        self.agents(d, [{"name": "custom", "sessionId": sid, "pid": 321, "kind": "interactive", "status": "idle"}])
        self.recipe(d, "custom", sid, agent="builder", settings={"ping": {"pct": 60}})
        ex = params.extras_for("custom", sid)
        self.assertEqual(ex["ping"], "off (role builder), pct 60")

    def test_extras_for_ping_mode_of_a_stopped_session_uses_the_recipe_agent(self):
        d = self.isolated()
        sid = "44444444-2222-3333-4444-555555555555"
        self.role(d, "builder", "off")
        self.agents(d, [])
        self.recipe(d, "stopped", sid, agent="builder", settings={"ping": {"pct": 60}})
        ex = params.extras_for("stopped", sid)
        self.assertEqual(ex["ping"], "off (role builder), pct 60")


if __name__ == "__main__":
    unittest.main()
