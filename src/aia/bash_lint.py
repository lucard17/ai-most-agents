"""PreToolUse/Bash lint: a `${` inside a double-quoted string stops Claude Code with a permission prompt
("a variable in braces ... can't be checked before it runs"), which blocks an unattended session.
The hook refuses such a command up front with a hint, so the agent rewrites it instead of waiting for a person."""

import json

HINT = ("`${` inside double quotes makes Claude Code stop and ask a person, which blocks an unattended session. "
        "Rewrite: put the text in single quotes, in a quoted heredoc \"$(cat <<'EOT' ... EOT)\", or in a file "
        "(\"$(cat file)\", --body-file); or escape the dollar as \\${. Use absolute paths with rm.")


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
        if isinstance(command, str) and has_brace_in_double_quotes(command):
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                     "permissionDecisionReason": HINT}}))
    except Exception:  # silence over anything: a lint never fails the session
        pass
