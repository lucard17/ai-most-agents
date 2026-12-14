import os, sys, sqlite3, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import machine


class T(unittest.TestCase):
    def test_meminfo(self):
        m = machine.meminfo("MemTotal:  1000 kB\nMemAvailable:  250 kB\nBad\n")
        self.assertEqual((m["MemTotal"], m["MemAvailable"]), (1024000, 256000))

    def test_record_history_and_trim(self):
        c = sqlite3.connect(":memory:")
        machine.connect(c)
        machine.record(c, now=1000000, s={"mem_used": 5, "gpu_busy": 7})
        machine.record(c, now=1000000 + 20 * 86400, s={"mem_used": 6})          # старая запись (>14 суток) удаляется
        h = machine.history(c, hours=10**6, now=1000000 + 20 * 86400 + 10)
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["mem_used"], 6)
        self.assertIsNone(h[0]["gpu_busy"])

    def test_sample_runs(self):
        s = machine.sample()
        self.assertGreater(s["mem_total"], 0)
        self.assertGreater(s["disk_total"], 0)


if __name__ == "__main__":
    unittest.main()
