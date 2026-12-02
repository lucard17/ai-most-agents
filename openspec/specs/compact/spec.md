# compact Specification

## Purpose
`/compact` is a user command: a session cannot run it itself, and `/clear` would give it a new id (losing alarms,
background tasks and its address). `aia compact` lets a session compact itself in the same process: it first moves its
state into files (`/pre-compact`, the home's `context.md`), then files a **request**; when the turn ends, a Stop hook
makes the terminal adapter type `/compact <focus>` into the session's own pane, followed by `/wake-up`. A background
session has no pane: it is stopped after the turn and resumed with `/compact <focus>` as its first prompt.

Terms: **request** — `<state>/compact/<session_id>.json` (state dir: `$XDG_RUNTIME_DIR/ai-most-agents`, else
`~/.local/state/ai-most-agents`, mode 0700); **focus** — one line, pointers not a retelling; **adapter** — D4 of
`docs/decisions.md` (zellij, tmux).

## Requirements

### Requirement: A request is accepted only with a fresh context.md
`aia compact request [--no-wake] "<focus>"` SHALL refuse with code 4 when the session has a pinned home and its
`context.md` is missing or older than `compact.context_max_age` (900 s); no pinned home — no check. Newlines and tabs in
the focus become single spaces; an empty focus is code 2.

#### Scenario: stale context.md
- **WHEN** the pinned home's `context.md` was last written 20 minutes ago
- **THEN** the request is refused with code 4 and "rewrite context.md in place (/pre-compact) and repeat"; no request file
Oracle: `self-compact.test.sh` (context.md)

### Requirement: Where nothing can type, the session gets a line to paste
When the session is not in a supported multiplexer, has no name, or its pane cannot be identified unambiguously, the
request SHALL exit with code 3 and print `/compact <focus>` on a line of its own (and, without `--no-wake`,
`/wake-up <focus>` on the next line); no request file is written.

#### Scenario: plain terminal
- **WHEN** a session outside zellij and tmux files a request
- **THEN** exit code 3, stdout ends with `/compact <focus>`
Oracle: `self-compact-stop.test.sh` (7)

### Requirement: The request records which pane and which process
For an interactive session the request SHALL record the adapter, the multiplexer session, the pane, the session name,
the pane title seen, and the Claude process (pid + start time). The pane is found by the pair "pane id + pane title names
this session"; a stale multiplexer session name in the environment MUST NOT be trusted on its own.

#### Scenario: renamed zellij session
- **WHEN** `ZELLIJ_SESSION_NAME` names a session that no longer exists, and pane 11 titled with the session name lives in another one
- **THEN** the request names that other session
Oracle: `self-compact-stop.test.sh` (1, 6)

### Requirement: One request, one run, at the end of this turn
The Stop hook SHALL act only on the request of its own session id, exactly once (a second Stop does nothing), and only if
the request is younger than `compact.ttl` (900 s) — an older one is moved aside unexecuted. The hook MUST return within
milliseconds: typing happens in a detached child after `compact.delay` (3 s). Stop of a session without a request does nothing.

#### Scenario: second Stop
- **WHEN** the Stop hook fires twice for the same session
- **THEN** `/compact` is typed once
Oracle: `self-compact-stop.test.sh` (2, 3, 4, 8)

### Requirement: Never type into the wrong pane or over a person's text
Before typing, the pane SHALL be checked again: the same Claude process (pid + start) still runs in it, or, if process
data is unavailable, the title still names the session. The input line MUST be empty (read from the pane screen: the line
between the last two `────` rules, after `❯`); a non-empty input is retried `compact.busy_tries` times, then given up and logged.
No input frame on screen — not typed (typing blind is forbidden). Text is typed in chunks (64 chars, 30 ms apart).

#### Scenario: pane id reused
- **WHEN** between request and typing the pane was closed and its id reused by another program
- **THEN** nothing is typed and the log says the pane is no longer the same
Oracle: `self-compact-stop.test.sh` (5), `self-compact.test.sh`

#### Scenario: a person is typing
- **WHEN** the input line holds "please also che"
- **THEN** after the retries nothing is typed; log "input busy"
Oracle: `self-compact.test.sh`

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
