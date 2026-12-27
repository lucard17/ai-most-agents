import json, os, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import registry as R


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.c = sqlite3.connect(":memory:", check_same_thread=False)

    def test_rank_saved_and_kept_without_rank(self):
        R.init(self.c, self.d)
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g", "b": "g"}, "rank": ["b", "a"]})
        self.assertEqual(R.get_groups(self.c)["rank"], ["b", "a"])
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}})                    # без rank порядок не трогаем
        self.assertEqual(R.get_groups(self.c)["rank"], ["b", "a"])
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}, "rank": []})        # пустой rank — сброс
        self.assertEqual(R.get_groups(self.c)["rank"], [])

    def test_a_forgotten_agent_is_not_brought_back_by_a_stale_save(self):
        R.init(self.c, self.d)
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g", "b": "g"}, "rank": ["b", "a"]})
        R.forget(self.c, "b")
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g", "b": "g"}, "rank": ["b", "a"]})   # a page that has not heard of the forget
        self.assertEqual(sorted(R.agents(self.c)), ["a"])
        self.assertEqual(R.get_groups(self.c)["rank"], ["a"])

    def test_a_window_shown_on_the_screen_can_be_placed_in_a_category_without_being_registered(self):
        R.init(self.c, self.d)
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}, "rank": ["a"]})
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g", "m": "g"}, "rank": ["m", "a"]}, shown={"a", "m"})
        self.assertEqual(R.get_groups(self.c)["assign"]["m"], "g")
        self.assertEqual(R.get_groups(self.c)["rank"], ["m", "a"])
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g", "z": "g"}, "rank": ["z", "a"]}, shown={"a", "m"})   # z is neither registered nor shown
        self.assertNotIn("z", R.get_groups(self.c)["assign"])

    def test_migrates_old_json_once(self):
        json.dump({"order": ["g1", "g2"], "assign": {"a": "g1"}}, open(self.d + "/groups.json", "w"))
        json.dump({"два": {"scheme": "2h", "slots": ["a", "b"]}}, open(self.d + "/layouts.json", "w"))
        R.init(self.c, self.d)
        g = R.get_groups(self.c)
        self.assertTrue(g.pop("rev"))
        self.assertEqual(g, {"order": ["g1", "g2"], "assign": {"a": "g1"}, "rank": []})
        self.assertEqual(R.get_layouts(self.c)["два"]["slots"], ["a", "b"])
        self.assertTrue(os.path.exists(self.d + "/groups.json.migrated"))
        R.init(self.c, self.d)                                        # повторно ничего не ломает
        self.assertEqual(R.get_groups(self.c)["order"], ["g1", "g2"])

    def test_migrate_keeps_the_legacy_rank_whatever_the_state_dir_is_called(self):
        d = os.path.join(self.d, "rank-dir")
        os.mkdir(d)
        json.dump({"order": ["g"], "assign": {"a": "g", "b": "g"}, "rank": ["b", "a"]}, open(d + "/groups.json", "w"))
        R.init(self.c, d)
        self.assertEqual(R.get_groups(self.c)["rank"], ["b", "a"])

    def test_agents_registry_and_forget(self):
        R.init(self.c, self.d)
        R.touch(self.c, ["a"], seed=["a", "b", "bad name"], now=100)
        self.assertEqual(sorted(R.agents(self.c)), ["a", "b"])        # b из снимка (реестр был пуст), «bad name» отброшен
        R.touch(self.c, [], seed=["zzz"], now=200)                    # реестр не пуст — seed не берётся
        self.assertNotIn("zzz", R.agents(self.c))
        self.assertEqual(R.agents(self.c)["a"]["seen"], 100)
        self.assertTrue(R.forget(self.c, "b"))
        self.assertFalse(R.forget(self.c, "b"))

    def test_set_groups_is_replace_and_validated(self):
        R.init(self.c, self.d)
        R.set_groups(self.c, {"order": ["x", "y"], "assign": {"a": "x", "b": "y"}})
        R.set_groups(self.c, {"order": ["y"], "assign": {"b": "y"}})
        g = R.get_groups(self.c)
        self.assertTrue(g.pop("rev"))
        self.assertEqual(g, {"order": ["y"], "assign": {"b": "y"}, "rank": []})   # x и привязка a исчезли
        with self.assertRaises(ValueError):
            R.set_groups(self.c, {"order": ["y"], "assign": {"b": "zzz"}})
        self.assertEqual(R.get_groups(self.c)["order"], ["y"])        # неудачная запись ничего не меняет

    def test_a_save_on_a_stale_rev_is_refused_and_changes_nothing(self):
        R.init(self.c, self.d)
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}, "rank": ["a"]})
        seen = R.get_groups(self.c)["rev"]
        R.set_groups(self.c, {"order": ["g", "h"], "assign": {"a": "h"}, "rank": ["a"]})   # другая вкладка успела раньше
        with self.assertRaises(R.Conflict):
            R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}, "rank": ["a"], "rev": seen})
        cur = R.get_groups(self.c)
        self.assertEqual((cur["order"], cur["assign"]), (["g", "h"], {"a": "h"}))   # отказ ничего не изменил
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}, "rank": ["a"], "rev": cur["rev"]})   # свежий rev проходит
        self.assertEqual(R.get_groups(self.c)["assign"], {"a": "g"})
        with self.assertRaises(ValueError):
            R.set_groups(self.c, {"order": ["g"], "assign": {"a": "zzz"}})        # невалидное — всё ещё ValueError

    def test_rev_follows_the_content_only(self):
        R.init(self.c, self.d)
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}})
        r1 = R.get_groups(self.c)["rev"]
        self.assertEqual(R.get_groups(self.c)["rev"], r1)         # то же содержимое — тот же rev
        R.set_groups(self.c, {"order": ["g"], "assign": {"a": "g"}, "rev": r1})
        self.assertEqual(R.get_groups(self.c)["rev"], r1)         # сохранение без изменений rev не двигает
        R.set_groups(self.c, {"order": ["g", "h"], "assign": {"a": "g"}})
        self.assertNotEqual(R.get_groups(self.c)["rev"], r1)

    def test_action_log_trims_and_orders(self):
        R.init(self.c, self.d)
        R.log(self.c, "restart", "a", "ok", 0, now=1)
        R.log(self.c, "up", "b", "x" * 500, 1, now=2)
        r = R.recent(self.c)
        self.assertEqual([x["kind"] for x in r], ["up", "restart"])
        self.assertEqual(len(r[0]["detail"]), 200)

    def test_layouts_roundtrip(self):
        R.init(self.c, self.d)
        R.set_layouts(self.c, {"a": {"scheme": "1", "slots": ["x"]}})
        self.assertEqual(R.get_layouts(self.c), {"a": {"scheme": "1", "slots": ["x"]}})


if __name__ == "__main__":
    unittest.main()
