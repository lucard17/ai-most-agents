# tab — delta: tab-open-home

## MODIFIED Requirements

### Requirement: The launch is the project's
The session SHALL be started from the role's `workdir` (default: the project root) through the configured launcher, with
the session's context thresholds (`--settings`, see `context`) and any arguments after `--`. A session without a role:
`open <name> --cwd <dir>` → `claude -n <name>` in that directory. `--home <dir>` (both `open` and `bg`) creates the dir
at once — an uncreatable one is refused with code 2, before a tab opens or a session starts — and passes it to the
started session as `AIA_HOME_PIN` (see `home`).

#### Scenario: project launcher
- **WHEN** config has `"tab": {"launch": ["my-agent", "{role}"]}`
- **THEN** the tab runs `my-agent reviewer`

#### Scenario: opened with a named home
- **WHEN** `aia tab open reviewer --home /srv/work/reviewer-task --no-verify`
- **THEN** the tab command is `cd <workdir> && AIA_HOME_PIN=/srv/work/reviewer-task claude …; exec bash`, the dir
  exists, and the printed line ends with ", --home /srv/work/reviewer-task"
