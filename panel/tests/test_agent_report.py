"""The agent section's read-only report line: text and link come from the `report` block of /api/agent/view (views/reporttext.js,
pure functions run in node), the view carries the block, and the section has no new POST."""
import json, os, shutil, subprocess, sys, tempfile, unittest

WEB = os.path.join(os.path.dirname(__file__), "..", "web")
SRC = os.path.join(os.path.dirname(__file__), "..", "..", "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def read(rel):
    with open(os.path.join(WEB, rel), encoding="utf-8") as f:
        return f.read()


def node(expr):
    js = "import { reportText, docHref, lastHead } from %s;\nconsole.log(JSON.stringify(%s));" % (
        json.dumps("file://" + os.path.abspath(os.path.join(WEB, "views", "reporttext.js"))), expr)
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "t.mjs")
        with open(p, "w") as f:
            f.write(js)
        r = subprocess.run(["node", p], capture_output=True, text=True, timeout=30)
    finally:
        shutil.rmtree(d)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Text(unittest.TestCase):
    def test_none_fresh_stale_and_no_date(self):
        self.assertEqual(node("reportText({present:false})"), "Отчёт: нет файла report.md")
        self.assertEqual(node("reportText({present:true,updated:'2026-12-20',days:6,stale:false,stale_days:14})"),
                         "Отчёт: обновлён 2026-12-20 (6 дн.)")
        self.assertEqual(node("reportText({present:true,updated:'2026-11-01',days:55,stale:true,stale_days:14})"),
                         "Отчёт: устарел — обновлён 2026-11-01 (55 дн.), порог 14 дн.")
        self.assertIn("устарел", node("reportText({present:true,updated:null,days:null,stale:true,stale_days:14})"))

    def test_the_link_is_the_doc_tab_address(self):
        self.assertEqual(node("docHref('/a b/report.md')"), "#/sessions?doc=%2Fa%20b%2Freport.md")
        self.assertEqual(node("lastHead({path:'/h/report-last.md',head:['a','b']})"),
                         {"href": "#/sessions?doc=%2Fh%2Freport-last.md", "head": "a\nb"})
        self.assertIsNone(node("lastHead(null)"))


class Section(unittest.TestCase):
    def test_the_section_shows_the_line_and_the_last_report_and_posts_nothing_new(self):
        sec = read("views/agentsec.js")
        for word in ('id="ag-report"', 'id="ag-report-last"', "reportText(v.report)", "docHref(v.report.path)", "/views/reporttext.js"):
            self.assertIn(word, sec)
        self.assertEqual(sec.count("post('/api/"), 3)           # set, adopt, action (session plugin switch): as before, nothing for the report
        self.assertNotIn("/api/agent/report", sec)


class View(unittest.TestCase):
    def test_the_view_carries_the_report_block(self):
        from collectors import manifest
        root = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(root, "agents", "devx"))
            with open(os.path.join(root, "agents", "devx", "agent.json"), "w") as f:
                json.dump({"version": 1}, f)
            with open(os.path.join(root, "agents", "devx", "report.md"), "w") as f:
                f.write("## Goal now\nx\n\nUpdated: 2026-12-20\n")
            os.makedirs(os.path.join(root, "cfg"))
            with open(os.path.join(root, "cfg", "config.json"), "w") as f:
                json.dump({"agent": {"dirs": [os.path.join(root, "agents")]}, "tab": {"agent_dirs": []}}, f)
            old = {k: os.environ.get(k) for k in ("AIA_CONFIG_HOME", "AIA_STATE_DIR")}
            os.environ["AIA_CONFIG_HOME"] = os.path.join(root, "cfg")
            os.environ["AIA_STATE_DIR"] = os.path.join(root, "state")
            try:
                v = manifest.view("devx")
            finally:
                for k, x in old.items():
                    os.environ.pop(k, None) if x is None else os.environ.__setitem__(k, x)
            self.assertTrue(v["report"]["present"])
            self.assertEqual(v["report"]["updated"], "2026-12-20")
            self.assertTrue(v["report"]["path"].endswith("devx/report.md"))
        finally:
            shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
