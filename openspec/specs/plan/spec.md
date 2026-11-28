# plan Specification

## Purpose
An **agreed plan** lets agents carry out an important, easily checked piece of work across several sessions without
asking the person between steps. The person agrees to a plan once — its steps, who does each, how each step's success
is checked and what happens when it fails — and from then on every step written in it is done without a question,
including a merge, a rollout or a write to production when the step names it. Anything not in the plan stops the work and
asks. The plan is for work where the success of every step can be checked (a green CI, a merged merge request, a `200`,
a number); work whose steps cannot be checked this way is not put into an agreed plan.

Terms: **plan** — `{data}/plans/<name>/plan.md` (`{data}` — the plugin's durable per-user dir, see `home`), one per piece
of work, seen by every session of the machine; **actor** — who does a step: a session name, a role, or a person listed
in `plan.people`; **agreement** — the person's approval of the exact content of `plan.md` (its sha256); **journal** —
`{data}/plans/<name>/journal.jsonl`, append-only marks of the steps.

## Format

```markdown
# Plan: <title>
Goal: <one sentence: what is true when the plan is done>

| # | Step | Who | After | Done when | If not |
|---|------|-----|-------|-----------|--------|
| 1 | Mattermost plugin for ai-plan: code and regression | ai-plan | | CI green on the PR, PR merged | fix 2 |
| 2 | /plan command in the bridge | ai-most | | CI green on the PR, PR merged | fix 2 |
| 3 | roll the service and the plugin out to the personal server | devops | 1, 2 | `curl -s .../healthz` returns 200, plugin enabled | rollback |
| 4 | look at the page | alice | 3 | "ok" from alice | stop |
```

- `#` — a step number, unique; `After` — numbers of steps that must be done first (empty — none); the order is the graph
  of `After`, steps without a path between them may run in parallel.
- Optional header lines (part of the agreed content): `Curator: <session>` — the plan's curator; `Actors: <name>=cli|chat|auto, …`
  — the inbox mode of an actor while its step runs (the ai-most bridge).
- Optional columns after the six, in any order: `Within` (`30m`, `2h`, `1d` — how long the step may run; default
  `plan.step_within`, 4h) and `Confirm` (`yes` — the step needs the person's go at its start).
- `If not` — `fix <N>` (the actor fixes and checks again, at most N rounds, then stop), `rollback` (the actor undoes this
  step, then stop), `stop`; optional text after `:`.
- Text before the table other than the title and `Goal:` is free (notes); it is part of the agreed content.
- The keys (`Goal:`, the column names, `fix`/`rollback`/`stop`) are fixed and English; the text of the steps is in any
  language. A `|` inside a cell is written `\|`. Markdown, so that what the person reads before agreeing is exactly the
  content whose sha256 is agreed.

## Requirements

### Requirement: A plan is checked before it can be agreed
`aia plan check <name>` SHALL refuse (code 1, every problem listed) a plan where: the title, the goal or the table is
missing; a step number repeats; a step has no actor, or the actor is neither a known session/role name
(`claude agents`, a role file in `tab.agent_dirs`, `plan.actors`) nor a person in `plan.people` (known names: live sessions, return recipes, role files, `plan.actors`); `After` names a step that
does not exist or makes a cycle; `If not` is not one of the three forms; **"Done when" cannot be checked** — it has none
of: a number, a link, an inline `command`, or a state word from `plan.check_words` (default: green, merged, deployed,
enabled, passes, returns, exists, "ok" from). Agreement is possible only for a plan that passes `check`.

#### Scenario: a vague step
- **WHEN** a step's "Done when" is "works well"
- **THEN** `check` says "step 3: 'Done when' cannot be checked — give a number, a link, a command or a state", code 1
NEW

### Requirement: Only the person agrees, to exact content
A plan SHALL become agreed only by the person: in the terminal by typing `/agree <name>` (applied by the
`UserPromptSubmit` hook from the person's own prompt — a prompt that starts with the command; a message of another
session is never a command), or in the chat by the bridge's owner confirmation (`aia plan ask <name>` → `aimost confirm`, when the
bridge is installed). `/plan` is Claude Code's own command, so the person's command is `/agree`. The agreement records the sha256 of `plan.md`, who, how (`terminal` | `chat`) and when, into the journal.
A plan whose current sha256 differs from the agreed one is **not agreed** — any edit withdraws the agreement until the
person agrees again; `aia plan show` says so. A session can neither write an agreement itself (`aia plan` has no such
command) nor make an edited plan count as agreed.

#### Scenario: an edit after the agreement
- **WHEN** a plan is agreed, and then a step is added to `plan.md`
- **THEN** `show` prints "not agreed: changed after the agreement of <time>", and `start` of any step is refused
NEW

### Requirement: A step runs only inside the agreed plan
`aia plan start <name> <step>` SHALL be refused (code 1, the reason) unless: the plan is agreed and unchanged; every step
in `After` is ✅; the step is ⏳ (or ⛔ after a `fix` round left); the caller is the step's actor (its session name, or
a session of its role). Started, the step is ▶ in the journal with the plan's sha256. Inside a started step the actor
does what the step says without asking the person — including a merge, a rollout or a production write the step names
— and anything the plan does not say is not done: the actor stops (`aia plan stop`) and asks.

#### Scenario: someone else's step
- **WHEN** session `ai-most` runs `aia plan start delivery 3` (actor `devops`)
- **THEN** code 1, "step 3 is devops's"
NEW

### Requirement: Done needs a proof, failure follows the plan
`aia plan done <name> <step> --proof "<link, number, output>"` SHALL mark ✅ only with a non-empty proof, only for a
▶ step of the caller. `aia plan fail <name> <step> --why "…"` follows the step's `If not`: `fix N` — back to ⏳ while
rounds are left, then ⛔; `rollback` — ⛔ with "rolled back: <why>" once the actor confirms the rollback is done
(`--rolled-back`); `stop` — ⛔. `aia plan stop <name> <step> --why` marks ⛔ at once. A ⛔ step stops the plan: no step
after it starts, and the person is told (see handover).

#### Scenario: fix rounds run out
- **WHEN** a `fix 2` step fails a third time
- **THEN** it is ⛔ "3 rounds, limit 2: <why>" and the person is asked what next
NEW

### Requirement: The tool hands the work over
When a step becomes ✅, the tool SHALL wake every actor whose step now has all its `After` done, with
"plan <name>, step <n> «<step>» is yours — `aia plan start <name> <n>`": through the bridge inbox when installed,
else into the session's pane or by resuming the background session (as `idle` and `restart` deliver); an actor that is
not running is started by its return recipe, or for a role by `aia tab bg <role>`. A person's step and every ⛔ go to the
person: a question with buttons through the bridge, else a line in the plan owner's session. A person's step is marked by
the person, the same way as an agreement (`/agree <name> <step>` typed in the terminal), with
the person's words as the proof; a session cannot mark it. When the last step is ✅
the plan is done and the person is told once.

#### Scenario: parallel steps meet
- **WHEN** steps 1 and 2 are ✅ and step 3 (`devops`, after 1, 2) is ⏳
- **THEN** `devops` gets "plan delivery, step 3 … is yours" once, at the moment the second of them is done
NEW

### Requirement: The journal is the record
Every mark SHALL be appended to `journal.jsonl` (never rewritten) with time, step, mark, actor session and its id,
plan sha256, proof or reason. `aia plan show <name>` prints the table with the current mark of each step, the agreement
state, and what waits for whom; `aia plan ls` lists plans with their state (draft, agreed, running, stopped, done).

#### Scenario: show
- **WHEN** steps 1, 2 are ✅, 3 is ▶
- **THEN** `show` prints the table with ✅ ✅ ▶ ⏳, "agreed by alice · terminal · <time>", "running: step 3 (devops)"
NEW

### Requirement: A Confirm step asks for the go at its start
A step with `Confirm` = `yes` SHALL start only after the person's go for this run: given in the terminal (`/agree <name>
<n>` on a session's step) or asked by `start` itself through the bridge's owner confirmation; without it `start` is
refused with how to give it. One go — one run: after a `fail` round the next start needs a new go.

#### Scenario: a rollout step
- **WHEN** devops runs `aia plan start delivery 3` (Confirm yes) and the person has not given the go
- **THEN** code 1 "step 3 needs the person's go at its start — the person: /agree delivery 3", or with the bridge the button is posted and the step starts on ✅
NEW

### Requirement: The plan has a thread, a curator and the actors' modes
With the bridge, the agreement SHALL create the plan's chat thread once (its root is recorded in the journal) and make the
curator and every session actor follow it; the person's notices go to that thread. When a step starts, the actor's inbox
mode is set from `Actors:`. With a curator, every mark of the agreed content and every ⛔ go to the curator (who finds the
cause and brings the person the options), not straight to the person; without one — to the person. The curator neither
agrees, nor starts or marks steps.

#### Scenario: the curator is told
- **WHEN** a curated plan's step 1 is done with proof `ci/7`
- **THEN** the curator gets "plan delivery: step 1 done by ai-plan: ci/7"
NEW

### Requirement: A step that runs too long is noticed
`aia plan watch` (one pass, for a timer) SHALL tell, once per run of a step, the curator — else the person — about every
▶ step running longer than its `Within` (else `plan.step_within`).

#### Scenario: overdue
- **WHEN** step 1 (`Within` 1h) was started 61 minutes ago
- **THEN** one pass tells the curator once; the next pass says nothing new
NEW
