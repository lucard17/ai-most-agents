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
`aisess compact request "<focus>"`; on code 4 — fix `context.md` and repeat; on code 3 — show the printed `/compact …` line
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
The skill SHALL explain the home and run `aisess home set <dir>`; with no argument — `aisess home show`.

#### Scenario: no pin yet
- **WHEN** `/home` is called without arguments in a session without a pin
- **THEN** it says there is no pin and how to set one
NEW
