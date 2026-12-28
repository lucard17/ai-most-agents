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


class Remote(unittest.TestCase):
    """read_remote: a document of a remote node goes through the node's `doc` command from the config; the reply is checked."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.conf = os.path.join(self.tmp, "conf")
        os.mkdir(self.conf)
        self.old = os.environ.get("AIA_CONFIG_HOME")
        os.environ["AIA_CONFIG_HOME"] = self.conf

    def tearDown(self):
        if self.old is None:
            os.environ.pop("AIA_CONFIG_HOME", None)
        else:
            os.environ["AIA_CONFIG_HOME"] = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, nodes_):
        with open(os.path.join(self.conf, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"nodes": nodes_}, f)

    def doc_cmd(self, code):
        p = os.path.join(self.tmp, "fake-%d.py" % len(os.listdir(self.tmp)))
        with open(p, "w", encoding="utf-8") as f:
            f.write(code)
        return [sys.executable, p, "{path}"]

    def test_the_nodes_doc_command_returns_the_text_and_fields_are_checked(self):
        self.cfg({"n1": {"cmd": ["x"], "doc": self.doc_cmd(
            "import json,sys; print(json.dumps({'path': sys.argv[1], 'name': 'a.md', 'size': 3, 'mtime': 5, 'content': 'abc', 'extra': 'drop'}))")}})
        r = doc.read_remote("n1", "/home/agent/work/a.md")
        self.assertEqual((r["content"], r["name"], r["size"], r["mtime"], r["node"], r["path"]),
                         ("abc", "a.md", 3, 5, "n1", "/home/agent/work/a.md"))
        self.assertNotIn("extra", r)
        self.cfg({"n2": {"cmd": ["x"], "doc": self.doc_cmd("import json; print(json.dumps({'error': 'secret file — not shown', 'path': '/x'}))")}})
        r = doc.read_remote("n2", "/home/agent/x")
        self.assertEqual(r["error"], "secret file — not shown")
        self.assertNotIn("content", r)

    def test_a_bad_reply_a_failed_command_a_missing_doc_and_a_relative_path_are_errors(self):
        self.cfg({"n1": {"cmd": ["x"], "doc": self.doc_cmd("print('not json')")},
                  "n2": {"cmd": ["x"], "doc": self.doc_cmd("import sys; sys.exit(3)")},
                  "n3": {"cmd": ["x"]},
                  "n4": {"cmd": ["x"], "doc": ["cat", "{path}", "{agent}"]},
                  "n5": {"cmd": ["x"], "doc": self.doc_cmd("import json; print(json.dumps({'path': '/x', 'content': 'a'}))")}})
        self.assertIn("не тот ответ", doc.read_remote("n1", "/a/b")["error"])
        self.assertIn("не сработала", doc.read_remote("n2", "/a/b")["error"])
        self.assertIn("не задана команда doc", doc.read_remote("n3", "/a/b")["error"])
        self.assertIn("не задана команда doc", doc.read_remote("n4", "/a/b")["error"])   # a foreign placeholder drops doc
        self.assertIn("абсолютный", doc.read_remote("n5", "relative/a.md")["error"])
        self.assertIn("не задана команда doc", doc.read_remote("ghost", "/a/b")["error"])

    def test_an_oversize_or_binary_reply_is_refused(self):
        self.cfg({"big": {"cmd": ["x"], "doc": self.doc_cmd("import json; print(json.dumps({'content': 'a' * %d}))" % (doc.MAX + 1))},
                  "bin": {"cmd": ["x"], "doc": self.doc_cmd("import json; print(json.dumps({'content': 'a' + chr(0) + 'b'}))")}})
        self.assertIn("больше", doc.read_remote("big", "/a/b")["error"])
        self.assertIn("двоичный", doc.read_remote("bin", "/a/b")["error"])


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

    def test_get_api_doc_with_node_asks_the_nodes_doc_command(self):
        conf = os.path.join(self.tmp, "conf"); os.mkdir(conf)
        fake = os.path.join(self.tmp, "fake_doc.py")
        with open(fake, "w", encoding="utf-8") as f:
            f.write("import json,sys; print(json.dumps({'path': sys.argv[1], 'name': 'r.md', 'content': 'узел'}))")
        with open(os.path.join(conf, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"nodes": {"n1": {"cmd": ["x"], "doc": [sys.executable, fake, "{path}"]}}}, f)
        old = os.environ.get("AIA_CONFIG_HOME"); os.environ["AIA_CONFIG_HOME"] = conf
        try:
            st, r = self.get("/api/doc?path=" + urllib.parse.quote("/home/agent/work/r.md", safe="") + "&node=n1")
            self.assertEqual(st, 200, r)
            self.assertEqual((r["content"], r["name"], r["node"]), ("узел", "r.md", "n1"))
            st, r = self.get("/api/doc?path=%2Fhome%2Fagent%2Fr.md&node=ghost")
            self.assertEqual(st, 200)
            self.assertIn("не задана команда doc", r["error"])
        finally:
            if old is None:
                os.environ.pop("AIA_CONFIG_HOME", None)
            else:
                os.environ["AIA_CONFIG_HOME"] = old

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
