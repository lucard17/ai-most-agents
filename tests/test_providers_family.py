"""providers.family_of — the one family rule (explicit limits entry > provider object family > preset > provider)."""

from __future__ import annotations

import unittest

from aia import limits, providers


class FamilyOf(unittest.TestCase):
    def test_plain_claude_and_empty_are_claude(self):
        self.assertEqual(providers.family_of({}, "claude"), "claude")
        self.assertEqual(providers.family_of({}, ""), "claude")

    def test_an_identity_wrapper_is_claude_by_its_launcher_and_by_its_stripped_name(self):
        cfg = {"protected_launcher_prefixes": ["claude-acct-"], "identities": ["work-id"]}
        self.assertEqual(providers.family_of(cfg, "claude-acct-ops"), "claude")
        self.assertEqual(providers.family_of(cfg, "acct-ops"), "claude")
        self.assertEqual(providers.family_of(cfg, "work-id"), "claude")

    def test_a_bare_provider_is_its_own_family_and_a_launcher_path_names_its_provider(self):
        self.assertEqual(providers.family_of({}, "minimax"), "minimax")
        self.assertEqual(providers.family_of({}, "/usr/bin/claude-minimax"), "minimax")

    def test_the_preset_and_the_object_family_name_the_family(self):
        cfg = {"go-b": {"preset": "go"}, "x": {"preset": "go", "family": "other"}}
        self.assertEqual(providers.family_of(cfg, "go-b"), "go")
        self.assertEqual(providers.family_of(cfg, "claude-go-b"), "go")
        self.assertEqual(providers.family_of(cfg, "x"), "other")

    def test_an_explicit_limits_entry_wins_family_then_source(self):
        cfg = {"go-b": {"preset": "go"},
               "limits": {"providers": {"go-b": {"family": "fam", "source": "src"}, "m": {"source": "src2"},
                                        "s": "src3"}}}
        self.assertEqual(providers.family_of(cfg, "go-b"), "fam")
        self.assertEqual(providers.family_of(cfg, "claude-go-b"), "fam")
        self.assertEqual(providers.family_of(cfg, "m"), "src2")
        self.assertEqual(providers.family_of(cfg, "s"), "src3")

    def test_limits_subscriptions_without_an_explicit_map_use_it(self):
        cfg = {"providers": {"go": "claude-go", "go-b": "claude-go-b", "claude": "claude"}, "go-b": {"preset": "go"}}
        fams = {s["alias"]: s["family"] for s in limits.subscriptions(cfg)}
        self.assertEqual(fams, {"go": "go", "go-b": "go", "claude": "claude"})


if __name__ == "__main__":
    unittest.main()
