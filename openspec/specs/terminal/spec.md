# terminal Specification

## Purpose
One interface over terminal multiplexers, used by `compact`, `tab`, `idle` and `restart`: find the pane of a Claude Code
session, read its input line, type into it, open a tab. Adapters: `zellij`, `tmux`. The adapter is chosen by the
environment of the caller (`ZELLIJ` / `TMUX`), for tools acting on other sessions — by the environment of the target
process (`/proc/<pid>/environ` on Linux), and can be forced with `terminal.adapter`.

## Requirements

### Requirement: A pane title names a session only exactly
A pane title SHALL be taken as naming session `<name>` when it equals `<name>`, or it is a launch line with
`claude … -n|--name <name>`, or a configured launcher pattern (`terminal.launcher_patterns`, e.g. `my-agent {name}`), or
`claude … --resume <id>` with the caller's session id. A neighbour with a longer name MUST NOT match (`job-2` ≠ `job`).

#### Scenario: titles
- **WHEN** the name is `job-queue`
- **THEN** `job-queue`, `bash -ic cd /x && claude -n job-queue; exec bash`, `claude --name job-queue` match; `claude -n job-queue-2`, `Pane #3`, `claude -n other` do not
Oracle: `self-compact.test.sh` (title table)

### Requirement: Panes are read structurally
zellij panes SHALL be read from `list-panes --json` (titles may contain spaces), sessions from `list-sessions -n` without
exited ones; tmux panes from `list-panes -a -F` with a tab separator. Every multiplexer call has a timeout (3 s); a hung
call is a failure, not a wait.

#### Scenario: title with a space
- **WHEN** the pane title is `Pane #1`
- **THEN** the list is parsed and other panes are still found
Oracle: `self-compact-stop.test.sh` (6)

### Requirement: The input line is read from the screen
The adapter SHALL read the pane screen (zellij `dump-screen`, tmux `capture-pane -p`) and return the text of Claude Code's
input line: between the last two lines of `─` and after `❯`. No such frame → "unknown", which callers treat as busy.

#### Scenario: empty input
- **WHEN** the screen ends with `────`, `❯ `, `────`
- **THEN** the input is empty
NEW (tmux); Oracle: `self-compact.test.sh` (zellij)

### Requirement: Typing is chunked and literal
Text SHALL be typed in chunks of `terminal.chunk` (64) characters `terminal.chunk_pause` (30 ms) apart — a long single
write is taken by Claude Code as a paste and sent as a message instead of a command; a chunk starting with `-` is passed
after `--` (zellij) or with `send-keys -l` (tmux). Enter is a separate key event.

#### Scenario: long focus
- **WHEN** a 300-character `/compact …` is typed
- **THEN** the multiplexer receives 5 writes and then Enter
Oracle: `self-compact.test.sh`; NEW (tmux)

### Requirement: A tab opens with the multiplexer's chrome
Opening a tab SHALL create the multiplexer session in the background if missing; zellij tabs get a layout with tab-bar and
status-bar. zellij without an attached client does not create tabs (answers 0, no tab) — this MUST be detected and
reported with the `attach` hint, not reported as success.

#### Scenario: zellij without client
- **WHEN** the target zellij session has no client
- **THEN** opening a tab fails with "attach the session and repeat"
Oracle: `agent-tab.test.sh`
