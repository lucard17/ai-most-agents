import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import attention


class T(unittest.TestCase):
    def test_build_and_dedupe(self):
        p = tempfile.mkstemp()[1]
        rows = [{"t": 1, "app": "a", "title": "x", "body": "b"}] * 3 + [{"t": 2, "app": "a", "title": "y", "body": "c"}]
        open(p, "w").write("\n".join(json.dumps(r) for r in rows) + "\n")
        tree = {"groups": [{"name": "g", "items": [{"name": "a", "status": "waiting_you", "unread": 0}, {"name": "b", "status": "idle", "unread": 3}, {"name": "c", "status": "idle", "unread": 1}]}]}
        r = attention.build(tree, p)
        self.assertEqual([i["name"] for i in r["waiting"]], ["a"])
        self.assertEqual([i["name"] for i in r["unread"]], ["b", "c"])       # по убыванию непрочитанного
        self.assertEqual(r["notifications"][0]["title"], "y")                # новые сверху
        self.assertEqual(r["notifications"][1]["count"], 3)                  # повторы свёрнуты
        self.assertEqual(r["limits"], [])

    def test_a_limit_source_failing_for_a_series_appears_in_attention(self):
        tree = {"groups": [{"name": "g", "items": []}]}
        rows = [
            {"alias": "minimax", "family": "minimax", "status": "error", "error": "ConnectionResetError",
             "error_count": 3, "last_ok": 1797700000, "error_since": 1797700600},
            {"alias": "go-a", "family": "go", "status": "error", "error": "HTTP 503", "error_count": 2, "last_ok": 1},
            {"alias": "go-b", "family": "go", "status": "ok", "last_ok": 1797700000},
            {"alias": "tesla", "family": "tesla", "status": "unknown"},
        ]
        r = attention.build(tree, limits=rows, alert_after=3)
        self.assertEqual([(l["alias"], l["error"], l["error_count"], l["last_ok"]) for l in r["limits"]],
                         [("minimax", "ConnectionResetError", 3, 1797700000)])
        r2 = attention.build(tree, limits=rows, alert_after=2)
        self.assertEqual([l["alias"] for l in r2["limits"]], ["minimax", "go-a"])


if __name__ == "__main__":
    unittest.main()


class Readiness(unittest.TestCase):
    def test_readiness_problems_come_from_the_state_file(self):
        p = os.path.join(tempfile.mkdtemp(), "readiness.json")
        json.dump({"at": 1, "roles": {"ai-playbooks": ["error: provider claude-ams2 is not in config providers"]}},
                  open(p, "w"))
        got = attention.readiness(p)
        self.assertEqual(got, [{"name": "ai-playbooks",
                                "lines": ["error: provider claude-ams2 is not in config providers"]}])
        tree = {"groups": [{"name": "g", "items": []}]}
        r = attention.build(tree, problems=got)
        self.assertEqual(r["problems"][0]["name"], "ai-playbooks")
        self.assertEqual(attention.readiness("/nonexistent/x.json"), [])
