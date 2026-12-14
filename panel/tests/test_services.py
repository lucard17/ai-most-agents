import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collectors import services


class T(unittest.TestCase):
    def test_parse_units_failed_first(self):
        t = "a.service loaded active running Alpha thing\nb.service loaded failed failed Beta\nc.timer loaded active waiting X\nc.service loaded inactive dead\n"
        u = services.parse_units(t)
        self.assertEqual([x["unit"] for x in u], ["b", "a", "c"])
        self.assertEqual(u[1]["desc"], "Alpha thing")

    def test_sites(self):
        d = tempfile.mkdtemp()
        open(d + "/x.conf", "w").write("server { server_name x.localhost y.localhost; location / { proxy_pass http://127.0.0.1:8767; } }")
        s = services.sites(d)
        self.assertEqual(s[0]["names"], ["x.localhost", "y.localhost"])
        self.assertEqual(s[0]["upstreams"], ["127.0.0.1:8767"])


if __name__ == "__main__":
    unittest.main()
