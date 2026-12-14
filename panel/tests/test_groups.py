import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import groups as G


class T(unittest.TestCase):
    def test_validate_refusals(self):
        bad = [None, {}, {"order": "x", "assign": {}}, {"order": ["a", "a"], "assign": {}}, {"order": ["Без категории"], "assign": {}},
               {"order": ["a"], "assign": {"x y": "a"}}, {"order": ["a"], "assign": {"x": "b"}}, {"order": ["a\n"], "assign": {}}, {"order": [""], "assign": {}}]
        for b in bad:
            with self.assertRaises(ValueError, msg=b):
                G.validate(b)

    def test_arrange_keeps_empty_groups_and_ungrouped_last(self):
        items = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
        r = G.arrange(items, {"order": ["g1", "empty", "g2"], "assign": {"a": "g2", "b": "g1"}})
        self.assertEqual([(g["name"], [i["name"] for i in g["items"]]) for g in r], [("g1", ["b"]), ("empty", []), ("g2", ["a"]), (G.UNGROUPED, ["c"])])

    def test_rank_orders_agents_inside_groups(self):
        items = [{"name": "a"}, {"name": "b"}, {"name": "c"}, {"name": "d"}]
        d = {"order": ["g"], "assign": {"a": "g", "b": "g", "c": "g", "d": "g"}, "rank": ["c", "a"]}
        r = G.arrange(items, d)
        self.assertEqual([i["name"] for i in r[0]["items"]], ["c", "a", "b", "d"])      # помеченные по rank, остальные — как были

    def test_validate_rank(self):
        ok = G.validate({"order": ["g"], "assign": {}, "rank": ["a", "b"]}); self.assertEqual(ok["rank"], ["a", "b"])
        self.assertNotIn("rank", G.validate({"order": [], "assign": {}}))
        for bad in ("x", ["a", "a"], ["x y"], [1]):
            with self.assertRaises(ValueError, msg=bad):
                G.validate({"order": [], "assign": {}, "rank": bad})

    def test_seed_from_zellij_sessions(self):
        s = G.seed([{"name": "a", "zsession": "mp-bots"}, {"name": "b", "zsession": "infra"}, {"name": "t"}, {"name": "Tab #1", "zsession": "infra"}, {"name": "c", "zsession": "mp-bots"}])
        self.assertEqual(s, {"order": ["mp-bots", "infra"], "assign": {"a": "mp-bots", "b": "infra", "c": "mp-bots"}})


if __name__ == "__main__":
    unittest.main()
