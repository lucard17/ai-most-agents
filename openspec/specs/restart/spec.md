# restart Specification

## Purpose
New hooks, settings and plugins are read by a session at start. `aia restart` restarts sessions one by one, gently:
the SAME session with its conversation (`--resume`), only while idle, and only after it agreed.

## Requirements

### Requirement: Ask first, only an idle session
`aia restart ask <name>` SHALL refuse (code 1) for a busy or waiting session; for an idle one it delivers (the same
channels as `idle` remind) the question "may I restart you now? do you need /self-compact first? answer with
`aia restart answer yes|no "<why>"`". The answer is stored in the plugin state with its time; `ls` shows it.

#### Scenario: session declines
- **WHEN** the session runs `aia restart answer no "mid-migration"`
- **THEN** `restart ls` shows `no: mid-migration`, and `run` without `--force` refuses
NEW (answer channel); Oracle: `agents-restart.test.sh` (ask)

### Requirement: Idle again at the moment of run
`run <name>` SHALL check idle again (the session may have started work since `ask`) and refuse with code 1 if not.

#### Scenario: started working in between
- **WHEN** after `ask` the session became busy
- **THEN** `run` refuses, nothing is typed
Oracle: `agents-restart.test.sh`

### Requirement: Background — stop and resume
For a background session `run` SHALL `claude stop` it and start it again via `tab bg --name <name> --resume <id>`; the pin
moves to the new id.

#### Scenario: background
- **WHEN** `run worker-1` for an idle background session
- **THEN** stop, then bg resume, the new id is logged with the pin
Oracle: `agents-restart.test.sh`

### Requirement: Interactive — /exit and the same launch back
For an interactive session in a known pane `run` SHALL type `/exit` into the empty input, wait for the process to exit
(`restart.exit_timeout`, 30 s; a "stop background tasks?" dialog is confirmed and the session is told afterwards to set up
its alarms again), then type the return command: `claude` (not the binary path, so the shell's own wrapper applies) + the
original launch arguments from `/proc/<pid>/cmdline` without `--resume/-r`, `--continue/-c`, `--session-id` and the
trailing prompt, + `--resume <sessionId>`. `--settings`: when the plugin has context thresholds for the name, they replace
the original; otherwise the original `--settings` is kept as it was (it may carry the project's own thresholds — dropping
it would bring the session back without them). Then wait until the name is live and idle again.

#### Scenario: return command
- **WHEN** the process was started as `claude -n probe --model x --settings '{…}' "hello"` and the plugin has tiers for `probe`
- **THEN** the typed command is `claude -n probe --model x --settings '<current>' --resume <id>`
Oracle: `agents-restart.test.sh`

#### Scenario: the project's own settings
- **WHEN** the same process, and the plugin has no tiers for `probe`
- **THEN** the typed command keeps `--settings '{…}'` unchanged
NEW

### Requirement: ls shows candidates
`restart ls` SHALL list live sessions: name, kind, status, last answer to `ask`, and processes among the session's
descendants matching `restart.watch` (e.g. a browser MCP server that leaves memory only with a restart).

#### Scenario: watch pattern
- **WHEN** `restart.watch` is `["playwright"]` and one session has a playwright child process
- **THEN** that row shows `playwright`, the summary "with playwright: 1 of N"
Oracle: `agents-restart.test.sh` (ls)
