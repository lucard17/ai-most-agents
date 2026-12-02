# home — delta: tab-open-home

## ADDED Requirements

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
