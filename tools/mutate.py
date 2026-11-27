#!/usr/bin/env python3
"""Mutation check: each mutation breaks one guard; the tests MUST fail with it.

  tools/mutate.py <mutations.json> [-p <test file pattern>]

JSON: [{"file": "src/...", "old": "...", "new": "...", "why": "..."}]. The suite is first run unmutated and must be green —
otherwise every mutation would look killed. Exit 1 if the baseline is red, a pattern is not unique, or a mutation lives."""
import json, os, subprocess, sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[1:]
pattern = "test*.py"
if "-p" in args:
    i = args.index("-p"); pattern = args[i + 1]; args = args[:i] + args[i + 2:]
muts = json.load(open(args[0]))


def suite():
    return subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "tests", "-p", pattern],
                          cwd=root, capture_output=True, text=True, timeout=900)


base = suite()
if base.returncode != 0:
    print("baseline is red (%s) — fix the tests first:\n%s" % (pattern, base.stderr[-2000:]))
    sys.exit(1)
bad = 0
for m in muts:
    path = os.path.join(root, m["file"])
    src = open(path).read()
    if src.count(m["old"]) != 1:
        print("BAD  %s: pattern found %d times" % (m["why"], src.count(m["old"])))
        bad += 1
        continue
    open(path, "w").write(src.replace(m["old"], m["new"]))
    try:
        r = suite()
    finally:
        open(path, "w").write(src)
    killed = r.returncode != 0
    bad += not killed
    print("%s %s" % ("KILL" if killed else "LIVE", m["why"]))
sys.exit(1 if bad else 0)
