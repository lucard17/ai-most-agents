"""`aia agent show|ls|check` and `aia.agent` — the read-only view of an agent and its optional manifest (docs/agent.md)."""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import agent, cli_agent, config, recipe

SECRET = "sk-" + "abcdefghijklmnopqrstuv0123456789"


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_agent.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.home_dir = os.path.join(self.tmp, "home")
        os.makedirs(self.home_dir)
        os.environ["HOME"] = self.home_dir  # Isolated.tearDown puts the whole environment back
        self.dir1 = os.path.join(self.tmp, "agents1")
        self.dir2 = os.path.join(self.tmp, "agents2")
        self.roles = os.path.join(self.tmp, "roles")
        os.makedirs(self.roles)
        self.config({"agent": {"dirs": [self.dir1, self.dir2]}, "tab": {"agent_dirs": [self.roles]}}, user=True)

    def cfg(self):
        return config.load(self.project)

    def manifest(self, name, data, d=None):
        p = os.path.join(d or self.dir1, name, "agent.json")
        self.write(p, json.dumps(data))
        return p

    def role(self, name, text="---\ndescription: does things\nmodel: sonnet\n---\nrole\n"):
        p = os.path.join(self.roles, name + ".md")
        self.write(p, text)
        return p


class Manifest(Base):
    def test_no_manifest_is_a_valid_agent_with_defaults(self):
        self.role("alpha")
        v = agent.view(self.cfg(), "alpha")
        self.assertTrue(v["known"])
        self.assertFalse(v["manifest"]["present"])
        self.assertEqual(v["desired"]["place"], {"value": "local", "source": "default"})
        self.assertEqual(v["desired"]["state"], {"value": None, "source": "default"})
        self.assertEqual(v["problems"], [])
        self.assertEqual(v["role"]["description"], "does things")
        self.assertEqual(v["role"]["model"], "sonnet")

    def test_manifest_overrides_place_state_and_sleep(self):
        self.role("alpha")
        self.manifest("alpha", {"version": 1, "place": "vm-1", "state": "asleep", "sleep": True})
        v = agent.view(self.cfg(), "alpha")
        self.assertEqual(v["desired"]["place"], {"value": "vm-1", "source": "manifest"})
        self.assertEqual(v["desired"]["state"], {"value": "asleep", "source": "manifest"})
        self.assertEqual(v["desired"]["sleep"], {"value": True, "source": "manifest"})

    def test_unknown_key_is_a_warning_and_check_stays_clean(self):
        self.manifest("alpha", {"version": 1, "colour": "red"})
        _m, problems = agent.load_manifest(self.cfg(), "alpha")
        self.assertEqual(problems, ["warning: unknown manifest key 'colour'"])
        rc, out, _ = cli("check", "alpha")
        self.assertEqual(rc, 0)
        self.assertIn("warning", out)

    def test_a_secret_looking_value_fails_check_without_printing_it(self):
        self.manifest("alpha", {"version": 1, "model": SECRET, "secrets": ["API_KEY_NAME"]})
        rc, out, err = cli("check", "alpha")
        self.assertEqual(rc, 1)
        self.assertIn("looks like a secret", out)
        self.assertIn("'model'", out)
        self.assertNotIn(SECRET, out + err)
        self.assertNotIn("abcdefghij", out + err)

    def test_secret_names_are_fine(self):
        self.manifest("alpha", {"version": 1, "secrets": ["DEEPSEEK_API_KEY", "VAULT_ROLE"]})
        self.assertEqual(cli("check", "alpha")[0], 0)

    def test_bad_version_and_state_are_errors(self):
        self.manifest("alpha", {"version": 2, "state": "dreaming"})
        rc, out, _ = cli("check", "alpha")
        self.assertEqual(rc, 1)
        self.assertIn("version", out)
        self.assertIn("state", out)

    def test_unreadable_manifest_is_an_error_not_a_crash(self):
        self.write(os.path.join(self.dir1, "alpha", "agent.json"), "{nope")
        rc, out, _ = cli("check", "alpha")
        self.assertEqual(rc, 1)
        self.assertIn("not readable", out)

    def test_harness_args_must_be_a_list_of_strings_and_unknown_keys_warn(self):
        self.manifest("alpha", {"version": 1, "harnesses": {"claude": {"args": ["--dangerously-skip-permissions"]}}})
        _m, problems = agent.load_manifest(self.cfg(), "alpha")
        self.assertEqual(problems, [])
        self.manifest("alpha", {"version": 1, "harnesses": {"claude": {"args": "--x", "env": {}}}})
        _m, problems = agent.load_manifest(self.cfg(), "alpha")
        self.assertTrue(any(p.startswith("error: ") and "harnesses.claude.args" in p for p in problems), problems)
        self.assertTrue(any(p.startswith("warning: ") and "harnesses.claude.env" in p for p in problems), problems)

    def test_check_without_manifest_is_clean(self):
        self.role("alpha")
        rc, out, _ = cli("check", "alpha")
        self.assertEqual(rc, 0)
        self.assertIn("no manifest", out)

    def test_the_first_dir_wins(self):
        self.manifest("alpha", {"version": 1, "place": "from-first"}, self.dir1)
        self.manifest("alpha", {"version": 1, "place": "from-second"}, self.dir2)
        self.assertEqual(agent.manifest_path(self.cfg(), "alpha"), os.path.join(self.dir1, "alpha", "agent.json"))
        self.assertEqual(agent.view(self.cfg(), "alpha")["desired"]["place"]["value"], "from-first")
        self.config({"agent": {"dirs": [self.dir2, self.dir1]}}, user=True)
        self.assertEqual(agent.view(self.cfg(), "alpha")["desired"]["place"]["value"], "from-second")

    def test_default_dir_is_the_user_config_folder(self):
        self.assertEqual(config.DEFAULTS["agent"]["dirs"], ["~/.config/ai-most-agents/agents"])
        p = os.path.join(self.home_dir, ".config", "ai-most-agents", "agents", "zed", "agent.json")
        self.write(p, json.dumps({"version": 1}))
        self.config({"agent": {"dirs": ["~/.config/ai-most-agents/agents"]}}, user=True)
        self.assertEqual(agent.manifest_path(self.cfg(), "zed"), p)


class Role(Base):
    def test_role_mismatch_is_flagged_and_a_symlink_to_the_same_file_is_not(self):
        src = os.path.join(self.dir1, "alpha", "agent.md")
        self.write(src, "---\ndescription: d\n---\n")
        self.manifest("alpha", {"version": 1})
        os.symlink(src, os.path.join(self.roles, "alpha.md"))
        v = agent.view(self.cfg(), "alpha")
        self.assertFalse(v["role"]["mismatch"])
        self.assertEqual(v["role"]["realpath"], os.path.realpath(src))
        os.unlink(os.path.join(self.roles, "alpha.md"))
        self.role("alpha")
        v = agent.view(self.cfg(), "alpha")
        self.assertTrue(v["role"]["mismatch"])
        self.assertTrue(any("role mismatch" in p for p in v["problems"]))

    def test_manifest_role_that_is_missing_is_a_problem(self):
        self.manifest("alpha", {"version": 1, "role": "nope.md"})
        v = agent.view(self.cfg(), "alpha")
        self.assertTrue(any("missing" in p for p in v["problems"]))


class Listing(Base):
    def test_ls_is_the_union_of_roles_recipes_manifests_and_wake_lists(self):
        self.role("from-role")
        self.manifest("from-manifest", {"version": 1, "provider": "go"})
        recipe._write({"name": "from-recipe", "session_id": SID, "cwd": self.project, "agent": None,
                       "kind": "interactive", "args": [], "user_set": []})
        self.write(os.environ["AIA_MCODE_WAKE_LIST"], '[[entry]]\nname = "from-wake"\nadapter = "mcode"\n')
        rc, out, _ = cli("ls", "--json")
        self.assertEqual(rc, 0)
        rows = {r["name"]: r for r in json.loads(out)}
        self.assertEqual(set(rows), {"from-role", "from-manifest", "from-recipe", "from-wake"})
        self.assertEqual(rows["from-wake"]["harness"], "mcode")
        self.assertEqual(rows["from-manifest"]["manifest"], True)
        self.assertEqual(rows["from-manifest"]["provider"], "go")
        self.assertEqual(rows["from-role"]["role"], True)
        self.assertEqual(rows["from-recipe"]["role"], False)
        self.assertEqual(set(rows["from-role"]), {"name", "harness", "provider", "live", "manifest", "role", "desired"})
        rc, text, _ = cli("ls")
        self.assertIn("from-wake", text)

    def test_show_unknown_exits_2(self):
        rc, out, err = cli("show", "ghost")
        self.assertEqual(rc, 2)
        self.assertIn("no agent 'ghost'", err)

    def test_bad_usage_exits_2(self):
        self.assertEqual(cli()[0], 2)
        self.assertEqual(cli("show")[0], 2)
        self.assertEqual(cli("ls", "x")[0], 2)


class Show(Base):
    def test_json_shape_is_stable(self):
        self.role("alpha")
        rc, out, _ = cli("show", "alpha", "--json")
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual(set(d), {"name", "known", "folder", "manifest", "role", "harness", "recipe", "live", "live_status",
                                  "launch", "session", "agent_layer", "home", "memory", "plugins", "desired", "fallback", "reconcile", "report", "problems"})
        self.assertEqual(set(d["launch"]), {"provider", "model", "window"})
        self.assertEqual(set(d["home"]), {"path", "context"})
        self.assertEqual(set(d["memory"]), {"path", "exists", "files"})
        self.assertEqual(set(d["plugins"]), {"dir", "enabled", "manifest", "effective"})
        self.assertIsNone(d["recipe"])
        self.assertIsNone(d["session"])

    def test_readable_block_has_the_sections(self):
        self.role("alpha")
        rc, out, _ = cli("show", "alpha")
        self.assertEqual(rc, 0)
        for s in ("manifest", "role", "harness", "recipe", "launch", "session settings", "home", "memory", "plugins",
                  "desired state", "problems"):
            self.assertIn("  " + s, out)

    def test_session_rows_home_and_memory_come_from_the_world(self):
        self.role("alpha")
        self.config({"providers": {"claude": "claude", "go": self.launcher("claude-go")}}, user=True)
        recipe._write({"name": "alpha", "session_id": SID, "cwd": self.project, "agent": "alpha", "kind": "interactive",
                       "args": [], "user_set": [], "launcher": self.launcher("claude-go")})
        home = os.path.join(self.tmp, "wh")
        self.write(os.path.join(home, "context.md"), "x")
        self.write(os.path.join(self.tmp, "state", "unused"), "")
        from aia import home as home_mod
        home_mod.set_home(self.cfg(), SID, home)
        mem = os.path.join(self.home_dir, ".claude", "agent-memory", "alpha")
        self.write(os.path.join(mem, "a.md"), "1")
        self.write(os.path.join(mem, "sub", "b.md"), "2")
        d = agent.view(self.cfg(), "alpha")
        self.assertEqual(d["recipe"]["session_id"], SID)
        self.assertEqual(d["session"]["provider"]["value"], "go")
        self.assertIn(d["session"]["provider"]["source"], ("recipe",))
        self.assertEqual(d["home"], {"path": home, "context": True})
        self.assertEqual(d["memory"], {"path": mem, "exists": True, "files": 2})

    def test_plugins_are_read_from_the_providers_claude_dir(self):
        self.role("alpha")
        self.config({"providers": {"claude": "claude", "go": "claude-go"}}, user=True)
        pdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "go", "claude")
        self.write(os.path.join(pdir, "settings.json"),
                   json.dumps({"enabledPlugins": {"b@m": False, "a@m": True}, "env": {"TOKEN": SECRET}}))
        self.manifest("alpha", {"version": 1, "provider": "go", "plugins": {"a@m": True}})
        d = agent.view(self.cfg(), "alpha")
        self.assertEqual(d["plugins"]["dir"], pdir)
        self.assertEqual(d["plugins"]["enabled"], {"a@m": True, "b@m": False})
        self.assertEqual(d["plugins"]["manifest"], {"a@m": True})
        rc, out, _ = cli("show", "alpha", "--json")
        self.assertNotIn(SECRET, out)

    def test_plugins_unknown_without_a_settings_file(self):
        self.role("alpha")
        d = agent.view(self.cfg(), "alpha")
        self.assertIsNone(d["plugins"]["enabled"])

    def test_the_manifest_session_dict_is_shown_and_is_the_effective_default(self):
        self.role("alpha")
        self.manifest("alpha", {"version": 1, "session": {"window": 123456}})
        recipe._write({"name": "alpha", "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
                       "args": [], "user_set": []})
        d = agent.view(self.cfg(), "alpha")
        self.assertEqual(d["agent_layer"], {"window": 123456})
        self.assertEqual((d["session"]["window"]["value"], d["session"]["window"]["source"]), (123456, "agent"))


if __name__ == "__main__":
    unittest.main()


class Snapshot(unittest.TestCase):
    def test_the_live_sessions_are_read_once_inside_a_snapshot(self):
        from aia import claude
        from unittest import mock
        calls = []

        def fake_run(args, **kw):
            calls.append(args)
            return mock.Mock(stdout="[]")
        with mock.patch.object(claude, "run", fake_run), mock.patch.object(claude, "config_dirs", lambda: ["/nonexistent-dir"]):
            with claude.snapshot():
                claude.agents(); claude.by_name("x"); claude.live()
            self.assertEqual(len(calls), 1)
            claude.agents()
            self.assertEqual(len(calls), 2)  # outside the block every call reads again
