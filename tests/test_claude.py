"""Transcript readers never hold a whole transcript in memory: `_lines` streams line by line and the session title is read
from the tail. (18.12: a long transcript is 250 MB; `aia up` loaded it whole to read its first `cwd` — 1.4 GB RSS — and the
panel service, whose 512 MB cgroup runs the command, was OOM-killed.)"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from aia import claude


class Transcript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, lines, raw_tail=""):
        p = os.path.join(self.tmp.name, "t.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            for r in lines:
                f.write(json.dumps(r) + "\n")
            f.write(raw_tail)
        return p

    def test_lines_streams_and_skips_broken_lines(self):
        p = self.write([{"n": 1}], raw_tail="not json\n" + json.dumps({"n": 2}) + "\n")
        self.assertEqual([r["n"] for r in claude._lines(p)], [1, 2])

    def test_lines_tail_starts_at_a_line_boundary(self):
        p = self.write([{"i": i} for i in range(100)])
        got = [r["i"] for r in claude._lines(p, tail=200)]
        self.assertEqual(got[-1], 99)
        self.assertLess(len(got), 100)

    def test_tail_lines_go_backwards_across_chunk_boundaries(self):
        p = self.write([{"i": i} for i in range(50)])
        raw = [json.dumps({"i": i}).encode() for i in range(50)]
        for ch in (1, 2, 3, 7, 64, 1 << 20):
            self.assertEqual(list(claude._tail_lines(p, ch)), list(reversed(raw)), ch)
        p2 = os.path.join(self.tmp.name, "u.jsonl")
        with open(p2, "wb") as f:
            f.write(b'{"a":1}\n{"a":2}')
        self.assertEqual(list(claude._tail_lines(p2, 3)), [b'{"a":2}', b'{"a":1}'])

    def test_title_is_the_last_custom_title_read_from_the_tail(self):
        p = self.write([{"type": "custom-title", "customTitle": "first"}]
                       + [{"type": "user", "text": "x" * 100} for _ in range(100)]
                       + [{"type": "custom-title", "customTitle": "second"}, {"type": "user"}])
        self.assertEqual(claude._title_of(p), "second")
        p2 = self.write([{"type": "user", "text": "no title"}], raw_tail="[1, 2]\n")
        self.assertEqual(claude._title_of(p2), "")


if __name__ == "__main__":
    unittest.main()
