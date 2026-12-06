## ADDED Requirements

### Requirement: One window per session, from one function
The context window of a session SHALL be computed only by `session_window(cfg, sid, pid, tokens, model)`, returning
`(window, source)`, with sources in this order, first that answers: the session's own setting (`/session-config window
<N>`), the process's `CLAUDE_CODE_MAX_CONTEXT_TOKENS` (from `--settings`, then environ), a `[1m]` suffix on the process's
model (`--model`, `ANTHROPIC_MODEL`) as 1 000 000, config `context.windows` (`[[model glob, tokens]]`, first match),
legacy `AIA_CONTEXT_WINDOW` then `idle.window`, the model name rule. The budget hook, `idle` and `stats` MUST use it.

#### Scenario: a person's setting beats a slot
- **WHEN** the session has `window 500000` set and its process has `CLAUDE_CODE_MAX_CONTEXT_TOKENS=253952`
- **THEN** the window is 500000, source `session`

#### Scenario: a slot beats the legacy machine-wide variable
- **WHEN** `AIA_CONTEXT_WINDOW=1000000` and the process has `CLAUDE_CODE_MAX_CONTEXT_TOKENS=253952`, 127000 tokens used
- **THEN** the budget hook, `idle` and `stats` all say 50 %

#### Scenario: a model table
- **WHEN** `context.windows` is `[["claude-sonnet-5*", 1000000]]`, the transcript's model is `claude-sonnet-5-5`, 170000 tokens
- **THEN** the window is 1000000 (17 %), source `config`

### Requirement: The window is set per session
`/session-config window <N>` SHALL keep N for this session id (1000 ≤ N ≤ 10 000 000, else refused with the range);
`/session-config window default` SHALL remove it. `/session-config` with no argument SHALL show
`context window: N (from <source>)`.

#### Scenario: set, show, reset
- **WHEN** the person types `/session-config window 1000000`, then `/session-config`, then `/session-config window default`
- **THEN** the second shows `context window: 1000000 (from session)`; after the third the source is the next that answers
