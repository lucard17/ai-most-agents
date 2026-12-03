# Tasks

Red — each guard first (a test that fails on the old behavior), then the change; commit per group.

- [ ] 1. Tests first: `tests/test_rm_home.py` on the `Isolated` helper — a plain `rm` (any flags) of a file inside
      the pinned home prints `permissionDecision: "allow"`; a glob inside the home allows; a scratch path
      containing the session id allows; a path outside both is silent; `..` escapes, `$(…)`, backticks, `;`,
      `&&`, `|`, and non-`rm` commands are silent; an unresolvable home (no pin, no default) is silent; a pin
      passed via the launcher env allows.
- [ ] 2. `src/aia/rm_home.py` + a `rm-home` subcommand in the hook dispatcher (`src/aia/hooks.py`) + a
      `PreToolUse` matcher `Bash` entry in `hooks/hooks.json`; resolution reuses the `home` module (pin env →
      pin file → default); `realpath` containment checks, no path rewriting; any error stays silent (exit 0,
      no output).

Verify: `python3 -m unittest discover -s tests -t tests` green; `grep -q "rm-home" hooks/hooks.json`; feeding a
hook stdin JSON through `bin/aia-hook rm-home` prints the allow JSON for an in-home path and nothing otherwise.
