#!/usr/bin/env python3
"""Mutation check: each mutation breaks one guard; the tests MUST fail with it.

  tools/mutate.py <mutations.json> [-p <test file pattern>]

JSON: [{"file": "src/...", "old": "...", "new": "...", "why": "..."}]. The suite is first run unmutated and must be green —
otherwise every mutation would look killed. Exit 1 if the baseline is red, a pattern is not unique, or a mutation lives.

Mutations are applied to a COPY of src/, tests/, tools/ and the version files in a temp dir, never to the checkout: live sessions may run `bin/aia`
from this checkout (2026-11-28: a restart ran on a mutated restart.py while this tool was running in place)."""
import atexit, json, os, shutil, subprocess, sys, tempfile

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
root = tempfile.mkdtemp(prefix="aia-mutate-")
atexit.register(shutil.rmtree, root, True)
# test_version reads the release files from the repo root — the copy must carry them, or the baseline is red
for d in ("src", "tests", "tools", ".claude-plugin"):
    shutil.copytree(os.path.join(repo, d), os.path.join(root, d), ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy2(os.path.join(repo, "pyproject.toml"), os.path.join(root, "pyproject.toml"))
args = sys.argv[1:]
pattern = "test*.py"
if "-p" in args:
    i = args.index("-p"); pattern = args[i + 1]; args = args[:i] + args[i + 2:]
# a comma separates several discover patterns: the guards of one list may live in several feature's test files
patterns = pattern.split(",")
muts = json.load(open(os.path.join(repo, args[0]) if not os.path.isabs(args[0]) and not os.path.exists(args[0])
                      else args[0]))


def suite():
    env = dict(os.environ, PYTHONPATH=os.path.join(root, "src"), PYTHONDONTWRITEBYTECODE="1")
    r = None
    for pat in patterns:   # the first pattern that is red answers; the rest would only add the same verdict
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "tests", "-p", pat],
                           cwd=root, env=env, capture_output=True, text=True, timeout=900)
        if r.returncode != 0:
            return r
    return r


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
