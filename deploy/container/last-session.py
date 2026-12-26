#!/usr/bin/env python3
"""last-session.py <role> <workdir> [<claude config dir>] - the id of the role's most recent conversation started in <workdir>
(an empty line: none). Used by agent-session.sh, so that a restarted container goes on with the same conversation."""
import glob
import os
import sys

sys.path.insert(0, os.environ.get("AIA_SRC", "/opt/aia/src"))
from aia import claude, tab  # noqa: E402


def last(role, wd, config_dir=None):
    files = glob.glob(os.path.join(tab.project_dir(wd, config_dir), "*.jsonl"))
    for path in sorted(files, key=os.path.getmtime, reverse=True):
        sid = os.path.basename(path)[:-len(".jsonl")]
        if claude.UUID.match(sid) and tab._title(path) == role:
            return sid
    return ""


if __name__ == "__main__":
    print(last(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else None))
