"""Document tabs in the panel: collectors/doc.py reads a text file under the home directory only, and /api/doc serves it."""
import json, os, shutil, tempfile, threading, unittest, urllib.error, urllib.parse, urllib.request
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server
from collectors import doc


class Read(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        os.mkdir(self.home)
        self.old = os.environ.get("HOME")
        os.environ["HOME"] = self.home
        self.f = os.path.join(self.home, "notes", "a.md")
        os.mkdir(os.path.join(self.home, "notes"))
        with open(self.f, "w", encoding="utf-8") as f:
            f.write("# Заголовок\n\nтекст *раз* `код`\n")
        self.outside = os.path.join(self.tmp, "outside.txt")
        with open(self.outside, "w", encoding="utf-8") as f:
            f.write("outside")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_reads_a_text_file_under_home_with_meta_and_cyrillic(self):
        r = doc.read(self.f)
        self.assertEqual(r["error"] if "error" in r else None, None)
        self.assertEqual(r["name"], "a.md")
        self.assertEqual(r["path"], os.path.realpath(self.f))
        self.assertEqual(r["content"], "# Заголовок\n\nтекст *раз* `код`\n")
        self.assertEqual(r["size"], os.path.getsize(self.f))
        self.assertEqual(r["mtime"], int(os.stat(self.f).st_mtime))

    def test_tilde_path_is_expanded(self):
        r = doc.read("~/notes/a.md")
        self.assertEqual(r["name"], "a.md")
        self.assertIn("Заголовок", r["content"])

    def test_only_files_under_home_relative_and_empty_are_refused(self):
        for bad, word in (("", "путь"), ("notes/a.md", "абсолютный"), ("/etc/hostname", "домашнем"),
                          (self.outside, "домашнем"), (os.path.join(self.home, "..", "outside.txt"), "домашнем")):
            r = doc.read(bad)
            self.assertIn("error", r, bad)
            self.assertIn(word, r["error"], bad)

    def test_a_symlink_out_of_home_is_refused_by_the_real_path(self):
        link = os.path.join(self.home, "link.md")
        os.symlink(self.outside, link)
        r = doc.read(link)
        self.assertIn("error", r)
        self.assertIn("домашнем", r["error"])

    def test_missing_and_directory_are_errors_with_a_name(self):
        r = doc.read(os.path.join(self.home, "nope.md"))
        self.assertIn("не найден", r["error"])
        self.assertEqual(r["name"], "nope.md")
        r = doc.read(os.path.join(self.home, "notes"))
        self.assertIn("каталог", r["error"])
        self.assertEqual(r["name"], "notes")

    def test_binary_and_oversize_files_are_refused_with_meta(self):
        b = os.path.join(self.home, "bin.dat")
        with open(b, "wb") as f:
            f.write(b"abc\x00def")
        r = doc.read(b)
        self.assertIn("двоичный", r["error"])
        self.assertEqual(r["name"], "bin.dat")
        big = os.path.join(self.home, "big.txt")
        with open(big, "wb") as f:
            f.write(b"a" * (doc.MAX + 1))
        r = doc.read(big)
        self.assertIn("больше", r["error"])
        self.assertEqual(r["size"], doc.MAX + 1)

    def _mk(self, rel, mode=0o644, text="x"):
        p = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def test_secret_files_are_refused_unread(self):
        secrets = [".config/providers/p1/key", ".config/providers/p1/claude/key", "proj/.env", "proj/prod.env", ".netrc",
                   "proj/credentials.json", ".ssh/config", ".gnupg/pubring.kbx", ".config/aimost/bots/b.json"]
        for rel in secrets:
            r = doc.read(self._mk(rel, text="TOPSECRET"))
            self.assertIn("secret file", r.get("error", ""), rel)
            self.assertNotIn("content", r, rel)
        r = doc.read(self._mk("proj/api_token.txt", mode=0o600))
        self.assertIn("secret file", r.get("error", ""))
        self.assertIn("content", doc.read(self._mk("proj/token-notes.md", mode=0o644)))   # not owner-only: allowed
        self.assertIn("content", doc.read(self._mk("proj/plain.txt", mode=0o600)))        # owner-only but no secret word
        self.assertIn("content", doc.read(self._mk(".config/providers/p1/notes.md")))


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = os.environ.get("HOME")
        os.environ["HOME"] = self.tmp
        self.f = os.path.join(self.tmp, "doc name.md")
        with open(self.f, "w", encoding="utf-8") as f:
            f.write("# Документ\n\nтекст\n")
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.old is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), headers={"Host": "localhost"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_get_api_doc_returns_the_text_by_encoded_path(self):
        st, r = self.get("/api/doc?path=" + urllib.parse.quote(self.f, safe=""))
        self.assertEqual(st, 200, r)
        self.assertEqual(r["name"], "doc name.md")
        self.assertEqual(r["content"], "# Документ\n\nтекст\n")

    def test_get_api_doc_refuses_outside_home_with_an_error_field(self):
        st, r = self.get("/api/doc?path=" + urllib.parse.quote("/etc/hostname", safe=""))
        self.assertEqual(st, 200)
        self.assertIn("домашнем", r["error"])
        st, r = self.get("/api/doc")
        self.assertEqual(st, 200)
        self.assertIn("путь", r["error"])

    def test_role_days_is_parsed_clamped_and_never_a_500(self):
        seen = []
        old = server.role_data
        server.role_data = lambda name, days: (seen.append(days), "{}")[1]
        try:
            for q in ("x", "-5", "0", "999", "7", ""):
                req = urllib.request.Request("http://127.0.0.1:%d/api/role?name=r%d&days=%s" % (self.port, len(seen), q), headers={"Host": "localhost"})
                try:
                    with urllib.request.urlopen(req) as r:
                        st = r.status
                except urllib.error.HTTPError as e:
                    st = e.code
                    e.close()
                self.assertEqual(st, 200, q)
        finally:
            server.role_data = old
        self.assertEqual(seen, [3, 3, 3, 365, 7, 3])


if __name__ == "__main__":
    unittest.main()
