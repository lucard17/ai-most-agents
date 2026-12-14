import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import attention


class T(unittest.TestCase):
    def test_build_and_dedupe(self):
        p = tempfile.mkstemp()[1]
        rows = [{"t": 1, "app": "a", "title": "x", "body": "b"}] * 3 + [{"t": 2, "app": "a", "title": "y", "body": "c"}]
        open(p, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
        tree = {"groups": [{"name": "g", "items": [{"name": "a", "status": "ждёт вас", "unread": 0}, {"name": "b", "status": "простой", "unread": 3}, {"name": "c", "status": "простой", "unread": 1}]}]}
        r = attention.build(tree, p)
        self.assertEqual([i["name"] for i in r["waiting"]], ["a"])
        self.assertEqual([i["name"] for i in r["unread"]], ["b", "c"])       # по убыванию непрочитанного
        self.assertEqual(r["notifications"][0]["title"], "y")                # новые сверху
        self.assertEqual(r["notifications"][1]["count"], 3)                  # повторы свёрнуты


if __name__ == "__main__":
    unittest.main()
