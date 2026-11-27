#!/usr/bin/env python3
"""Mutation check: each mutation breaks one guard; the test suite MUST fail with it. Usage: tools/mutate.py <file.json>
JSON: [{"file": "src/...", "old": "...", "new": "...", "why": "..."}]. Exit 1 if any mutation survives."""
import json, subprocess, sys, os
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
muts = json.load(open(sys.argv[1]))
survived = 0
for m in muts:
    path = os.path.join(root, m["file"]); src = open(path).read()
    if src.count(m["old"]) != 1:
        print("BAD  %s: pattern found %d times" % (m["why"], src.count(m["old"]))); survived += 1; continue
    open(path, "w").write(src.replace(m["old"], m["new"]))
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "tests"], cwd=root,
                           capture_output=True, text=True, timeout=600)
    finally:
        open(path, "w").write(src)
    ok = r.returncode != 0
    survived += not ok
    print("%s %s" % ("KILL" if ok else "LIVE", m["why"]))
sys.exit(1 if survived else 0)
