# compact — delta: compact-wake-focus

## MODIFIED Requirements

### Requirement: /wake-up follows /compact
Without `--no-wake`, after `/compact` and Enter the adapter SHALL wait `compact.wake_delay` (2 s, so the two do not glue
into one line) and type `/wake-up <focus>` the same way — the focus of this request, so the waking brief does not live
only in the summary; Claude Code queues the line after the compaction. The focus of the last request that named a
titled session SHALL also be kept in `<state>/compact/last-focus.json` (`at`, `sid`, `title`, `focus`, written atomically
next to the log); failing to keep it MUST NOT fail the request.

#### Scenario: default request
- **WHEN** a request without `--no-wake` is executed
- **THEN** the pane receives `/compact <focus>`⏎, then `/wake-up <focus>`⏎
MODIFIED

#### Scenario: the focus survives as a file
- **WHEN** a request is accepted (interactive or background)
- **THEN** `compact/last-focus.json` holds that focus and the session id, and outlives the consumed request file
NEW

#### Scenario: where nothing can type, both lines are handed over
- **WHEN** a request exits with code 3 without `--no-wake`
- **THEN** stdout ends with `/compact <focus>` and, on the next line, `/wake-up <focus>`
MODIFIED

### Requirement: A background session is compacted by resume
For a background session the request SHALL record its working directory and name. Execution: wait until it is idle,
`claude stop`, `claude --bg --resume <id> -n <name> "/compact <focus>"` (with the session's context thresholds, see
`context`), wait for a new `compact_boundary` in the new id's transcript (the transcript is a copy, old boundaries are
already in it), then resume again with `/wake-up <focus>`. The pin moves to the new id (see `home`).

#### Scenario: worker at 70 % context
- **WHEN** a background worker files a request
- **THEN** after its turn it is resumed with `/compact …`, a boundary appears, then it is resumed with `/wake-up <focus>`
MODIFIED
