#!/usr/bin/env python3
"""A stand-in for `aimost` in test_ask_answer.sh: `ask ls|show` reports the session's latest question dialog as answered
in chat with the answer of /tmp/answer.json (absent: still open). The spec is built by the image's own bridge
(`mirror.dialog_spec`), so it has the real shape. With /tmp/real-aimost present every call goes to the real bridge."""
import datetime
import glob
import json
import os
import sys

if os.path.exists("/tmp/real-aimost"):
    os.execv("/opt/aimost/bin/aimost", ["aimost"] + sys.argv[1:])
if sys.argv[1:3] not in (["ask", "ls"], ["ask", "show"]):
    sys.exit(0)
sys.path.insert(0, "/opt/aimost/src")
from aimost import mirror  # noqa: E402

uses = []
for path in glob.glob("/home/agent/.claude/projects/*/*.jsonl"):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if '"tool_use"' in line and "AskUserQuestion" in line:
                d = json.loads(line)
                content = (d.get("message") or {}).get("content")
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                        uses.append((d["timestamp"], b["id"], b["input"], d["sessionId"]))
rows = []
if uses:
    stamp, tool, tool_input, sid = max(uses, key=lambda u: u[0])
    rec = {"q": "ask-" + tool, "tool": tool, "session": sid, "asked": "terminal", "state": "open",
           "at": int(datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1000),
           "spec": mirror.dialog_spec(tool_input)}
    try:
        with open("/tmp/answer.json", encoding="utf-8") as f:
            rec.update(state="answered", where="chat", answer=json.load(f))
    except OSError:
        pass
    rows.append(rec)
if sys.argv[2] == "ls":
    print(json.dumps({"questions": rows}))
else:
    print(json.dumps(next((r for r in rows if r["q"] == sys.argv[3]), {})))
