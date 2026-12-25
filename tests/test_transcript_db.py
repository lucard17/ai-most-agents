"""aia transcript db — the SQLite archive of every projects-dir file: compressed blobs, dedupe, verify, extract."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import config, transcript, transcript_db

SID1 = "11111111-1111-4111-8111-111111111111"
SID2 = "22222222-2222-4222-8222-222222222222"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = transcript.main(argv)
    return rc, out.getvalue(), err.getvalue()


class Archive(Isolated):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "projects")
        self.root2 = os.path.join(self.tmp, "provider-projects")
        self.db = os.path.join(self.tmp, "transcript-archive.db")
        self.main1 = self.write_file(os.path.join(self.root, "-proj-a", SID1 + ".jsonl"),
                                     (json.dumps({"type": "user", "text": "hello world "}) + "\n") * 50)
        self.side1 = self.write_file(os.path.join(self.root, "-proj-a", SID1, "subagents", "agent-1.jsonl"),
                                     '{"type":"assistant","text":"sidecar"}\n')
        self.main2 = self.write_file(os.path.join(self.root, "-proj-b", SID2 + ".jsonl"),
                                     '{"type":"user","text":"second session"}\n')
        self.copy1 = self.write_file(os.path.join(self.root2, "-proj-a", SID1 + ".jsonl"), self.raw(self.main1))

    @staticmethod
    def raw(path):
        with open(path, "rb") as f:
            return f.read()

    def write_file(self, path, content):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = content.encode() if isinstance(content, str) else content
        with open(path, "wb") as f:
            f.write(data)
        os.utime(path, (1700000000, 1700000000))
        return path

    def archive(self, roots=None, **kw):
        cfg = config.load(self.project)
        out = io.StringIO()
        with redirect_stdout(out):
            return transcript_db.archive(cfg, roots=roots if roots is not None else [self.root, self.root2],
                                         db_file=self.db, **kw)

    def rows(self, sql, args=()):
        db = sqlite3.connect(self.db)
        try:
            return list(db.execute(sql, args))
        finally:
            db.close()

    def test_a_held_archive_lock_skips_the_run(self):
        import subprocess
        import sys
        src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import time; from aia import locks; l=locks.held('transcript-db',0); l.__enter__(); "
                                   "print('ok',flush=True); time.sleep(30)"],
                                  env=dict(os.environ, PYTHONPATH=src), stdout=subprocess.PIPE)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), b"ok")
        out = io.StringIO()
        with redirect_stdout(out):
            stats = transcript_db.archive(config.load(self.project), roots=[self.root], db_file=self.db)
        self.assertIn("another archive run is going", out.getvalue())
        self.assertEqual(stats["archived"], 0)
        self.assertFalse(os.path.exists(self.db), "a skipped run never touches the database")

    def test_archives_all_files_dedupes_blobs_and_is_incremental(self):
        stats = self.archive()
        self.assertEqual((stats["scanned"], stats["archived"], stats["skipped"]), (4, 4, 0))
        self.assertEqual(stats["files_total"], 4)
        self.assertEqual(stats["new_blobs"], 3, "the same transcript body in two roots shares one blob")
        self.assertEqual(stats["dedup_hits"], 1)
        self.assertLess(stats["blob_total"], stats["raw_total"], "compressible JSONL is stored smaller")
        self.assertEqual(self.rows("SELECT count(*) FROM files")[0][0], 4)
        self.assertEqual(self.rows("SELECT sid FROM files WHERE rel_path LIKE ?", ("%" + SID1 + "/%",))[0][0], SID1)
        self.assertEqual(self.rows("SELECT sid FROM files WHERE path = ?", (self.main2,))[0][0], SID2)
        again = self.archive()
        self.assertEqual((again["archived"], again["skipped"]), (0, 4), "unchanged files are skipped")
        self.write_file(self.main2, '{"type":"user","text":"second session, grown"}\n')
        grown = self.archive()
        self.assertEqual((grown["archived"], grown["changed"]), (1, 1))
        self.assertEqual(self.rows("SELECT count(*) FROM files")[0][0], 4)
        self.assertEqual(self.rows("SELECT count(*) FROM blobs")[0][0], 3, "the replaced file's old blob is dropped")

    def test_verify_and_corruption(self):
        self.archive()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(transcript_db.verify(db_file=self.db), 0)
        self.assertIn("verify ok", out.getvalue())
        db = sqlite3.connect(self.db)
        db.execute("UPDATE blobs SET data = ? WHERE sha256 = (SELECT sha256 FROM files WHERE path = ?)",
                   (b"not zstd at all", self.main2))
        db.commit()
        db.close()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(transcript_db.verify(db_file=self.db), 1)
        self.assertIn("FAIL blob", out.getvalue())

    def test_extract_by_sid_and_by_path_roundtrips_exact_bytes(self):
        self.archive()
        dest = os.path.join(self.tmp, "restored")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(transcript_db.extract(SID1, db_file=self.db, to=dest), 0)
        self.assertEqual(self.raw(os.path.join(dest, "-proj-a", SID1 + ".jsonl")), self.raw(self.main1))
        self.assertEqual(self.raw(os.path.join(dest, "-proj-a", SID1, "subagents", "agent-1.jsonl")),
                         self.raw(self.side1))
        # an existing file is not overwritten without --force
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(transcript_db.extract(SID1, db_file=self.db, to=dest), 1)
        self.assertIn("--force", err.getvalue())
        # by full path, with a fresh destination
        dest2 = os.path.join(self.tmp, "one")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(transcript_db.extract(self.main2, db_file=self.db, to=dest2), 0)
        self.assertEqual(self.raw(os.path.join(dest2, "-proj-b", SID2 + ".jsonl")), self.raw(self.main2))

    def test_cli_db_commands_and_archive_db_alias(self):
        rc, out, err = run(["archive-db", "--dry", "--root", self.root])
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("(dry)", out)
        self.assertFalse(os.path.exists(transcript_db.db_path(config.load(self.project))))
        rc, out, err = run(["db", "archive", "--root", self.root, "--root", self.root2])
        self.assertEqual((rc, err), (0, ""), out)
        rc, out, err = run(["db", "ls", "--json", "--sid", SID1])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["files"], 3)  # two files in root + the identical copy in root2
        self.assertEqual({r["rel_path"] for r in data["rows"]},
                         {"-proj-a/%s.jsonl" % SID1, "-proj-a/%s/subagents/agent-1.jsonl" % SID1})
        rc, out, err = run(["db", "verify"])
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("verify ok", out)

    def test_compression_roundtrip_for_every_codec(self):
        data = (b'{"type":"assistant","text":"compress me"}\n') * 1000
        codec, blob = transcript_db.compress_bytes(data, 3)
        self.assertIn(codec, transcript_db.CODECS)
        self.assertLess(len(blob), len(data))
        self.assertEqual(transcript_db.decompress_bytes(codec, blob), data)
        self.assertEqual(hashlib.sha256(data).hexdigest(), hashlib.sha256(transcript_db.decompress_bytes(codec, blob)).hexdigest())


if __name__ == "__main__":
    unittest.main()
