#!/usr/bin/env python3
"""Which mutation lists a change touches — so a pull request pays only for what it changed.

  tools/mutation_select.py [--files <f> ...] [--base <ref>]

Prints the selected lists with their test patterns, one `list<TAB>pattern` per line (what `mutate.py <list> -p
<pattern>` takes); warnings for what no list guards go to stdout as `::warning::` lines — the caller keeps them in
the log and filters data lines by the `tools/` prefix. Exit 0 in every case: selecting nothing is an answer, not
an error. A list whose guards broke outside the selected lists is found by the nightly full run
(.github/workflows/mutation-nightly.yml), not here.

Selection rules (openspec change ci-mutation-on-diff):
- a list is selected when the change names one of its sources (read from the list's own `file` fields — nothing to
  keep in step), names a test file its pattern matches, or names the list file itself;
- the mutation tool's own files and the workflows affect every list — running all of them is the never-finishing
  wall again, so the change runs the smallest list as a smoke of the tool and leaves the rest to the nightly;
- a changed source no list names is reported, not failed — it says the source is unguarded, not that this change is wrong.
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import json
import os
import subprocess
import sys

tools_dir = os.path.dirname(os.path.abspath(__file__))
TOOL_FILES = {"tools/mutate.py", "tools/mutation_select.py", "tools/mutation-tests.json", "tests/helpers.py"}


def load_lists(tools=None):
    out = {}
    for p in sorted(glob.glob(os.path.join(tools or tools_dir, "mutations-*.json"))):
        with open(p, encoding="utf-8") as f:
            out[os.path.basename(p)] = json.load(f)
    return out


def load_map(tools=None):
    with open(os.path.join(tools or tools_dir, "mutation-tests.json"), encoding="utf-8") as f:
        return json.load(f)


def sources_index(lists):
    index = {}
    for name, muts in lists.items():
        for e in muts:
            index.setdefault(e["file"], set()).add(name)
    return index


def smoke(lists):
    return min(sorted(lists), key=lambda n: len(lists[n]))


def select(changed, lists, patterns):
    """[(path, pattern)] selected and [str] warnings — changed are repository paths."""
    index = sources_index(lists)
    changed = list(changed)
    if any(f in TOOL_FILES or f.startswith(".github/") for f in changed):
        n = smoke(lists)
        return [("tools/" + n, patterns.get(n, "test*.py"))], []
    sel, warns = set(), []
    for f in changed:
        if f in index:
            sel |= index[f]
        elif f.startswith("src/"):
            warns.append("::warning::%s is named by no mutation list" % f)
        if os.path.basename(f) in lists:
            sel.add(os.path.basename(f))
        if f.startswith("tests/"):
            for name, pat in patterns.items():
                if any(fnmatch.fnmatch(os.path.basename(f), x) for x in pat.split(",")):  # a pattern may be a comma list
                    sel.add(name)
    out = []
    for name in sorted(sel):
        pat = patterns.get(name)
        if pat is None:
            warns.append("::warning::%s has no pattern in mutation-tests.json — running the full suite over it" % name)
            pat = "test*.py"
        out.append(("tools/" + name, pat))
    return out, warns


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mutation_select.py", description=__doc__.splitlines()[0])
    ap.add_argument("--files", nargs="*", metavar="F", help="changed files; default: the uncommitted diff")
    ap.add_argument("--base", metavar="REF", help="diff against REF with git when --files is absent")
    a = ap.parse_args(argv)
    changed = a.files
    if changed is None:
        cmd = ["git", "diff", "--name-only", a.base] if a.base else ["git", "diff", "--name-only", "HEAD"]
        changed = subprocess.run(cmd, capture_output=True, text=True, cwd=os.path.dirname(tools_dir)).stdout.split()
    got, warns = select(changed, load_lists(), load_map())
    for w in warns:
        print(w)
    for path, pat in got:
        print("%s\t%s" % (path, pat))
    return 0


if __name__ == "__main__":
    sys.exit(main())
