# home Specification

## Purpose
A **work home** is a folder that holds the durable state of one task: `context.md` (the current state, rewritten in place
before every compaction) and whatever else the task keeps. A home is **pinned** to a session id, so that after compaction,
a restart or a hand-over the session finds it without remembering it. Compaction squashes the conversation, not files;
the home is where the conversation's knowledge goes.

Terms: **pin** — a file at the path given by the `home.pin` template (`{session_id}` substituted, relative to the project
root), first line = the home path (absolute, or relative to the project root). Default template
`.claude/sessions/pins/{session_id}`.

## Requirements

### Requirement: A session pins its home explicitly
`aisess home set <dir>` SHALL write the pin of the calling session (`CLAUDE_CODE_SESSION_ID`) and create `<dir>` if
missing; `aisess home show` SHALL print the pinned home and the age of its `context.md`. A session id is never guessed:
outside a Claude Code session (no `CLAUDE_CODE_SESSION_ID`) `set` MUST fail with code 2.

#### Scenario: pin and show
- **WHEN** a session runs `aisess home set work/search-index`
- **THEN** the pin file holds `work/search-index`, and `aisess home show` prints its absolute path and "context.md: missing"
NEW

### Requirement: The project's own pin is used as is
When a project already pins homes its own way, setting `home.pin` to that project's path template MUST make every tool
of the plugin read that pin; the plugin MUST NOT write a second pin elsewhere. `aisess home set` writes to the configured
template, not to the default one.

#### Scenario: a workspace with its own pin hook
- **WHEN** project config has `"home": {"pin": "temp/agent-state/session-folder-{session_id}"}` and that file names `temp/billing`
- **THEN** `aisess home show` prints `<project>/temp/billing`, and no file is created under `.claude/sessions/pins/`
NEW

### Requirement: The session is told its home at start
A SessionStart hook SHALL print, as additional context, the pinned home and whether its `context.md` exists; no pin —
a one-line hint how to pin one. The hook MUST finish silently (exit 0) on any error.

#### Scenario: resumed session with a pin
- **WHEN** a session with a pinned home starts (new, resumed or after compaction)
- **THEN** its context gets "Work home: <path> (context.md: updated N min ago)"
NEW

### Requirement: A new session id keeps the home
`claude --bg --resume <id>` starts the session under a NEW id with a copy of the history. Every tool that resumes a
session (`compact` for a background session, `tab bg --resume`, `restart run`) SHALL move the pin from the old id to the
new one, unless the new id already has its own pin (never overwrite).

#### Scenario: a background session resumed
- **WHEN** a background session `a1…` with a pin is resumed and comes back as `b2…`
- **THEN** the pin is now at `{session_id}=b2…`, and the tool's log says "id a1… → b2…, pin: <home>"
Oracle: `agent-tab.test.sh` (8), `agents-restart.test.sh`
