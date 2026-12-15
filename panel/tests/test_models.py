import json, os, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import models as M

T = 1_800_000_000


class Case(unittest.TestCase):
    def test_no_database_is_an_empty_breakdown(self):
        d = tempfile.mkdtemp()
        self.assertEqual(M.data(3, os.path.join(d, "none.db")), {"days": 3, "by_model": [], "series_by_model": []})

    def test_reads_all_roles_read_only(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "u.db")
        c = sqlite3.connect(p)
        c.executescript("CREATE TABLE events(mid TEXT PRIMARY KEY, file TEXT, sid TEXT, side INTEGER, ts REAL, gap REAL, waker TEXT,"
                        " inp INTEGER, out INTEGER, cw1h INTEGER, cw5m INTEGER, cr INTEGER, model TEXT);")
        for i, (sid, m) in enumerate([("a", "claude-x"), ("b", "claude-x"), ("b", "other-m")]):
            c.execute("INSERT INTO events VALUES(?,?,?,0,?,NULL,NULL,1,10,0,0,0,?)", (str(i), "f" + sid, sid, T - 60 * i, m))
        c.commit(); c.close()
        v = M.data(3, p, now=T)
        self.assertEqual({m["model"]: m["requests"] for m in v["by_model"]}, {"claude-x": 2, "other-m": 1})
        json.dumps(v)


if __name__ == "__main__":
    unittest.main()
