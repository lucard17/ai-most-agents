# skills Specification

## Purpose
The model-facing half: skills that tell the session what to do around compaction. They ship as plugin skills
(`skills/<name>/SKILL.md`) so the bare name works (`/self-compact`) where no other command takes it (decision D7).
Project extra steps — D5.

## Requirements

### Requirement: /pre-compact moves the conversation's knowledge into files
The skill SHALL walk a checklist, each item by a check, not by memory: uncommitted and unpushed work (`git status`,
`log @{u}..`, worktrees); state changed outside git (services, config files, remote hosts, occupied resources, temp files,
background processes; secrets only in their stores); memory; project docs and plan; promises to other sessions; background
tasks and alarms. Done means: a session without a line of this conversation can continue and break nothing left half-done.
It ends with the home's `context.md` rewritten in place, then the project's extra steps file if present.

#### Scenario: project extra steps
- **WHEN** `.claude/sessions/pre-compact.md` exists in the project
- **THEN** the skill tells the session to follow it after the common checklist
NEW

### Requirement: /self-compact — state first, then the request, then end the turn
The skill SHALL: rewrite `context.md` (decisions with quotes, next step, what not to do and why, outside-git state,
alarms); run `/pre-compact`; compose a focus (≤ 1500 chars, pointers: home, open branches/PRs, alarms, promises, pending
decisions; last sentence "do not retell command outputs, diffs and logs — they are in files"; no secrets); run
`aia compact request "<focus>"`; on code 4 — fix `context.md` and repeat; on code 3 — show the printed `/compact …` line
to the person; on 0 — end the turn at once with one line, no further tool calls (typing must land in an idle session).

#### Scenario: code 3
- **WHEN** the request answers code 3
- **THEN** the session shows the `/compact …` line and asks the person to paste it
NEW (text); Oracle: upstream `commands/self-compact.md`

### Requirement: /wake-up — the summary is a hint, the home is the anchor, the world is the truth
The skill SHALL: read the pinned (or named) home's `context.md` first, in full — file and summary disagree → trust the
file; check each "outside git / hanging" line against the world; alarms and background tasks (recreate lost alarms);
inbox — only if `aimost` is on `PATH` (`aimost inbox`), else skip silently; git of each repo in the anchor; the clock —
did what was scheduled happen; then the project's extra steps file; answer the person in 3–5 lines (where I stand, what
changed, next step) and continue without asking "continue?".

#### Scenario: no bridge
- **WHEN** `aimost` is not installed
- **THEN** the inbox step is skipped without a message
NEW

### Requirement: /home — pin a home
The skill SHALL explain the home and run `aia home set <dir>`; with no argument — `aia home show`.

#### Scenario: no pin yet
- **WHEN** `/home` is called without arguments in a session without a pin
- **THEN** it says there is no pin and how to set one
NEW

### Requirement: /session-config — applied by the hook, relayed by the model
`/session-config [mode cli|chat|auto | pin [<dir>]|off | compact off|remind|force|default]` (also as
`/ai-most-agents:session-config`) SHALL be applied by the plugin's `UserPromptSubmit` hook by the session id of its
input — the model does not know the id — and return one line `⚙️ /session-config: …` as context, which the skill only
relays. Only a prompt that starts with the command counts — a message of another session quoting it is not a command. `mode` goes to the ai-most bridge (`aimost inbox mode`) and
is refused for a background session set to `cli`; without the bridge there is no mode. `pin` is `aia home set` (default
`<repo>/.work/<session name>/` from the session's working directory), `pin off` removes the pin and keeps the folder; a
project that pins its own way sets `session_config.pin_handled_by` and `pin` answers with it, changing nothing.
`compact` marks `aia idle`, or calls `session_config.compact_tool` (`set <name> <mode>` / `unset <name>` / `ls`).
`mode` and `compact` need a session name.

#### Scenario: show
- **WHEN** a named session types `/session-config`
- **THEN** its context gets name, home with the age of context.md, recipe, idle compaction (mode and its source), inbox mode and unread count, context thresholds
NEW

### Requirement: /self-restart — state, request, end the turn
`/self-restart` SHALL first write the state down (`/pre-compact`), then `aia restart self`, then end the turn; the restart
runs after the turn (see `restart`) and `/wake-up` comes in by itself. A session without a name is refused.

#### Scenario: self-restart
- **WHEN** `/self-restart` is called in a named session in a zellij or tmux pane
- **THEN** after its turn the same conversation is back in the same pane with a fresh environment, and `/wake-up` is typed
NEW

### Requirement: A question to the person is asked with AskUserQuestion
A decision or question for the person SHALL be asked with AskUserQuestion (1–4 questions, the recommended option first,
the consequences in the option descriptions), not as text at the end of an answer: with many tabs open a text question
is not seen, a request for input marks the tab. The Stop hook enforces it: when the last 3 non-empty lines of the turn's
last answer (outside code blocks; not headings, table rows or quotes; inline code and URLs ignored) end with `?`, and
AskUserQuestion was not called since the turn's prompt, the stop is blocked (`decision: block`) with a reminder. It never
blocks a session without a person (background, `-p`) or a repeated stop (`stop_hook_active`); `ask_guard.enabled: false`
switches it off. A blocked stop does not fire self-compaction or self-restart.

#### Scenario: a text question
- **WHEN** a turn ends with "I can rename it to X.\n\nAgree?" and no AskUserQuestion in it
- **THEN** the stop is blocked with the reminder to ask it with AskUserQuestion; the next stop passes
NEW (replayed on 8867 real turns: 771 would be blocked — nearly all of them questions to the person)
