# Change: the launcher can name the home of a new session

## Why

A role recipe pins its own default home (the session's first act is `/session-config pin <default>`), but a launcher
that raises a session already knows where that session's work lives — a lead starting a worker for one task, a keeper
restarting a role under a folder it chose. Today it says nothing: the new session opens unpinned, prints the pin hint,
and the launcher answers the hint in a second round trip. Requested by the maintainer's harness session (30.11): open
a tab whose home is known from the first line.

## What changes

- `aia tab open <role> [--home <dir>]` and `aia tab bg <role> [--home <dir>] "<prompt>"` — the dir is created at once
  (an uncreatable dir is refused with code 2, before any tab or session is started), and the value rides to the started
  session as the environment variable `AIA_HOME_PIN` (the tab's command prefix; for `bg` — the child environment).
- The SessionStart hook: when the session has **no** pin and `AIA_HOME_PIN` is set, the hook pins that dir (the usual
  rules: created if missing, `.work` ignores itself) and announces it as the launcher's pin. With an existing pin the
  variable is ignored — the pin of a resumed session is never overwritten. If the dir cannot be created (the variable
  was set by hand and the path died since), the hook stays with the no-pin hint and fails nothing.
- Without `--home` nothing changes: a session starts unpinned and pins its own home (or not).

## Out of scope

- Per-role config for a home (the recipe already pins its default; this is the launcher's one-shot say).
- Moving a pin when a session is renamed (`home rebind` as it is).
- `attach` — it joins an existing session, whose pin already exists.

## Impact

- Spec `home`: added requirement "The launcher can name the home of a new session"; spec `tab`: "The launch is the
  project's" (delta).
- Code: `src/aia/tab.py` (`--home` in `open`/`bg`, `_home_note`), `src/aia/claude.py` (`run(env_add=…)`),
  `src/aia/hooks.py` (`session_start`), `tests/helpers.py` (`AIA_HOME_PIN` is dropped for tests); seven mutation
  lines (six tab, one home).
