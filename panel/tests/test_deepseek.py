import os, sqlite3, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import deepseek as D

T = 1_800_000_000
KEY = "sk-test-MARKER-1234"


class Case(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:", check_same_thread=False)
        D.init(self.c)
        D._last_try = 0.0
        self.calls = []
        os.environ["AIA_DATA_DIR"] = tempfile.mkdtemp()
        os.environ.pop("DEEPSEEK_API_KEY", None)
        self.addCleanup(os.environ.pop, "AIA_DATA_DIR", None)

    def fetch(self, v):
        def f(key):
            self.calls.append(key)
            return v
        return f

    def test_no_key_no_call(self):
        self.assertFalse(D.sample(self.c, T, fetch=self.fetch(5.0), key=""))
        self.assertEqual(self.calls, [])

    def test_at_most_once_in_ten_minutes_failures_included(self):
        self.assertTrue(D.sample(self.c, T, fetch=self.fetch(10.0), key=KEY))
        self.assertFalse(D.sample(self.c, T + 599, fetch=self.fetch(9.0), key=KEY))
        self.assertTrue(D.sample(self.c, T + 600, fetch=self.fetch(9.0), key=KEY))
        self.assertFalse(D.sample(self.c, T + 1300, fetch=self.fetch(None), key=KEY))      # a failure: silent, no row
        self.assertFalse(D.sample(self.c, T + 1400, fetch=self.fetch(8.0), key=KEY))       # and not retried at once
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM ds_balance").fetchone()[0], 2)

    def test_spent_is_the_sum_of_drops_a_top_up_is_not_spending(self):
        for dt_, v in [(0, 10.0), (600, 9.0), (1200, 20.0), (1800, 19.5)]:      # 1.0 spent, then a top-up, then 0.5
            self.c.execute("INSERT INTO ds_balance VALUES(?,?)", (T + dt_, v))
        d = D.data(self.c, T + 2000, usage_db="/nonexistent")
        self.assertAlmostEqual(d["spent_24h_balance"], 1.5)
        self.assertEqual(d["balance_usd"], 19.5)
        self.assertEqual(len(d["samples"]), 4)
        self.assertIsNone(d["spent_24h_counted"])

    def test_old_samples_are_outside_the_24h_window(self):
        self.c.execute("INSERT INTO ds_balance VALUES(?,?)", (T - 90000, 50.0))
        self.c.execute("INSERT INTO ds_balance VALUES(?,?)", (T, 40.0))
        d = D.data(self.c, T + 10, usage_db="/nonexistent")
        self.assertEqual(len(d["samples"]), 1)
        self.assertIsNone(d["spent_24h_balance"])

    def test_the_key_is_not_in_the_data(self):
        D.sample(self.c, T, fetch=self.fetch(10.0), key=KEY)
        self.assertNotIn(KEY, repr(D.data(self.c, T + 1, usage_db="/nonexistent")))
        self.assertNotIn(KEY, "\n".join(self.c.iterdump()))


if __name__ == "__main__":
    unittest.main()
