"""aia transcript archive — cut the prefix before the last compact_boundary into a compressed archive, keep the tail."""

from __future__ import annotations

import gzip
import io
import json
import os
import subprocess
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from unittest import mock

from aia import claude, codex, recipe, tab, transcript

SID = "11111111-2222-3333-4444-555555555555"


def boundary(ts, i, cwd=""):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": ts, "uuid": "cb-%d" % i,
            "content": "Conversation compacted", "cwd": cwd}


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = transcript.main(argv)
    return rc, out.getvalue(), err.getvalue()


def uncompress(path):
    if path.endswith(".zst"):
        return subprocess.run(["zstd", "-d", "-q", "-c", path], capture_output=True, check=True).stdout
    with gzip.open(path, "rb") as f:
        return f.read()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.path = self.transcript(SID, [
            {"type": "custom-title", "customTitle": "first-name"},
            {"type": "user", "cwd": self.project, "message": {"content": "SECRET-PROMPT"}},
            {"type": "user", "message": {"content": "x" * 2000}},   # a prefix big enough for the small thresholds of the trim tests
            {"type": "assistant", "n": 1},
            boundary("2026-12-18T09:00:00.000Z", 1, self.project),
            {"type": "assistant", "n": 2},
            boundary("2026-12-18T10:00:00.000Z", 2, self.project),
            {"type": "custom-title", "customTitle": "deployer"},
            {"type": "assistant", "n": 3},
        ])
        with open(self.path, "rb") as f:
            self.orig = f.read()
        i = self.orig.rfind(b'"compact_boundary"')
        self.cut = self.orig.rfind(b"\n", 0, i) + 1        # the second (last) boundary line starts here

    def archives(self, sid=SID):
        d = os.path.join(self.tmp, "data", "transcripts", sid)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []


class Archive(Base):
    def test_archive_cuts_the_prefix_into_a_compressed_archive_and_leaves_the_tail(self):
        rc, out, err = run(["archive", SID])
        self.assertEqual(rc, 0, err)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig[self.cut:])
        files = self.archives()
        self.assertEqual(len(files), 1, files)
        self.assertIn("20261218T1000", files[0])
        self.assertIn("to-line6", files[0])
        d = os.path.join(self.tmp, "data", "transcripts", SID)
        self.assertEqual(uncompress(os.path.join(d, files[0])), self.orig[:self.cut])
        self.assertIn("→", out)
        # the readers take the cwd and the title from the tail
        self.assertEqual(claude.session_title(SID), "deployer")
        self.assertEqual(tab.transcript_cwd(SID), self.project)

    def test_the_dry_run_changes_nothing(self):
        rc, out, err = run(["archive", SID, "--dry"])
        self.assertEqual(rc, 0, err)
        self.assertIn("(dry)", out)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)
        self.assertEqual(self.archives(), [])

    def test_a_live_session_is_refused(self):
        self.world["agents"] = [{"sessionId": SID, "status": "idle", "name": "deployer", "kind": "interactive"}]
        self.save_world()
        rc, out, err = run(["archive", SID])
        self.assertEqual(rc, 1)
        self.assertIn("live", err)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)
        self.assertEqual(self.archives(), [])

    def test_no_boundary_is_refused(self):
        other = self.transcript("22222222-2222-3333-4444-555555555555", [
            {"type": "custom-title", "customTitle": "short"},
            {"type": "user", "cwd": self.project},
        ])
        rc, out, err = run(["archive", "22222222-2222-3333-4444-555555555555"])
        self.assertEqual(rc, 1)
        self.assertIn("compact_boundary", err)
        with open(other, "rb") as f:
            self.assertIn(b"short", f.read())

    def test_a_transcript_already_starting_at_a_boundary_is_left_alone(self):
        sid = "33333333-2222-3333-4444-555555555555"
        p = self.transcript(sid, [boundary("2026-12-18T10:00:00.000Z", 2, self.project), {"type": "assistant"}])
        with open(p, "rb") as f:
            before = f.read()
        rc, out, err = run(["archive", sid])
        self.assertEqual(rc, 0, err)
        self.assertIn("already starts", out)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(self.archives(sid), [])

    def test_a_name_is_resolved_through_the_recipe(self):
        recipe._write({"name": "deployer", "session_id": SID, "cwd": self.project, "args": []})
        rc, out, err = run(["archive", "deployer"])
        self.assertEqual(rc, 0, err)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig[self.cut:])


class Trim(Base):
    def setUp(self):
        super().setUp()
        self.config({"transcript": {"archive_over_mb": 0.001}}, user=True)   # ~1 KB: the test prefix is bigger

    def test_trim_archives_a_prefix_over_the_threshold(self):
        arch = transcript.trim(SID, known_dead=True)
        self.assertTrue(arch and os.path.exists(arch), arch)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig[self.cut:])
        self.assertEqual(uncompress(arch), self.orig[:self.cut])

    def test_trim_skips_below_the_threshold(self):
        self.config({"transcript": {"archive_over_mb": 16}}, user=True)
        self.assertIsNone(transcript.trim(SID, known_dead=True))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)

    def test_trim_off_with_zero(self):
        self.config({"transcript": {"archive_over_mb": 0}}, user=True)
        self.assertIsNone(transcript.trim(SID, known_dead=True))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)

    def test_trim_does_not_archive_a_live_session(self):
        self.world["agents"] = [{"sessionId": SID, "status": "idle", "name": "deployer", "kind": "interactive"}]
        self.save_world()
        self.assertIsNone(transcript.trim(SID))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)

    def test_trim_says_the_plan_on_dry(self):
        plan = transcript.trim(SID, dry=True, known_dead=True)
        self.assertTrue(plan and plan.startswith("dry:"), plan)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)
        self.assertEqual(self.archives(), [])


class Ls(Base):
    def test_ls_shows_the_archive_and_its_json(self):
        rc, out, err = run(["ls"])
        self.assertEqual(rc, 0, err)
        self.assertIn("no archived", out)
        rc, out, err = run(["archive", SID])
        self.assertEqual(rc, 0, err)
        rc, out, err = run(["ls"])
        self.assertEqual(rc, 0, err)
        self.assertIn(SID, out)
        self.assertIn("deployer", out)
        self.assertIn("prefix-", out)
        rc, out, err = run(["ls", "--json"])
        rows = json.loads(out)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["sid"], rows[0]["title"], len(rows[0]["files"])), (SID, "deployer", 1))
        self.assertGreater(rows[0]["bytes"], 0)


class CodexRollout(Isolated):
    SID = "01a29240-fbb2-7dc1-b45a-c47407c84c82"

    def setUp(self):
        super().setUp()
        self.write(os.environ["AIA_CODEX_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s"]\n' % self.project)
        self.write(os.environ["AIA_CODEX_SESSIONS"], json.dumps({"cx-role": self.SID}))
        d = os.path.join(os.environ["AIA_CODEX_ROOT"], "2026", "12", "20")
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, "rollout-2026-12-20T10-00-00-%s.jsonl" % self.SID)
        self.rows = [
            {"type": "session_meta", "payload": {"session_id": self.SID}},
            {"type": "event_msg", "payload": {"type": "task_started"}},
            {"type": "response_item", "payload": {"type": "message", "text": "x"}},
            {"type": "compacted", "timestamp": "2026-12-20T14:57:58.978Z", "payload": {"message": ""}},
            {"type": "response_item", "payload": {"type": "message", "text": "tail"}},
        ]
        self.rewrite(self.rows)
        with open(self.path, "rb") as f:
            self.orig = f.read()

    def rewrite(self, rows):
        with open(self.path, "w") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def archives(self):
        d = os.path.join(self.tmp, "data", "transcripts", self.SID)
        return os.listdir(d) if os.path.isdir(d) else []

    def test_archive_refuses_to_cut_a_codex_rollout(self):
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, err = run(["archive", "cx-role"])
        self.assertEqual(rc, 1)
        self.assertIn("thread_history", err)
        self.assertIn("rollout_byte_offset", err)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)
        self.assertEqual(self.archives(), [])

    def test_dry_run_shows_the_codex_boundary_and_changes_nothing(self):
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, err = run(["archive", self.SID, "--dry"])
        self.assertEqual(rc, 0, err)
        self.assertIn("(dry)", out)
        self.assertIn("cut lines 1..3", out)
        self.assertIn("20261220T1457", out)
        self.assertIn("thread_history", out)
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)

    def test_a_live_codex_role_is_refused(self):
        with mock.patch.object(codex, "windows", return_value=[{"pane": "%1"}]):
            rc, out, err = run(["archive", "cx-role"])
        self.assertEqual(rc, 1)
        self.assertIn("live (codex)", err)

    def test_no_compacted_record_is_an_error(self):
        self.rewrite([{"type": "session_meta", "payload": {"session_id": self.SID}},
                      {"type": "response_item", "payload": {"type": "message",
                                                            "text": "mentions compacted and context_compacted"}}])
        with mock.patch.object(codex, "windows", return_value=[]):
            rc, out, err = run(["archive", self.SID])
        self.assertEqual(rc, 1)
        self.assertIn("no compacted record", err)

    def test_ls_shows_the_codex_role_name_as_the_title(self):
        d = os.path.join(self.tmp, "data", "transcripts", self.SID)
        os.makedirs(d)
        self.write(os.path.join(d, "prefix-x.jsonl.gz"), "x")
        rc, out, err = run(["ls"])
        self.assertEqual(rc, 0, err)
        self.assertIn("cx-role", out)

    def test_trim_is_claude_only(self):
        self.config({"transcript": {"archive_over_mb": 0.000001}}, user=True)
        self.assertIsNone(transcript.trim(self.SID, known_dead=True))
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), self.orig)
