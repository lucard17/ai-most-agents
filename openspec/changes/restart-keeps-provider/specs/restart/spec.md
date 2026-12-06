## ADDED Requirements

### Requirement: A return repeats the provider of the live process
The command that brings a session back (restart, background resume, the recipe written at SessionStart) SHALL start
with: the recipe's `launcher` if the person set it; else the process's `AIA_LAUNCHER`; else plain `claude` when the
process has no `ANTHROPIC_BASE_URL`. Otherwise the return SHALL be refused with the names of the provider variables and
the fix (`aia recipe set <name> launcher <program>`). The role's `launch:` MUST NOT be used for a return.

#### Scenario: a role on the subscription
- **WHEN** role role-a has `launch: wrapper-x …` and its process is `claude --agent role-a --model sonnet` with
  no `AIA_LAUNCHER` and no `ANTHROPIC_BASE_URL`
- **THEN** the return command is `claude --agent role-a --model sonnet … --resume <id>`

#### Scenario: a wrapper that says its name
- **WHEN** the process has `AIA_LAUNCHER=wrapper-go`
- **THEN** the return command starts with `wrapper-go`

#### Scenario: an unnamed provider
- **WHEN** the process has `ANTHROPIC_BASE_URL` set and no `AIA_LAUNCHER`, and the recipe has no person's `launcher`
- **THEN** the restart is refused, naming `ANTHROPIC_BASE_URL` (not its value) and `aia recipe set … launcher`

### Requirement: One warning when the role and the process disagree
At SessionStart, when the role's `launch:` program differs from the process's program (`AIA_LAUNCHER` or plain claude)
and the recipe has no person's `launcher`, the hook SHALL add one context line, once per session id, naming both and the
command that records the person's answer.

#### Scenario: once
- **WHEN** role-a starts as plain claude twice in one session (resume, compaction)
- **THEN** the line appears on the first SessionStart only

## MODIFIED Requirements

### Requirement: A named session has a return recipe
The recipe's editable fields SHALL be `cwd`, `agent` and `launcher` (`claude` — plain claude; a program not on PATH is
refused). A field the person set is kept in `user_set` and wins over the live process on every return.
