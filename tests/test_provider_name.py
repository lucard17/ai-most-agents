"""The provider by NAME (the config `providers` table is the one source of the program).

- a recipe stores its provider alias (`provider`) and its `launcher` is resolved from the config on every read: an
  alias re-pointed in the config moves the session, an alias gone from it refuses by name;
- a role file names no provider: its `launch:` line is flags only (`role_launch`); the program is the session's own
  config (its recipe) or `--provider` at the start, else plain claude — a `provider:` line or a leading program word of
  an older file is ignored;
- `aia provider disable <alias> --move-to <target>` moves every session of the alias, lists role files still naming it
  and removes the alias from the user config (with a backup).
"""
from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from helpers import SID, Isolated

from aia import config, launch_plan, provider_ops, providers, readiness, recipe


class Base(Isolated):
    def setUp(self):
        super().setUp()
        os.environ.pop("AIA_PROJECTS", None)
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin, exist_ok=True)
        for n in ("claude-pa", "claude-pb", "claude-pc", "claude-gone"):
            p = os.path.join(self.bin, n)
            with open(p, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(p, 0o755)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = self.bin + os.pathsep + old_path
        self.addCleanup(os.environ.__setitem__, "PATH", old_path)
        self.main = os.environ["AIA_MAIN_CLAUDE_DIR"]
        self.pa = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "pa", "claude")
        self.pb = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "pb", "claude")
        for d in (self.main, self.pa, self.pb):
            os.makedirs(d, exist_ok=True)
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = os.pathsep.join([self.main, self.pa, self.pb])
        with open(os.environ["AIA_MAIN_CLAUDE_JSON"], "w") as f:
            json.dump({"projects": {}}, f)
        self.cfg_data = {
            "providers": {"pa": "claude-pa", "pb": "claude-pb"},
            "pa": {"base_url": "https://pa.example/anthropic", "model": "m-a", "family": "fam-a", "window": 1000000},
            "pb": {"base_url": "https://pb.example/anthropic", "model": "m-b", "family": "fam-b", "window": 1000000},
        }
        self.write_config(self.cfg_data)

    def write_config(self, data):
        path = os.path.join(config.config_home(), "config.json")
        old = {}
        if os.path.exists(path):
            with open(path) as f:
                old = json.load(f)
        for k, v in data.items():
            if k in ("pa", "pb") and isinstance(old.get(k), dict):
                old[k].update(v)
            else:
                old[k] = v          # `providers` is replaced whole (a removed alias really goes)
        with open(path, "w") as f:
            json.dump(old, f)

    def cfg(self):
        return config.load()

    def recipe_file(self, name, sid=SID, **fields):
        data = {"name": name, "session_id": sid, "cwd": self.project, "kind": "interactive"}
        data.update(fields)
        self.write(os.path.join(os.environ["AIA_DATA_DIR"], "recipes", name + ".json"), json.dumps(data))

    def role_file(self, role, **fields):
        d = os.path.join(self.project, ".claude", "agents")
        os.makedirs(d, exist_ok=True)
        body = "---\nname: %s\n" % role + "".join("%s: %s\n" % (k.replace("_", "-"), v) for k, v in fields.items()) + "---\nx\n"
        with open(os.path.join(d, role + ".md"), "w") as f:
            f.write(body)
        return os.path.join(d, role + ".md")


class RecipeProvider(Base):
    def test_a_new_recipe_stores_the_provider_name_and_read_resolves_its_launcher(self):
        self.recipe_file("s1", launcher="claude-pa", user_set=["launcher"])
        rec = recipe.read("s1")
        self.assertEqual(rec["provider"], "pa")                       # derived from the old launcher
        recipe.set_field("s1", "args", "[]")                          # any rewrite saves the provider by name
        with open(recipe.path("s1")) as f:
            raw = json.load(f)
        self.assertEqual(raw["provider"], "pa")
        self.assertEqual(raw["launcher"], "claude-pa")

    def test_repointing_the_alias_in_the_config_moves_the_session(self):
        self.recipe_file("s1", provider="pa", launcher="claude-pa", user_set=["launcher"])
        self.cfg_data["providers"]["pa"] = "claude-pc"
        self.write_config(self.cfg_data)
        rec = recipe.read("s1")
        self.assertEqual(rec["launcher"], "claude-pc")                # the config is the source of the program
        self.assertEqual(launch_plan.return_program(self.cfg(), None, rec, "s1", env={}), "claude-pc")

    def test_a_provider_gone_from_the_config_is_refused_by_name(self):
        self.recipe_file("s1", provider="pa", launcher="claude-pa", user_set=["launcher"])
        self.cfg_data["providers"].pop("pa")
        self.write_config(self.cfg_data)
        cfg = self.cfg()
        rec = recipe.read("s1")
        self.assertEqual(rec["provider"], "pa")
        with self.assertRaises(launch_plan.Refused) as e:
            launch_plan.return_program(cfg, None, rec, "s1", env={})
        self.assertIn("provider pa", str(e.exception))
        self.assertIn("not in config providers", str(e.exception))
        self.assertIn("aia provider disable pa --move-to", str(e.exception))
        with self.assertRaises(launch_plan.Refused):
            launch_plan.declared_program(cfg, rec)
        probs = readiness.problems(cfg, "s1")
        self.assertEqual(len(probs), 1)
        self.assertIn("provider pa is not in config providers", probs[0])
        self.assertTrue(recipe.command(rec, cfg).startswith("# provider pa is not in config providers"))

    def test_moving_to_another_provider_records_its_name(self):
        self.recipe_file("s1", launcher="claude-pa", user_set=["launcher"])
        said = []
        rc = providers.apply(self.cfg(), "s1", "pb", False, said.append)
        self.assertEqual(rc, 0, said)
        rec = recipe.read("s1")
        self.assertEqual((rec["provider"], rec["launcher"]), ("pb", "claude-pb"))


class RoleLaunch(Base):
    """The role's own claude-harness flags come from the agent's config — the manifest `harnesses.claude.args`
    (`<agent.dirs>/<role>/agent.json`); a role file names no provider and carries no `--agent`/`-n` (the default line
    `tab.launch` supplies them). An older role file's `launch:` line is still read, normalised to the same extras."""

    def test_the_role_launch_line_is_flags_only(self):
        self.role_file("probe", launch="--agent {role} -n {name} --dangerously-skip-permissions")
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"), ["--dangerously-skip-permissions"])

    def test_a_leading_program_word_of_an_older_line_is_dropped(self):
        self.role_file("probe", launch="claude-pa --wait --agent {role} -n {name}")
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"), ["--wait"])

    def test_a_provider_line_of_an_older_file_gives_no_program(self):
        self.role_file("probe", provider="gone", launch="claude-x --wait --agent {role} -n {name}")
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"), ["--wait"])

    def test_no_launch_line_is_nothing(self):
        self.role_file("probe", provider="pa")
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"), [])

    def test_the_manifest_harness_args_are_the_roles_flags(self):
        self.role_file("probe")
        d = os.path.join(self.tmp, "agents", "probe")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "agent.json"), "w") as f:
            json.dump({"version": 1, "name": "probe", "harnesses": {"claude": {"args": ["--wait", "--dangerously-skip-permissions"]}}}, f)
        self.write_config({"agent": {"dirs": [os.path.join(self.tmp, "agents")]}})
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"),
                         ["--wait", "--dangerously-skip-permissions"])

    def test_the_manifest_harness_args_replace_an_old_launch_line(self):
        self.role_file("probe", launch="--agent {role} -n {name} --dangerously-skip-permissions")
        d = os.path.join(self.tmp, "agents", "probe")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "agent.json"), "w") as f:
            json.dump({"version": 1, "harnesses": {"claude": {"args": []}}}, f)
        self.write_config({"agent": {"dirs": [os.path.join(self.tmp, "agents")]}})
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"), [])

    def test_manifest_harness_args_keep_placeholders(self):
        self.role_file("probe")
        d = os.path.join(self.tmp, "agents", "probe")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "agent.json"), "w") as f:
            json.dump({"version": 1, "harnesses": {"claude": {"args": ["--tag", "{name}"]}}}, f)
        self.write_config({"agent": {"dirs": [os.path.join(self.tmp, "agents")]}})
        self.assertEqual(launch_plan.role_launch(self.cfg(), "probe", "p1"), ["--tag", "p1"])

    def test_the_recipe_command_takes_the_roles_flags_after_the_recipes_launcher(self):
        self.role_file("probe", launch="--agent {role} -n {name}")
        self.recipe_file("s1", agent="probe", launcher="claude-pa", user_set=["launcher"])
        cmd = recipe.command(recipe.read("s1"), self.cfg())
        self.assertTrue(cmd.startswith("cd %s && claude-pa --agent probe -n s1" % self.project), cmd)
        self.assertIn("--resume %s" % SID, cmd)


class Disable(Base):
    def setup_two(self):
        sid2 = "44444444-4444-4444-8444-444444444444"
        for name, sid in (("s1", SID), ("s2", sid2)):
            self.recipe_file(name, sid=sid, provider="pa", launcher="claude-pa", user_set=["launcher"])
            rel = os.path.join("-home-u-project", sid + ".jsonl")
            src = os.path.join(self.pa, "projects", rel)
            os.makedirs(os.path.dirname(src), exist_ok=True)
            with open(src, "w") as f:
                f.write('{"type":"user","message":{"content":"hi"}}\n')
        self.recipe_file("s3", provider="pb", launcher="claude-pb", user_set=["launcher"])
        self.role = self.role_file("probe", provider="pa", launch="claude-pa --agent {role} -n {name}")

    def test_disable_moves_sessions_lists_roles_and_drops_the_alias(self):
        self.setup_two()
        said = []
        rc = provider_ops.disable(["pa", "--move-to", "pb"], cfg=self.cfg(), say=said.append)
        self.assertEqual(rc, 1, said)                                 # a role file still names the alias
        text = "\n".join(said)
        self.assertIn("role file still names provider pa", text)
        self.assertIn(self.role, text)
        self.assertIn("providers.pa removed", text)
        for name, sid in (("s1", SID), ("s2", "44444444-4444-4444-8444-444444444444")):
            rec = recipe.read(name)
            self.assertEqual((rec["provider"], rec["launcher"]), ("pb", "claude-pb"))
            # the desired state is the recipe; the transcript follows at the session's next start
            self.assertTrue(os.path.isfile(os.path.join(self.pa, "projects", "-home-u-project", sid + ".jsonl")))
            self.assertFalse(os.path.exists(os.path.join(self.pb, "projects", "-home-u-project", sid + ".jsonl")))
        self.assertEqual(recipe.read("s3")["provider"], "pb")
        with open(os.path.join(config.config_home(), "config.json")) as f:
            raw = json.load(f)
        self.assertNotIn("pa", raw["providers"])
        self.assertIn("pb", raw["providers"])
        self.assertTrue(any(n.startswith("config.json.bak-") and n.endswith("-disable-pa")
                            for n in os.listdir(config.config_home())))
        self.assertFalse(any("not in config providers" in p for p in readiness.problems(self.cfg(), "s1")))

    def test_dry_changes_nothing(self):
        self.setup_two()
        said = []
        provider_ops.disable(["pa", "--move-to", "pb", "--dry"], cfg=self.cfg(), say=said.append)
        self.assertTrue(any("(dry) would remove providers.pa" in s for s in said), said)
        self.assertEqual(recipe.read("s1")["provider"], "pa")
        with open(os.path.join(config.config_home(), "config.json")) as f:
            self.assertIn("pa", json.load(f)["providers"])

    def test_a_live_session_is_left_on_the_old_provider(self):
        self.setup_two()
        said = []
        with mock.patch.object(provider_ops.claude, "live", return_value=[{"name": "s1", "status": "idle"}]):
            rc = provider_ops.disable(["pa", "--move-to", "pb", "--keep-config"], cfg=self.cfg(), say=said.append)
        self.assertEqual(rc, 1)
        self.assertIn("s1: live", "\n".join(said))
        self.assertEqual(recipe.read("s1")["provider"], "pa")
        self.assertEqual(recipe.read("s2")["provider"], "pb")
        with open(os.path.join(config.config_home(), "config.json")) as f:
            self.assertIn("pa", json.load(f)["providers"])             # --keep-config

    def test_unknown_provider_is_a_usage_error(self):
        self.assertEqual(provider_ops.disable(["zz", "--move-to", "pb"], cfg=self.cfg(), say=lambda s: None), 2)
        self.assertEqual(provider_ops.disable(["pa", "--move-to", "zz"], cfg=self.cfg(), say=lambda s: None), 2)
        self.assertEqual(provider_ops.disable(["pa"], cfg=self.cfg(), say=lambda s: None), 2)


if __name__ == "__main__":
    unittest.main()
