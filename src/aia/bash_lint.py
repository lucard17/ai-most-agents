"""PreToolUse/Bash lint: a command that calls the panel's `/api/ask/answer` is refused (a session never answers for
the owner); a `${` inside a double-quoted string stops Claude Code with a permission prompt
("a variable in braces ... can't be checked before it runs"), which blocks an unattended session.
The hook refuses such a command up front with a hint, so the agent rewrites it instead of waiting for a person."""

import json
import re

HINT = ("`${` inside double quotes makes Claude Code stop and ask a person, which blocks an unattended session. "
        "Rewrite: put the text in single quotes, in a quoted heredoc \"$(cat <<'EOT' ... EOT)\", or in a file "
        "(\"$(cat file)\", --body-file); or escape the dollar as \\${. Use absolute paths with rm.")


ASK_HINT = ("A session does not answer a question to the owner: `/api/ask/answer` of the panel is for the owner's "
            "browser only (an answer from a session would be the owner's word, forged). Ask the owner and wait for the answer.")
_ASK_PATH = re.compile(r"/api/ask/answer")
_NET = re.compile(r"\b(curl|wget|http|https|xh|httpie|python[0-9.]*|node|deno|bun|nc|ncat|socat|perl|ruby|php|fetch|urllib|requests)\b", re.I)


def calls_panel_answer(cmd: str) -> bool:
    """A command that reaches the panel's answer endpoint: the path plus a network-capable tool or client library
    (curl, wget, python with urllib ...); a plain grep or cat of the path is not flagged."""
    return bool(_ASK_PATH.search(cmd) and _NET.search(cmd))


def has_brace_in_double_quotes(cmd: str) -> bool:
    """Approximation of the checker: single quotes and backslash escapes are skipped, the body of `$( ... )` is left to the shell."""
    q, i, n = None, 0, len(cmd)
    while i < n:
        c = cmd[i]
        if q is None:
            if c == "\\":
                i += 1
            elif c in "'\"":
                q = c
        elif q == "'":
            if c == "'":
                q = None
        else:
            if c == "\\":
                i += 1
            elif c == '"':
                q = None
            elif c == "$" and cmd[i + 1:i + 2] == "{":
                return True
            elif c == "$" and cmd[i + 1:i + 2] == "(":
                depth, i = 0, i + 1
                while i < n:
                    depth += cmd[i] == "("
                    depth -= cmd[i] == ")"
                    if depth == 0:
                        break
                    i += 1
        i += 1
    return False


def handle(data: dict) -> None:
    """Print the deny decision for a Bash command with `${` in double quotes, stay silent otherwise."""
    try:
        if data.get("tool_name") != "Bash":
            return
        ti = data.get("tool_input")
        command = ti.get("command") if isinstance(ti, dict) else None
        if not isinstance(command, str):
            return
        why = ASK_HINT if calls_panel_answer(command) else HINT if has_brace_in_double_quotes(command) else ""
        if why:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": why}}))
    except Exception:  # silence over anything: a lint never fails the session
        pass
