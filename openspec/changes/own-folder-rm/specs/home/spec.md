# home — delta: own-folder-rm

## ADDED Requirements

### Requirement: Deleting inside the own home is frictionless
The plugin SHALL answer a `PreToolUse` permission event for a `Bash` command with `allow` when and only when the
command is a plain `rm` (any flags) whose every target resolves — `realpath`, no `..` element, no command
substitution, no chaining (`;`, `&&`, `|`) — strictly inside the session's own folders: the home resolved by the
same chain `aia home show` uses (launcher pin, pin file by session id, the default `.work/<title>/`) or a
temporary path carrying that session's own id. The hook SHALL never deny, SHALL never delete anything itself, and
SHALL stay silent (printing nothing, exiting 0) on every other command, on every outside path, and whenever the
home cannot be resolved.
