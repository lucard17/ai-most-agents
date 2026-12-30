"""PreToolUse/Bash lint: a command that calls the panel's `/api/ask/answer` is refused (a session never answers for
the owner); a `${` inside a double-quoted string stops Claude Code with a permission prompt
("a variable in braces ... can't be checked before it runs"), which blocks an unattended session; a backtick inside
double quotes runs the text between the backticks as a command in bash — prose with `` `yes` `` in it hung a session
for 17 minutes with an endless command substitution. The hook refuses such a command up front with a hint, so the agent
rewrites it instead of waiting for a person."""

import json
import re

HINT = ("`${` inside double quotes makes Claude Code stop and ask a person, which blocks an unattended session. "
        "Rewrite: put the text in single quotes, in a quoted heredoc \"$(cat <<'EOT' ... EOT)\", or in a file "
        "(\"$(cat file)\", --body-file); or escape the dollar as \\${. Use absolute paths with rm.")

BACKTICK_HINT = ("`…` inside double quotes runs the text between the backticks as a command in the shell — a message "
                 "with `yes` in it hangs a session with an endless command substitution. Rewrite: put the text in "
                 "single quotes, in a quoted heredoc \"$(cat <<'EOT' ... EOT)\", or in a file (\"$(cat file)\", "
                 "--body-file); or escape each backtick as \\` (or use $( … ) for a real command).")

ASK_HINT = ("A session does not answer a question to the owner: `/api/ask/answer` of the panel is for the owner's "
            "browser only (an answer from a session would be the owner's word, forged). Ask the owner and wait for the answer.")
_ASK_PATH = re.compile(r"/api/ask/answer")
_NET = re.compile(r"\b(curl|wget|http|https|xh|httpie|python[0-9.]*|node|deno|bun|nc|ncat|socat|perl|ruby|php|fetch|urllib|requests)\b", re.I)
_HEREDOC = re.compile(r"<<(-?)\s*(?:'([^']+)'|\"([^\"]+)\"|\\([A-Za-z_][A-Za-z0-9_]*))")


def _without_quoted_heredocs(cmd: str) -> str:
    """The command with the bodies of QUOTED heredocs (`<<'EOT'`, `<<"EOT"`, `<<\\EOT`, `<<-`) removed: bash takes them
    literally, so `${` and backticks inside are not expanded. An unquoted `<<EOT` body is kept — bash expands it. A
    `<<` with no closing delimiter line is not a heredoc (nothing is removed)."""
    res, i, n = [], 0, len(cmd)
    while i < n:
        m = _HEREDOC.search(cmd, i)
        if not m:
            res.append(cmd[i:])
            break
        nl = cmd.find("\n", m.end())
        end = None
        if nl >= 0:
            strip_tabs, delim = m.group(1) == "-", m.group(2) or m.group(3) or m.group(4)
            j = nl + 1
            while j < n:
                e = cmd.find("\n", j)
                line = cmd[j:] if e < 0 else cmd[j:e]
                if (line.lstrip("\t") if strip_tabs else line) == delim:
                    end = n if e < 0 else e + 1
                    break
                if e < 0:
                    break
                j = e + 1
        if end is None:  # not a heredoc: keep the text and go on after `<<`
            res.append(cmd[i:m.end()])
            i = m.end()
            continue
        res.append(cmd[i:nl + 1])
        res.append(" ")
        i = end
    return "".join(res)


def calls_panel_answer(cmd: str) -> bool:
    """A command that reaches the panel's answer endpoint: the path plus a network-capable tool or client library
    (curl, wget, python with urllib ...); a plain grep or cat of the path is not flagged."""
    return bool(_ASK_PATH.search(cmd) and _NET.search(cmd))


def has_brace_in_double_quotes(cmd: str) -> bool:
    """Approximation of the checker: single quotes, backslash escapes and the bodies of quoted heredocs are skipped,
    the body of `$( ... )` is left to the shell."""
    cmd = _without_quoted_heredocs(cmd)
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


def has_backtick_in_double_quotes(cmd: str) -> bool:
    """A backtick inside a double-quoted string: bash runs the text between backticks as a command. Single quotes,
    backslash escapes, the bodies of quoted heredocs and the body of `$( ... )` are not flagged."""
    cmd = _without_quoted_heredocs(cmd)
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
            elif c == "`":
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
    """Print the deny decision for a Bash command with `${` or a backtick in double quotes, stay silent otherwise."""
    try:
        if data.get("tool_name") != "Bash":
            return
        ti = data.get("tool_input")
        command = ti.get("command") if isinstance(ti, dict) else None
        if not isinstance(command, str):
            return
        if calls_panel_answer(command):
            why = ASK_HINT
        elif has_brace_in_double_quotes(command):
            why = HINT
        elif has_backtick_in_double_quotes(command):
            why = BACKTICK_HINT
        else:
            why = ""
        if why:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": why}}))
    except Exception:  # silence over anything: a lint never fails the session
        pass
