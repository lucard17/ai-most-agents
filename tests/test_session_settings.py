"""Session settings in the recipe: valid values, set/remove, lookup by name and by session id."""

from __future__ import annotations

import unittest

from helpers import SID, Isolated

from aia import recipe, session_settings


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.record("probe", SID)

    def record(self, name, sid, settings=None, **more):
        rec = {"name": name, "session_id": sid, "cwd": self.project, "agent": None, "kind": "interactive",
               "args": [], "user_set": []}
        if settings is not None:
            rec["settings"] = settings
        rec.update(more)
        recipe._write(rec)

    def stored(self, name="probe"):
        return recipe.read(name).get("settings")


class Values(Base):
    def test_of_returns_a_copy_and_empty_without_recipe(self):
        self.record("copy", SID, {"window": 500000, "ping": {"pct": 60}})
        got = session_settings.of("copy")
        self.assertEqual(got, {"window": 500000, "ping": {"pct": 60}})
        got["ping"]["pct"] = 1
        got["window"] = 1
        self.assertEqual(session_settings.of("copy"), {"window": 500000, "ping": {"pct": 60}})
        self.assertEqual(session_settings.of("none"), {})
        self.assertEqual(session_settings.of("../x"), {})

    def test_by_sid_finds_the_recipe_by_session_id(self):
        self.record("s", SID, {"window": 600000})
        self.assertEqual(session_settings.by_sid(SID), {"window": 600000})
        self.assertEqual(session_settings.by_sid("22222222-2222-3333-4444-555555555555"), {})

    def test_tiers_are_three_rising_percentages(self):
        for good, want in (([20, 35, 50], (20, 35, 50)), ([20, 20, 50], (20, 20, 50)),
                           ([1, 100, 100], (1, 100, 100))):
            self.record("t", SID, {"tiers": good})
            self.assertEqual(session_settings.tiers_of("t"), want, good)
        for bad in ([50, 20, 30], [0, 1, 2], [1, 2, 101], [1, 2], [1, 2, 3, 4], ["1", 2, 3], True):
            self.record("t", SID, {"tiers": bad})
            self.assertIsNone(session_settings.tiers_of("t"), bad)
        self.record("t", SID, {})
        self.assertIsNone(session_settings.tiers_of("t"))

    def test_window_is_in_range(self):
        for good in (1000, 500000, 10_000_000):
            self.record("w", SID, {"window": good})
            self.assertEqual(session_settings.window_of("w"), good)
        for bad in (999, 10_000_001, 0, -5, "500000", True, 500.0):
            self.record("w", SID, {"window": bad})
            self.assertIsNone(session_settings.window_of("w"), bad)

    def test_ping_keeps_only_valid_keys(self):
        self.record("p", SID, {"ping": {"mode": "force", "pct": 60, "tokens": 0, "lead": 86400,
                                        "growth": 10_000_000, "period": 0, "junk": 1}})
        self.assertEqual(session_settings.ping_of("p"),
                         {"mode": "force", "pct": 60, "tokens": 0, "lead": 86400,
                          "growth": 10_000_000, "period": 0})
        for bad in ({"mode": "x", "pct": 0, "tokens": -1, "lead": 86401, "growth": -1, "period": 86401},
                    {"pct": "60", "tokens": True}, "off", []):
            self.record("p", SID, {"ping": bad})
            self.assertEqual(session_settings.ping_of("p"), {}, bad)


class SetValue(Base):
    def test_set_each_key_and_remove_back_to_empty(self):
        session_settings.set_value("probe", "tiers", [20, 35, 50])
        session_settings.set_value("probe", "window", 600000)
        session_settings.set_value("probe", "ping.mode", "off")
        session_settings.set_value("probe", "ping.pct", 60)
        session_settings.set_value("probe", "ping.tokens", 0)
        session_settings.set_value("probe", "ping.lead", 300)
        session_settings.set_value("probe", "ping.growth", 1000)
        session_settings.set_value("probe", "ping.period", 120)
        self.assertEqual(self.stored(), {"tiers": [20, 35, 50], "window": 600000,
                                         "ping": {"mode": "off", "pct": 60, "tokens": 0, "lead": 300,
                                                  "growth": 1000, "period": 120}})
        session_settings.set_value("probe", "window", None)
        session_settings.set_value("probe", "ping.mode", None)
        self.assertNotIn("window", self.stored())
        self.assertEqual(self.stored()["ping"], {"pct": 60, "tokens": 0, "lead": 300, "growth": 1000, "period": 120})
        for k in ("pct", "tokens", "lead", "growth", "period"):
            session_settings.set_value("probe", "ping." + k, None)
        self.assertEqual(self.stored(), {"tiers": [20, 35, 50]})
        session_settings.set_value("probe", "tiers", None)
        self.assertIsNone(self.stored())

    def test_a_missing_recipe_or_unknown_key(self):
        with self.assertRaises(KeyError):
            session_settings.set_value("none", "window", 500000)
        with self.assertRaises(ValueError):
            session_settings.set_value("probe", "colour", "red")
        with self.assertRaises(ValueError):
            session_settings.set_value("probe", "ping.colour", 1)

    def test_invalid_values_are_refused_and_nothing_is_written(self):
        bad = [("tiers", [50, 20, 30]), ("tiers", [1, 2]), ("tiers", "20 35 50"),
               ("window", 999), ("window", 10_000_001), ("window", "500000"), ("window", True),
               ("ping.mode", "sometimes"), ("ping.mode", 1), ("ping.pct", 0), ("ping.pct", 101),
               ("ping.tokens", -1), ("ping.tokens", 10_000_001), ("ping.lead", -1), ("ping.lead", 86401),
               ("ping.growth", -1), ("ping.growth", 10_000_001), ("ping.period", -1), ("ping.period", 86401)]
        for key, value in bad:
            with self.assertRaises(ValueError, msg=(key, value)) as cm:
                session_settings.set_value("probe", key, value)
            self.assertTrue(str(cm.exception), key)
        self.assertIsNone(self.stored())

    def test_recipe_helpers_write_and_read(self):
        recipe.set_settings("probe", {"window": 700000})
        self.assertEqual(recipe.settings("probe"), {"window": 700000})
        self.assertEqual(session_settings.of("probe"), {"window": 700000})
        recipe.set_settings("probe", {})
        self.assertIsNone(self.stored())
        self.assertEqual(recipe.settings("probe"), {})
        with self.assertRaises(KeyError):
            recipe.set_settings("none", {"window": 700000})
        self.assertEqual(recipe.settings("none"), {})


if __name__ == "__main__":
    unittest.main()
