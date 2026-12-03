# Proposal: frictionless `rm` inside the session's own home (hygiene hook)

## Why

The maintainer's hygiene rule (03.12): whatever becomes unneeded is deleted, in the same session it became
unneeded. A session's own folders are its work home and its `/tmp` scratch — the plugin already knows exactly which
folder is whose, because `aia home show` resolves it. Yet deleting inside one's own home still goes through the
general permission flow like any other shell command: the agent hedges, asks, and scratch files outlive their
session. The knowledge that "this path is this session's own home" should remove the friction, not add a ceremony.

## What changes

- **A new `PreToolUse` hook (matcher `Bash`)** answers `allow` when the command is a plain `rm` (any flags) whose
  every target resolves — `realpath`, no `..`, no command substitution, no chaining (`;`, `&&`, `|`), no globs
  escaping the home — inside the session's resolved home (the same chain `aia home show` uses: launcher pin env,
  the pin file by session id, the default `.work/<title>/`) or inside a temporary scratch path carrying the
  session's own id.
- **Silence everywhere else:** the hook never denies and never deletes — outside the own folders it prints nothing
  and the ordinary permission flow decides. A hook that cannot resolve a home is silent.

Out of scope: deletion by the hook itself; other destructive commands (`mv`, `truncate`, `git clean`); the
maintainer's janitor role and its trash — a different owner, a different tool.
