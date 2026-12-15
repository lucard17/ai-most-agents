"""aia pack: a clean move kit; the secret scan skips by rule and the secret text is never in the kit or the output."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from aia import cli_pack

SECRETS = {
    "sk.md": "the key sk-abcdefghijklmnop1234 here",
    "bearer.md": "curl -H 'Authorization: Bearer abcdefghij1234567890'",
    "assign.md": "password = hunter2hunter2hunter2",
    "pem.md": "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----",
    "slack.md": "bot xoxb-1234-5678",
    "blob.md": "the secret is " + "A1b2C3d4" * 6,
}
MARKS = ["sk-abcdefghijklmnop1234", "abcdefghij1234567890", "hunter2hunter2hunter2", "MIIB", "xoxb-1234-5678", "A1b2C3d4A1b2C3d4"]


class Pack(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="aia-pack-"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.hm = os.path.join(self.tmp, "hm", "alice")
        self.work = os.path.join(self.hm, "proj", ".work", "bob")
        self.mem = os.path.join(self.hm, ".claude", "agent-memory", "bob")
        for d in (self.work, self.mem, os.path.join(self.hm, ".claude", "agents"), os.path.join(self.tmp, "cfg"),
                  os.path.join(self.tmp, "data", "recipes"), os.path.join(self.tmp, "data", "pins")):
            os.makedirs(d)
        env = {"HOME": self.hm, "AIA_CONFIG_HOME": os.path.join(self.tmp, "cfg"), "AIA_DATA_DIR": os.path.join(self.tmp, "data"),
               "AIA_STATE_DIR": os.path.join(self.tmp, "state"), "CLAUDE_PROJECT_DIR": os.path.join(self.hm, "proj")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for target in (mock.patch.object(cli_pack.getpass, "getuser", lambda: "alice"),
                       mock.patch.object(cli_pack.shutil, "which", lambda n: None)):
            target.start()
            self.addCleanup(target.stop)
        self.w("hm/alice/.claude/agents/bob.md", "---\nname: bob\n---\nUse DEPLOY_TOKEN and ~/.config/x/credentials.json\n")
        self.w("hm/alice/proj/.work/bob/context.md", "# context\nnotes\n")
        self.w("hm/alice/.claude/agent-memory/bob/m.md", "memory\n")
        self.rec = {"version": 1, "name": "bob", "session_id": "SID123", "cwd": self.hm + "/proj", "agent": "bob",
                    "kind": "interactive", "args": ["--add-dir", self.hm + "/other"], "launcher": "claude-deepseek",
                    "user_set": [], "updated": "x", "command": "cd " + self.hm + " && claude --resume SID123"}
        self.w("data/recipes/bob.json", json.dumps(self.rec))
        self.w("data/pins/SID123", self.work + "\n")
        self.cfg = {"deepseek": {"key_file": "/secret/path/keys.env", "key_var_template": "DEEPSEEK_KEY_{AGENT}", "model": "m1"},
                    "providers": {"ds": "claude-deepseek", "other": "other-wrap"}, "close": {"wrapper_markers": ["private"]},
                    "agents": {"zed": {"deepseek": {"key_var": "ZED_K"}}}, "usage": {"tz": "x"}}
        self.w("cfg/config.json", json.dumps(self.cfg))
        self.out = os.path.join(self.tmp, "kit")

    def w(self, rel, text):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def run_cmd(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli_pack.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def kit_files(self):
        res = {}
        for r, _, ns in os.walk(self.out):
            for n in ns:
                p = os.path.join(r, n)
                with open(p, "rb") as f:
                    res[os.path.relpath(p, self.out)] = f.read()
        return res

    def test_layout(self):
        rc, out, _ = self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(rc, 0)
        files = self.kit_files()
        for f in ("role/bob.md", "home/context.md", "memory/m.md", "recipe.json", "config.template.json", "INSTALL.md", "manifest.json"):
            self.assertIn(f, files)
        inst = files["INSTALL.md"].decode()
        self.assertIn("loginctl enable-linger", inst)
        self.assertIn("aia key set bob", inst)
        self.assertIn("DEEPSEEK_KEY_BOB", inst)
        self.assertIn("DEPLOY_TOKEN", inst)
        self.assertIn("credentials.json", inst)

    def test_without_a_pin_the_home_is_the_cwd_holding_a_context(self):
        os.unlink(os.path.join(self.tmp, "data", "pins", "SID123"))
        folder = os.path.join(self.hm, "role-folder")
        os.makedirs(folder)
        self.w("hm/alice/role-folder/context.md", "# folder home\n")
        self.rec["cwd"] = folder
        self.w("data/recipes/bob.json", json.dumps(self.rec))
        rc, out, _ = self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(rc, 0)
        self.assertIn("home/context.md", self.kit_files())

    def test_hashes_and_paths_are_not_blobs(self):
        from aia.cli_pack import scan_text
        sha = "a1" * 32                                              # a sha-256 digest on a line that says "key"
        self.assertIsNone(scan_text(("cache key " + sha).encode()))
        self.assertIsNone(scan_text(b"token file: /var/lib/some-service/releases/2026-11-24/main-branch/build-7f3a"))
        self.assertEqual(scan_text(("cache key " + "A1b2C3d4" * 6).encode()), "blob")    # 48 mixed characters, not a digest

    def test_exclusions(self):
        self.w("hm/alice/proj/.work/bob/.git/config", "x")
        self.w("hm/alice/proj/.work/bob/node_modules/a/b.js", "x")
        self.w("hm/alice/proj/.work/bob/db.sqlite", "x")
        with open(os.path.join(self.work, "big.txt"), "wb") as f:
            f.write(b"a" * (5 * 1024 * 1024 + 1))
        rc, _, _ = self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(rc, 0)
        files = self.kit_files()
        self.assertEqual([f for f in files if f.startswith("home/")], ["home/context.md"])
        man = json.loads(files["manifest.json"])
        self.assertTrue(len(man["skipped"]) >= 4)

    def test_each_rule_skips_and_text_is_absent(self):
        for n, t in SECRETS.items():
            self.w("hm/alice/proj/.work/bob/" + n, t)
        rc, out, err = self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(rc, 3)
        files = self.kit_files()
        man = json.loads(files["manifest.json"])
        refused = {r["file"]: r["rule"] for r in man["scan"]["refused"]}
        for n in SECRETS:
            self.assertIn("home/" + n, refused)
            self.assertNotIn("home/" + n, files)
        self.assertEqual(set(refused.values()), {"sk-token", "bearer", "assignment", "pem", "slack", "blob"})
        everything = out + err + b"".join(files.values()).decode("utf-8", "replace")
        for m in MARKS:
            self.assertNotIn(m, everything)
        self.assertIn("home/context.md", files)
        self.assertFalse(man["scan"]["ok"])

    def test_secret_file_names_skipped(self):
        for n in (".env", ".env.local", "a.pem", "x.key", "id_rsa", "credentials.json"):
            self.w("hm/alice/proj/.work/bob/" + n, "harmless\n")
        rc, _, _ = self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(rc, 3)
        files = self.kit_files()
        self.assertEqual([f for f in files if f.startswith("home/")], ["home/context.md"])

    def test_check_writes_nothing(self):
        self.w("hm/alice/proj/.work/bob/sk.md", SECRETS["sk.md"])
        rc, out, _ = self.run_cmd(["bob", "--check", "--out", self.out])
        self.assertEqual(rc, 3)
        self.assertFalse(os.path.exists(self.out))
        self.assertIn("include home/context.md", out)
        self.assertIn("REFUSED home/sk.md (rule sk-token)", out)
        self.assertNotIn("abcdefghijklmnop1234", out)
        self.assertEqual(os.listdir(os.getcwd()).count("aia-pack-bob"), 0)

    def test_strict_writes_nothing_on_hit(self):
        self.w("hm/alice/proj/.work/bob/sk.md", SECRETS["sk.md"])
        rc, _, err = self.run_cmd(["bob", "--strict", "--out", self.out])
        self.assertEqual(rc, 3)
        self.assertFalse(os.path.exists(self.out))
        self.assertNotIn("abcdefghijklmnop1234", err)

    def test_strict_clean_writes(self):
        rc, _, _ = self.run_cmd(["bob", "--strict", "--out", self.out])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isdir(self.out))

    def test_recipe_placeholders(self):
        self.run_cmd(["bob", "--out", self.out])
        raw = self.kit_files()["recipe.json"].decode()
        rec = json.loads(raw)
        self.assertNotIn("session_id", rec)
        self.assertNotIn("SID123", raw)
        self.assertNotIn(self.hm, raw)
        self.assertEqual(rec["cwd"], "@HOME@/proj")
        self.assertEqual(rec["args"], ["--add-dir", "@HOME@/other"])
        self.assertNotIn("--resume", rec["command"])
        self.assertEqual((rec["launcher"], rec["agent"], rec["kind"]), ("claude-deepseek", "bob", "interactive"))

    def test_recipe_cwd_outside_home(self):
        self.rec["cwd"] = "/srv/elsewhere"
        self.w("data/recipes/bob.json", json.dumps(self.rec))
        self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(json.loads(self.kit_files()["recipe.json"])["cwd"], "@CWD@")

    def test_config_template_only_agent_keys(self):
        self.run_cmd(["bob", "--out", self.out])
        raw = self.kit_files()["config.template.json"].decode()
        t = json.loads(raw)
        self.assertEqual(set(t), {"providers", "deepseek"})
        self.assertEqual(t["providers"], {"ds": "claude-deepseek"})
        self.assertEqual(t["deepseek"]["key_file"], "@KEYFILE@")
        self.assertEqual(t["deepseek"]["key_var_template"], "DEEPSEEK_KEY_{AGENT}")
        for leak in ("/secret/path", "private", "other-wrap", "ZED_K", "usage"):
            self.assertNotIn(leak, raw)

    def test_manifest_hashes_match(self):
        self.run_cmd(["bob", "--out", self.out, "--tar"])
        files = self.kit_files()
        man = json.loads(files["manifest.json"])
        self.assertEqual({f["path"] for f in man["files"]}, set(files) - {"manifest.json"})
        for f in man["files"]:
            self.assertEqual(f["sha256"], hashlib.sha256(files[f["path"]]).hexdigest())
            self.assertEqual(f["size"], len(files[f["path"]]))
        self.assertTrue(os.path.isfile(self.out + ".tar.gz"))
        self.assertNotIn("alice", json.dumps(man))

    def test_paths_to_review_reported_not_rewritten(self):
        self.w("hm/alice/proj/.work/bob/context.md", "see %s/x and ask alice\n" % self.hm)
        self.run_cmd(["bob", "--out", self.out])
        files = self.kit_files()
        man = json.loads(files["manifest.json"])
        rev = {r["file"]: r["what"] for r in man["paths_to_review"]}
        self.assertEqual(sorted(rev["home/context.md"]), ["home path", "user name"])
        self.assertIn(self.hm, files["home/context.md"].decode())

    def test_no_role_no_memory_still_packs(self):
        os.unlink(os.path.join(self.hm, ".claude", "agents", "bob.md"))
        shutil.rmtree(self.mem)
        rc, _, _ = self.run_cmd(["bob", "--out", self.out])
        self.assertEqual(rc, 0)
        files = self.kit_files()
        self.assertNotIn("role/bob.md", files)
        self.assertFalse([f for f in files if f.startswith("memory/")])
        notes = " ".join(json.loads(files["manifest.json"])["notes"])
        self.assertIn("no role file", notes)
        self.assertIn("memory", notes)

    def test_usage_errors(self):
        self.assertEqual(self.run_cmd([])[0], 2)
        self.assertEqual(self.run_cmd(["bob", "--nope"])[0], 2)
        os.makedirs(self.out)
        open(os.path.join(self.out, "x"), "w").close()
        self.assertEqual(self.run_cmd(["bob", "--out", self.out])[0], 2)


if __name__ == "__main__":
    unittest.main()
