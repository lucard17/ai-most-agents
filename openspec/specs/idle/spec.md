# idle Specification

## Purpose
The prompt cache lives an hour after the last model call. Compaction is one turn over the whole context: cheap while the
cache is warm, several times dearer after it expired — and the first turn after idling rewrites it anyway. `aisess idle`
compacts idle sessions a few minutes before their cache expires: it reminds the session to `/self-compact` (it moves its
state itself and may answer "not now: why"), or types `/compact` into its pane itself.

## Requirements

### Requirement: Mode per session, then per role, then remind
A session's mode SHALL be `off | remind | force`: a mark set by `aisess idle set <name> <mode>` wins; else `idle-compact:`
in the role's frontmatter; else `remind`. `unset` removes the mark. `ls` shows each live session with mode and its source,
context %, and cache expiry.

#### Scenario: mark beats role
- **WHEN** role frontmatter says `idle-compact: off` and `idle set worker remind` was run
- **THEN** `worker` is treated as `remind`
Oracle: `agents-compact.test.sh` (5)

### Requirement: Only idle sessions in the compaction window
`aisess idle once` SHALL act on a session only when all hold: interactive — status `idle` (busy or waiting for a person —
never), background — state done; context ≥ `idle.pct` (70) % of the window (window: 1M for opus/fable models or when usage
> 200k, else 200k, override `idle.window`); the last answer's cache is the 1-hour kind, expires within `idle.lead` (600 s)
and has not yet expired. Once per answer (state: name → answer time). The log gets only sessions in the window.

#### Scenario: early, small, expired
- **WHEN** a session is at 75 % with the cache ending in 30 min; another at 60 % ending in 5 min; another whose cache expired
- **THEN** none is touched
Oracle: `agents-compact.test.sh` (1, 2, 3, 4)

### Requirement: remind reaches the session without a bridge
remind SHALL deliver "context N %, cache until HH:MM — do /self-compact at a step boundary" by: ai-most inbox if `aimost`
is installed; else an interactive session with an empty input line in a known pane — typed as a message; else a
background session — `claude --bg --resume <id> "<text>"`. Nowhere to deliver → logged, not retried this answer.

#### Scenario: no bridge, zellij
- **WHEN** `aimost` is absent and the idle session's pane has an empty input
- **THEN** the reminder is typed into the pane and Enter pressed
NEW

### Requirement: force types /compact and /wake-up
force SHALL, for an interactive session with an empty input, type `/compact <generic focus>` then `/wake-up` (see
`compact`); no pane or busy input → falls back to remind. A background session has nothing to type into — force acts as remind.

#### Scenario: force for a background session
- **WHEN** a background session marked force is in the window
- **THEN** it gets a reminder, not a typed command
Oracle: `agents-compact.test.sh` (6, 7)

### Requirement: Runs on a timer
The package SHALL ship example units (systemd user timer, launchd plist) running `aisess idle once` every 5 minutes;
nothing is installed without the user.

#### Scenario: dry run
- **WHEN** `aisess idle once --dry-run`
- **THEN** the would-be actions are printed, nothing is typed or sent
Oracle: `agents-compact.test.sh` (8)
