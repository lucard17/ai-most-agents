# tab Specification

## Purpose
`aia tab` starts a named Claude Code session one right way: in a multiplexer tab (`open`), in the background (`bg`),
or attaches a background session to a new tab (`attach`). Before it existed every tab was built by hand and differently
each time; the tool fixes the launch, the name, the resume id and the duplicate check once.

Terms: **role** — an agent definition `<agents dir>/<role>.md` (`~/.claude/agents`, `<project>/.claude/agents`,
`tab.agent_dirs`); its frontmatter may give `workdir:` and `launch:`; **name** — the session name (`claude -n`), equal to
the role unless `--name`; **launcher** — the role's `launch:` line (shell words, `{role}` and `{name}` substituted — e.g.
a wrapper that runs claude against another model: `launch: claude-local --wait --agent {role} -n {name}`), else
`tab.launch` (default `["claude", "--agent", "{role}", "-n", "{name}"]`).

## Requirements

### Requirement: One live copy per name
`open` and `bg` SHALL refuse (code 1) when a live session with this name exists (`claude agents --json`, entry with a
status): two copies under one name answer twice. `--name <name>` starts a copy of a role under its own name; names are
`[a-z0-9][a-z0-9-]*`.

#### Scenario: the role is already running
- **WHEN** `aia tab open reviewer` while `reviewer` is live
- **THEN** code 1, "reviewer is already live (pid N)", no tab is created
Oracle: `agent-tab.test.sh` (3, 7)

### Requirement: Resume by full id, default — the last session of this name
`--resume` SHALL accept only a full session uuid (a short id is not found by `claude --resume`), else code 2. Without
`--resume` and without `--new`, `open` resumes the most recent transcript whose session name equals the name, looked
up in the transcript folder of the session's working directory only (`claude --resume` finds nothing elsewhere); none — new.
`bg --resume` without a prompt sends `/wake-up`; the pin moves to the new id (see `home`).

#### Scenario: short id
- **WHEN** `aia tab open reviewer --resume 3fa9c1`
- **THEN** code 2, "full id only"
Oracle: `agent-tab.test.sh` (4, 8)

### Requirement: The launch is the project's
The session SHALL be started from the role's `workdir` (default: the project root) through the configured launcher, with
the session's context thresholds (`--settings`, see `context`) and any arguments after `--`. A session without a role:
`open <name> --cwd <dir>` → `claude -n <name>` in that directory. `--home <dir>` (both `open` and `bg`) creates the dir
at once — an uncreatable one is refused with code 2, before a tab opens or a session starts — and passes it to the
started session as `AIA_HOME_PIN` (see `home`).

#### Scenario: project launcher
- **WHEN** config has `"tab": {"launch": ["my-agent", "{role}"]}`
- **THEN** the tab runs `my-agent reviewer`
NEW

#### Scenario: opened with a named home
- **WHEN** `aia tab open reviewer --home /srv/work/reviewer-task --no-verify`
- **THEN** the tab command is `cd <workdir> && AIA_HOME_PIN=/srv/work/reviewer-task claude …; exec bash`, the dir
  exists, and the printed line ends with ", --home /srv/work/reviewer-task"
NEW

### Requirement: Which multiplexer session a tab goes to
The target multiplexer session SHALL be: `--session`, else the first `tab.sessions` rule whose glob matches the name, then
the role, else `tab.default_session` (`agents`).

#### Scenario: table
- **WHEN** `tab.sessions` is `[["ops-*", "infra"]]` and the name is `ops-db`
- **THEN** the tab opens in multiplexer session `infra`
Oracle: `agent-tab.test.sh`

### Requirement: Verified start
After `open`/`bg` the tool SHALL wait (`tab.verify_timeout`, 40 s) until the name appears in `claude agents --json` and
report its pid; it does not appear → code 1 with a hint (folder trust prompt, launch error). `--no-verify` skips.

#### Scenario: trust prompt blocks
- **WHEN** the launched session waits on a folder trust prompt
- **THEN** after the timeout: code 1, "did not appear — look at the tab"
Oracle: `agent-tab.test.sh` (1, 2)

### Requirement: attach — background session in its own named tab
`attach <name>` SHALL refuse when there is no live session of that name, when it is not a background one, or when a tab
with that name already exists; otherwise a new tab named `<name>` runs `claude attach <name>`.

#### Scenario: attach twice
- **WHEN** tab `worker-1` exists and `aia tab attach worker-1` runs
- **THEN** code 1, "tab already exists — switch to it"
Oracle: `agent-tab.test.sh`
