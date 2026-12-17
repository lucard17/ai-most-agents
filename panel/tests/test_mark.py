"""server._mark_name: the status of a window without a hook mark comes from the session file; a forgotten `shell` is not work."""
import os, sys, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server


class MarkName(unittest.TestCase):
    def mark(self, status, ago):
        idx = {"a": {"status": status, "updated": int((time.time() - ago) * 1000)}}
        return server._mark_name("a", idx)[1]

    def test_shell_status_is_work_only_while_fresh(self):
        self.assertEqual(self.mark("shell", 30), "🔨")
        self.assertEqual(self.mark("shell", 39000), "💤")

    def test_busy_stays_work_however_old(self):
        self.assertEqual(self.mark("busy", 39000), "🔨")


if __name__ == "__main__":
    unittest.main()
