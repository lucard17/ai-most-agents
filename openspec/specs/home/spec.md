# home Specification

## Purpose
A **work home** is a folder that holds the durable state of one task: `context.md` (the current state, rewritten in place
before every compaction) and whatever else the task keeps. A home is **pinned** to a session id, so that after compaction,
a restart or a hand-over the session finds it without remembering it. Compaction squashes the conversation, not files;
the home is where the conversation's knowledge goes.

Terms: **pin** — a file at the path given by the `home.pin` template (`{session_id}` substituted; `{data}` — the plugin's
durable per-user dir, `$AIA_DATA_DIR`, else `$XDG_STATE_HOME/ai-most-agents`, else `~/.local/state/ai-most-agents`;
other relative templates are relative to the project root), first line = the home path (absolute, or relative to the
project root). Default template `{data}/pins/{session_id}`. **Default home** — `<main copy of the repo>/.work/<session
name>/`.

## Requirements

### Requirement: A session pins its home explicitly
`aia home set <dir>` SHALL write the pin of the calling session (`CLAUDE_CODE_SESSION_ID`) and create `<dir>` if
missing; `aia home show` SHALL print the pinned home and the age of its `context.md`. A session id is never guessed:
outside a Claude Code session (no `CLAUDE_CODE_SESSION_ID`) `set` MUST fail with code 2.

#### Scenario: pin and show
- **WHEN** a session runs `aia home set work/search-index`
- **THEN** the pin file holds `work/search-index`, and `aia home show` prints its absolute path and "context.md: missing"
NEW

### Requirement: A pin means the same from anywhere
The default pin SHALL live outside any project, in the durable per-user dir (never the runtime dir — a pin must survive a
reboot), and hold an absolute home path, so that every tool finds the same home whatever its working directory or
`CLAUDE_PROJECT_DIR`. A pin kept inside the project (a project's own template) keeps a project-relative path.

#### Scenario: another project root
- **WHEN** a session pins `notes` in project A, and a tool later runs with `CLAUDE_PROJECT_DIR` = B
- **THEN** it finds `<A>/notes`
NEW (regression: the upstream pin was looked up under one fixed project root; sessions outside it had none, and the
freshness check of self-compact silently did nothing)

### Requirement: The default home is in the repo of the work
`aia home set` without a dir SHALL pin `<top>/.work/<session name>/`, where `<top>` is the **main** working copy of the
git repo of the current directory — never a linked worktree (`git worktree remove` would delete the home). A session
without a name, or a directory outside git, MUST be refused (code 2) with the reason; a name with `/` or spaces becomes one
folder (`-`). A task across several repos runs this from its main repo, or from the meta repo when there is no main one.
A dir given explicitly inside a linked worktree is pinned with a warning.

#### Scenario: from a worktree
- **WHEN** session `billing-fix` runs `aia home set` inside a linked worktree of repo R
- **THEN** the home is `<R main copy>/.work/billing-fix/`, nothing is created in the worktree
NEW

### Requirement: .work stays out of git
When a home is created inside a `.work/` dir that has no `.gitignore`, the plugin SHALL write `.work/.gitignore` with `*`
— the dir ignores itself, in every clone and for every teammate, with no change to the repo's or the user's git config.
An existing `.work/.gitignore` is left as it is.

#### Scenario: fresh repo
- **WHEN** the first home is pinned in a repo and `context.md` is written into it
- **THEN** `git status` is clean
NEW

### Requirement: The project's own pin is used as is
When a project already pins homes its own way, setting `home.pin` to that project's path template MUST make every tool
of the plugin read that pin; the plugin MUST NOT write a second pin elsewhere. `aia home set` writes to the configured
template, not to the default one.

#### Scenario: a workspace with its own pin hook
- **WHEN** project config has `"home": {"pin": "temp/agent-state/session-folder-{session_id}"}` and that file names `temp/billing`
- **THEN** `aia home show` prints `<project>/temp/billing`, and no file is created under `{data}/pins/`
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

### Requirement: The launcher can name the home of a new session
`aia tab open|bg --home <dir>` SHALL hand `<dir>` to the started session (in the tab's command prefix
`AIA_HOME_PIN=<dir>`; for `bg` — in the child's environment), creating it at once and refusing an uncreatable dir
before anything opens. The SessionStart hook, when the session has no pin, SHALL pin that dir (the usual rules of
`aia home set`: created if missing, `.work` ignores itself) and announce it as the launcher's pin; when a pin exists
it MUST ignore the variable (never overwrite); when the dir cannot be created it MUST leave the no-pin hint and fail
nothing. Without `--home` a session starts unpinned as before.

#### Scenario: opened with a home
- **WHEN** `aia tab open reviewer --home temp/reviewer-task` and the session starts
- **THEN** its SessionStart context says "Work home: <abs>/temp/reviewer-task (context.md: missing) (pinned by the
  launcher's --home)", the dir exists and the pin of the new session holds its path
NEW

#### Scenario: a resumed session keeps its pin
- **WHEN** the same command opens a session that already has a pin
- **THEN** the pin is unchanged, the announced home is the session's own, and the word "launcher" is absent
NEW
