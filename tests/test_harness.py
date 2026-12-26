"""harness — the adapter table: registry, capabilities, the one precedence rule and the unsupported result."""

from __future__ import annotations

import os
from unittest import mock

from helpers import Isolated

from aia import claude, config, harness, recipe, session

WAKE = """\
[[entry]]
name = "mc-role"
adapter = "mcode"
args = ["--cwd", "{cwd}"]

[[entry]]
name = "cx-role"
adapter = "codex"
args = ["-C", "{cwd}"]

[[entry]]
name = "oc-role"
adapter = "opencode"
args = ["--cwd", "{cwd}"]
"""


class T(Isolated):
    def setUp(self):
        super().setUp()
        for k in ("MCODE", "CODEX", "OPENCODE"):
            self.write(os.environ["AIA_%s_WAKE_LIST" % k], WAKE.format(cwd=self.project))
        self.cfg = config.load()

    def test_registry_has_the_five_harnesses(self):
        self.assertEqual(sorted(harness.REGISTRY), ["claude", "codex", "mcode", "opencode", "pi"])
        for n, h in harness.REGISTRY.items():
            self.assertEqual(h.name, n)
            self.assertIsInstance(h.caps, frozenset)

    def test_caps_follow_the_matrix(self):
        r = harness.REGISTRY
        self.assertTrue(r["claude"].supports("archive") and r["claude"].supports("hooks"))
        self.assertFalse(r["codex"].supports("archive"))          # recognised, never trimmed
        self.assertTrue(r["codex"].supports("then"))
        self.assertFalse(r["opencode"].supports("then") or r["mcode"].supports("then"))
        self.assertTrue(r["opencode"].supports("api-sleep"))
        self.assertFalse(r["codex"].supports("api-sleep"))
        for cap in ("settings", "idle", "stats", "hooks"):
            self.assertFalse(r["mcode"].supports(cap), cap)        # mcode has none of them

    def test_unsupported_is_a_result_never_an_attribute_error(self):
        base = harness.Harness()
        res = base.compact(self.cfg, "x", "focus")
        self.assertFalse(res)
        self.assertFalse(res.supported)
        self.assertIn("compact", res.text)
        self.assertEqual(base.roles(self.cfg), {})
        self.assertEqual(base.status(self.cfg, "x")[0], "unknown")
        self.assertFalse(harness.REGISTRY["mcode"].nudge(self.cfg, "mc-role", "hi").supported)
        self.assertEqual(harness.get("nope").windows(self.cfg, "x"), [])

    def test_of_wake_list_role(self):
        for name, h in (("mc-role", "mcode"), ("cx-role", "codex"), ("oc-role", "opencode")):
            self.assertEqual(harness.of(self.cfg, name).name, h)
            self.assertEqual(session.role_harness(self.cfg, name), h)
        self.assertEqual(harness.of(self.cfg, "unknown-name").name, "claude")
        self.assertEqual(harness.find(self.cfg, "unknown-name"), "")

    def test_stale_claude_recipe_does_not_shadow_a_mcode_role(self):
        recipe._write({"name": "mc-role", "session_id": "11111111-1111-4111-8111-111111111111", "cwd": self.project})
        self.assertEqual(harness.of(self.cfg, "mc-role").name, "mcode")
        self.assertEqual(session.harness(self.cfg, "mc-role"), "mcode")

    def test_live_claude_row_wins_a_tie(self):
        with mock.patch.object(claude, "by_name", return_value=[{"name": "mc-role"}]):
            self.assertEqual(harness.of(self.cfg, "mc-role").name, "claude")
            self.assertEqual(session.role_harness(self.cfg, "mc-role"), "mcode")  # the role alone stays mcode

    def test_live_window_beats_the_role_list_order(self):
        with mock.patch.object(harness.REGISTRY["opencode"], "windows", return_value=[{"pid": 1}]):
            self.assertEqual(harness.of(self.cfg, "mc-role").name, "opencode")

    def test_a_broken_adapter_hides_no_other(self):
        with mock.patch.object(harness.REGISTRY["mcode"], "role", side_effect=RuntimeError("boom")):
            self.assertEqual(harness.role(self.cfg, "cx-role"), "codex")

    def test_adapter_delegation(self):
        h = harness.of(self.cfg, "cx-role")
        self.assertEqual(h.role(self.cfg, "cx-role")["cwd"], self.project)
        self.assertEqual(h.launch_argv(self.cfg, "cx-role")[0], "codex")
        self.assertEqual(harness.of(self.cfg, "oc-role").status(self.cfg, "oc-role")[0], "unknown")
