# idle Specification

## Purpose
The prompt cache lives an hour after the last model call. Compaction is one turn over the whole context: cheap while the
cache is warm, several times dearer after it expired — and the first turn after idling rewrites it anyway. `aia idle`
compacts idle sessions a few minutes before their cache expires: it reminds the session to `/self-compact` (it moves its
state itself and may answer "not now: why"), or types `/compact` into its pane itself.

## Requirements

### Requirement: Mode per session, then per role, then remind
A session's mode SHALL be `off | remind | force`: a mark set by `aia idle set <name> <mode>` wins; else `idle-compact:`
in the role's frontmatter; else `remind`. `unset` removes the mark. `ls` shows each live session with mode and its source,
context %, and cache expiry.

#### Scenario: mark beats role
- **WHEN** role frontmatter says `idle-compact: off` and `idle set worker remind` was run
- **THEN** `worker` is treated as `remind`
Oracle: `agents-compact.test.sh` (5)

### Requirement: Only idle sessions in the compaction window
`aia idle once` SHALL act on a session only when all hold: idle (interactive — status `idle` (busy or waiting for a
person — never), background — state done); this answer was not handled before (once per answer); **and** one trigger
holds: the cache window — context ≥ `idle.pct` (70) % of the window (window: `idle.window` if set, else the budget the
session's process declares in its `CLAUDE_CODE_MAX_CONTEXT_TOKENS` (a wrapper running claude against another model — a
slot of a shared KV pool), else 1M for opus/fable models or when usage > 200k, else 200k), the last answer's cache is the 1-hour kind, expires within `idle.lead`
(600 s) and has not yet expired; **or** the token threshold, outside that window — the last answer's context ≥
`idle.compact_tokens` (100000 tokens; 0 — the threshold off; tokens counted as the prompt side of the last answer —
input + cache read + cache creation). A session at or over the threshold but outside the cache
window (a 5-minute cache, expiry far off, or already past) is acted on; inside the cache window the % rule alone
decides. A session with no transcript is invisible to the pass — and `ls` marks such a session's context with `?`.
The log gets the acted sessions and the busy ones that hit a trigger.

#### Scenario: early, small, expired — under the threshold
- **WHEN** a session is at 75 % with the cache ending in 30 min; another at 60 % ending in 5 min; another with a
  5-minute cache; another whose cache expired — and all are under `idle.compact_tokens` (or it is 0)
- **THEN** none is touched
ORACLE (agents-compact.test.sh 1, 2, 3, 4), over the threshold disabled

#### Scenario: big and idle acts regardless of the cache window
- **WHEN** a session's last answer carried 150k tokens, it is idle, and the cache is the 5-minute kind (or its 1-hour
  expiry is 30 min off, or it already passed), `idle.compact_tokens` is 100000
- **THEN** the session is reminded/forced per its mode, and the reminder names the token size, not the cache expiry
NEW

#### Scenario: the threshold boundary is the threshold
- **WHEN** at threshold exactly, and one token below it
- **THEN** the first acts, the second does not
NEW

#### Scenario: a session in a slot declares its window
- **WHEN** a session's process has `CLAUDE_CODE_MAX_CONTEXT_TOKENS=253952`, its last answer carried 130k tokens, its
  model is not the 1M kind, and `idle.window` is unset
- **THEN** its context reads 51 % of the slot, not 65 % of the 200k default, and `aia stats` measures it the same way
Test: `tests/test_idle.py` (SlotWindow)

#### Scenario: mark and role off still mean off
- **WHEN** a session over the threshold is marked `off` (or its role says `idle-compact: off`)
- **THEN** no trigger acts on it
NEW

### Requirement: remind reaches the session without a bridge
remind SHALL deliver "context N %, cache until HH:MM — do /self-compact at a step boundary" by: ai-most inbox if `aimost`
is installed; else an interactive session with an empty input line in a known pane — typed as a message; else a
background session — `claude --bg --resume <id> "<text>"`. Nowhere to deliver → logged, not retried this answer.

#### Scenario: no bridge, zellij
- **WHEN** `aimost` is absent and the idle session's pane has an empty input
- **THEN** the reminder is typed into the pane and Enter pressed
NEW

### Requirement: force types /compact and /wake-up
force SHALL, for an interactive session with an empty input, type `/compact <generic focus>` then `/wake-up <same
focus>` (see `compact`); no pane or busy input → falls back to remind. A background session has nothing to type into — force acts as remind.

#### Scenario: force for a background session
- **WHEN** a background session marked force is in the window
- **THEN** it gets a reminder, not a typed command
Oracle: `agents-compact.test.sh` (6, 7)

### Requirement: Runs on a timer
The package SHALL ship example units (systemd user timer, launchd plist) running `aia idle once` every 5 minutes;
nothing is installed without the user. `once` SHALL exit 0.

#### Scenario: dry run
- **WHEN** `aia idle once --dry-run`
- **THEN** the would-be actions are printed, nothing is typed or sent
ORACLE (8)

### Requirement: A token threshold pass answers an external timer
`aia idle check [--tokens <N>] [--dry-run]` SHALL make the same pass as `once` with the threshold from `--tokens`
(default `idle.compact_tokens`; 0 — the cache window alone), acting per mode. Its exit code SHALL be `10` when at
least one session was acted on (with `--dry-run`: would be), `0` when none was, `2` on a usage error (a bad or missing
`--tokens` value, an unknown argument) or when no threshold is configured and none was given. `once` and `check` SHALL
share the once-per-answer memory: on the same answer neither repeats what the other already did. A machine with its
own sweep of sessions SHALL need no second scheduler and no plugin timer of its own.

#### Scenario: the timer asks with its own threshold
- **WHEN** `aia idle check --tokens 200000` and an idle session carries 150k tokens outside the cache window
- **THEN** nothing acts, exit 0
NEW

#### Scenario: something crossed
- **WHEN** the next answer of that session carries 250k tokens
- **THEN** it is reminded per its mode, exit 10; running `check` again on the same answer exits 0 and acts not
NEW

#### Scenario: no threshold at all
- **WHEN** `idle.compact_tokens` is 0, no `--tokens` given
- **THEN** `check` explains and exits 2; `--tokens 0` alone makes the cache-window-only pass
NEW

#### Scenario: dry run answers without touching
- **WHEN** `aia idle check --dry-run` finds a session over the threshold
- **THEN** the would-be action prints, exit 10, nothing typed or sent, no state written
NEW
