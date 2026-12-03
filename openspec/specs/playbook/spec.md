# playbook Specification

## Purpose
An **agreed plan** lets agents carry out an important, easily checked piece of work across several sessions without
asking the person between steps. The person agrees to a plan once — its steps, who does each, how each step's success
is checked and what happens when it fails — and from then on every step written in it is done without a question,
including a merge, a rollout or a write to production when the step names it. Anything not in the plan stops the work and
asks. The plan is for work where the success of every step can be checked (a green CI, a merged merge request, a `200`,
a number); work whose steps cannot be checked this way is not put into an agreed plan.

Terms: **playbook** — `{data}/playbooks/<name>/plan.md` (`{data}` — the plugin's durable per-user dir, see `home`), one per piece
of work, seen by every session of the machine; **actor** — who does a step: a session name, a role, or a person listed
in `playbook.people`; **agreement** — the person's approval of the exact content of `plan.md` (its sha256); **journal** —
`{data}/playbooks/<name>/journal.jsonl`, append-only marks of the steps.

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
  `playbook.step_within`, 4h) and `Confirm` (`yes` — the step needs the person's go at its start).
- `If not` — `fix <N>` (the actor fixes and checks again, at most N rounds, then stop), `rollback` (the actor undoes this
  step, then stop), `stop`; optional text after `:`.
- Text before the table other than the title and `Goal:` is free (notes); it is part of the agreed content.
- The keys (`Goal:`, the column names, `fix`/`rollback`/`stop`) are fixed and English; the text of the steps is in any
  language. A `|` inside a cell is written `\|`. Markdown, so that what the person reads before agreeing is exactly the
  content whose sha256 is agreed.

A plan may also be written as **blocks** (pseudocode with conditions, loops and recovery steps), and built
from a concept plus the values of one case — see "A plan may be written as blocks" below and
`openspec/changes/archive/2026-11-30-plan-blocks/design.md` for the grammar.

## Requirements

### Requirement: The surface is the playbook command
The feature SHALL be named **playbook** end to end: the person's command is `/playbook agree …` (applied by the
`UserPromptSubmit` hook from the person's own prompt), the agent CLI is `aia playbook <sub>` with subcommands
`new | render | check | show | ls | start | done | fail | stop | decide | ask | watch`, the skill is `playbook`
(renamed from `agreed-plan`, absorbing the `agree` relay), the store root is `{data}/playbooks/<name>/`, the config
keys are `playbook.*`. For one release the old spellings keep working and print a deprecation notice on use: the
person's `/agree …` (identical behavior, the hook accepts both), `aia plan <sub>`, and `plan.*` config keys (read as
a fallback when the `playbook.*` key is absent); a store with `{data}/plans/` and no `{data}/playbooks/` is moved to
the new root once, on first touch, keeping journals intact. Inside a case the file names do not change: `plan.md`,
`values.env`, `README.md`, `journal.jsonl`, the ```` ```plan ```` fence and its grammar tokens stay as agreed content
of existing playbooks. The skill also carries the working mode: while it is in force an agent runs its playbook steps
without asking for confirmations between steps, and stops and asks (a button through the bridge, else its person's
session) at anything the playbook does not say; `/playbook free` ends the mode for this conversation, returning to
ordinary confirmations. The mode is a property of the conversation the skill was invoked into — the tool stores no
mode state.

#### Scenario: the person's agreement under the new name
- **WHEN** the person types `/playbook agree delivery` and the plan passes the checks
- **THEN** the agreement is journaled exactly as `/agree delivery` journaled it, and the relay line names the command
  as `/playbook agree`
NEW. Test: `tests/test_plan_hook.py`

#### Scenario: old spellings work once more
- **WHEN** in this release someone runs `aia plan show delivery`, types `/agree delivery`, or the config has
  `plan.step_within` and no `playbook.step_within`
- **THEN** each behaves as before, with a deprecation notice naming the new spelling
NEW. Test: `tests/test_plan_blocks_run.py` (Alias)

#### Scenario: the store moves once
- **WHEN** a tool of the playbook surface runs with `{data}/plans/delivery/journal.jsonl` present and no
  `{data}/playbooks/` yet
- **THEN** the directory is moved to `{data}/playbooks/` before the command reads it, and `show` finds the plan and
  its marks
NEW. Test: `tests/test_plan_store.py`

#### Scenario: the mode is the skill's, free ends it
- **WHEN** an agent invoked `/playbook` and later `/playbook free`
- **THEN** between the two it ran its steps without step-boundary questions and
  stopped at an off-plan change; after `/playbook free` it asks as before, and nothing on disk changed
NEW

### Requirement: A plan is checked before it can be agreed
`aia playbook check <name>` SHALL refuse (code 1, every problem listed) a plan where: the title, the goal or the table is
missing; a step number repeats; a step has no actor, or the actor is neither a known session/role name
(`claude agents`, a role file in `tab.agent_dirs`, `playbook.actors`) nor a person in `playbook.people` (known names: live sessions, return recipes, role files, `playbook.actors`); `After` names a step that
does not exist or makes a cycle; `If not` is not one of the three forms; **"Done when" cannot be checked** — it has none
of: a number, a link, an inline `command`, or a state word from `playbook.check_words` (default: green, merged, deployed,
enabled, passes, returns, exists, "ok" from). Agreement is possible only for a plan that passes `check`.

#### Scenario: a vague step
- **WHEN** a step's "Done when" is "works well"
- **THEN** `check` says "step 3: 'Done when' cannot be checked — give a number, a link, a command or a state", code 1
NEW

### Requirement: Only the person agrees, to exact content
A plan SHALL become agreed only by the person: in the terminal by typing `/playbook agree <name>` (`/agree <name>`
until the alias is removed) applied by the `UserPromptSubmit` hook from the person's own prompt — a prompt that starts
with the command; a message of another session is never a command; or in the chat by the bridge's owner confirmation
(`aia playbook ask <name>` → `aimost confirm`, when the bridge is installed). `/plan` is Claude Code's own command,
which is why the person's command is a subcommand of `/playbook`. The agreement
records the **digest of the content**, who, how (`terminal` | `chat`) and when, into the journal. The digest is the
sha256 of `plan.md`; for a concept + values pair it is the sha256 of `concept\t<path>\t<sha256>\nvalues\t<path>\t<sha256>\n`
(fixed order, with the paths), plus one `include\t<path>\t<sha256>\n` entry for each file the concept includes, after
those, in the order the directives appear — a concept without includes digests exactly as it did before includes
existed. The record keeps the digest of every one of those files. A plan whose current digest differs from the
agreed one is **not agreed** — any edit of any of those files withdraws the agreement until the person agrees again;
`aia playbook show` says so and names the file that changed (one concept edited withdraws the agreement of every case
built on it, and so does one edited fragment). A
session can neither write an agreement itself (`aia playbook` has no such command) nor make an edited plan count as
agreed.

#### Scenario: an edit after the agreement
- **WHEN** a plan is agreed, and then a step is added to `plan.md`
- **THEN** `show` prints "not agreed: changed after the agreement of <time>", and `start` of any step is refused
NEW

#### Scenario: the concept is edited
- **WHEN** two cases `app-to-b` and `app-back` use the concept `app-move.md`, both agreed, and the concept is edited
- **THEN** `show` of each prints "not agreed: concept …/app-move.md changed after the agreement of <time>"; `start` is refused in both
NEW

#### Scenario: an included fragment is edited
- **WHEN** a case whose concept includes `preflight-access.md` is agreed, and then the fragment is edited
- **THEN** `show` prints "not agreed: include:work-plans/preflight-access.md … changed after the agreement of <time>"; `start` is refused
NEW

#### Scenario: the person agrees through the new command
- **WHEN** the person types `/playbook agree delivery` in their own session
- **THEN** the hook journals the agreement (same digest rules), answers with the state line, and no model turn is
  needed to apply it
NEW. Test: `tests/test_plan_hook.py`

### Requirement: A step runs only inside the agreed plan
`aia playbook start <name> <step>` SHALL be refused (code 1, the reason) unless: the plan is agreed and unchanged; every step
in `After` is ✅; the step is ⏳ (or ⛔ after a `fix` round left); the caller is the step's actor (its session name, or
a session of its role). Started, the step is ▶ in the journal with the plan's sha256. Inside a started step the actor
does what the step says without asking the person — including a merge, a rollout or a production write the step names
— and anything the plan does not say is not done: the actor stops (`aia playbook stop`) and asks.

#### Scenario: someone else's step
- **WHEN** session `ai-most` runs `aia playbook start delivery 3` (actor `devops`)
- **THEN** code 1, "step 3 is devops's"
NEW

### Requirement: Done needs a proof, failure follows the plan
`aia playbook done <name> <step> --proof "<link, number, output>"` SHALL mark ✅ only with a non-empty proof, only for a
▶ step of the caller. `aia playbook fail <name> <step> --why "…"` follows the step's `If not`: `fix N` — back to ⏳ while
rounds are left, then ⛔; `rollback` — ⛔ with "rolled back: <why>" once the actor confirms the rollback is done
(`--rolled-back`); `stop` — ⛔. `aia playbook stop <name> <step> --why` marks ⛔ at once. A ⛔ step stops the plan: no step
after it starts, and the person is told (see handover).

#### Scenario: fix rounds run out
- **WHEN** a `fix 2` step fails a third time
- **THEN** it is ⛔ "3 rounds, limit 2: <why>" and the person is asked what next
NEW

### Requirement: The tool hands the work over
When a step becomes ✅, the tool SHALL wake every actor whose step now has all its `After` done, with
"playbook <name>, step <n> «<step>» is yours — `aia playbook start <name> <n>`": through the bridge inbox when
installed, else into the session's pane or by resuming the background session (as `idle` and `restart` deliver); an
actor that is not running is started by its return recipe, or for a role by `aia tab bg <role>`. A person's step and
every ⛔ go to the person: a question with buttons through the bridge, else a line in the plan owner's session. A
person's step is marked by the person, the same way as an agreement — in the terminal (`/playbook agree <name> <step>`
typed there, with the person's words as the proof) or in the chat (`aia playbook ask <name> <step>` raised by the
waiting session → `aimost confirm`; the proof
is `chat: ok from <person>`). The waiting call writes the mark into the journal the plan has, so a plan running on a
machine where the person has no session is marked on the machine its journal lives on; the bridge itself writes into
no plan store. A press of no marks nothing (the step stays ⏳ until the person is ready), and so does an answer that
did not come before the timeout; if the plan was edited while the person was asked, nothing is written. A session
cannot mark a person's step on its own. When the last step is ✅ the plan is done and the person is told once.

#### Scenario: parallel steps meet
- **WHEN** steps 1 and 2 are ✅ and step 3 (`devops`, after 1, 2) is ⏳
- **THEN** `devops` gets "playbook delivery, step 3 … is yours" once, at the moment the second of them is done
MODIFIED

#### Scenario: the person's ok reaches a plan running on another machine
- **WHEN** a plan's journal lives on the executor's machine, the person has no session there, and the waiting session
  runs `aia playbook ask app-back 6`; the person presses ✅ in the chat
- **THEN** `journal.jsonl` on the executor's machine gains `done` with the person as author and `via: "chat"`,
  and `show` there prints step 6 ✅
NEW

#### Scenario: declined or expired
- **WHEN** on an open `aia playbook ask app-back 6` the person presses ❌, or the timeout passes
- **THEN** nothing is marked, step 6 stays ⏳, and the waiting `ask` exits 1
NEW

### Requirement: The journal is the record
Every mark SHALL be appended to `journal.jsonl` (never rewritten) with time, step, mark, actor session and its id,
plan sha256, a **fingerprint of the step's content** (`sfp` — the sha256 of the step's parsed content as canonical
JSON), proof or reason. A mark counts under the agreement whose sha it carries; after the plan is edited and the
person agrees again, a mark of a step whose content the edit did not change counts under the new agreement too — by
its fingerprint — while a mark of a step whose text was edited (or of a step that no longer exists under the same
content) does not. `aia playbook show <name>` prints the table with the current mark of each step, the agreement state,
and what waits for whom; `aia playbook ls` lists plans with their state (draft, agreed, running, stopped, done).

#### Scenario: show
- **WHEN** steps 1, 2 are ✅, 3 is ▶
- **THEN** `show` prints the table with ✅ ✅ ▶ ⏳, "agreed by alice · terminal · <time>", "running: step 3 (devops)"
NEW

#### Scenario: an edit re-agreed keeps the marks it did not touch
- **WHEN** steps of a running plan are ✅ and ⏭, a later step's text is edited, and the person `/playbook agree`s the new content
- **THEN** the untouched steps stay ✅/⏭ with their proofs (their `sfp` matches), the plan is running again from where
  it stopped, and its next ⏳ step starts without redoing anything
NEW. Test: `tests/test_plan_blocks_run.py` (Run.test_an_edit_reagreed_resumes_where_it_stopped)

#### Scenario: an edited step loses its mark
- **WHEN** a ✅ step's own text is edited and the person `/playbook agree`s again
- **THEN** that step is ⏳ with an empty proof again; the other steps are untouched
NEW. Test: `tests/test_plan_blocks_run.py` (Run.test_an_edit_reagreed_resets_the_edited_step)

### Requirement: A Confirm step asks for the go at its start
A step with `Confirm` = `yes` SHALL start only after the person's go for this run: given in the terminal (`/playbook agree <name>
<n>` on a session's step) or asked by `start` itself through the bridge's owner confirmation; without it `start` is
refused with how to give it. One go — one run: after a `fail` round the next start needs a new go. A go belongs to the
exact digest it was given for: after an edit and a fresh agreement a Confirm step needs a new go, even when its own
text did not change.

#### Scenario: a rollout step
- **WHEN** devops runs `aia playbook start delivery 3` (Confirm yes) and the person has not given the go
- **THEN** code 1 "step 3 needs the person's go at its start — the person: /playbook agree delivery 3", or with the bridge the button is posted and the step starts on ✅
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
`aia playbook watch` (one pass, for a timer) SHALL tell, once per run of a step, the curator — else the person — about every
▶ step running longer than its `Within` (else `playbook.step_within`).

#### Scenario: overdue
- **WHEN** step 1 (`Within` 1h) was started 61 minutes ago
- **THEN** one pass tells the curator once; the next pass says nothing new
NEW

### Requirement: A plan may be written as blocks
A plan file with a fenced ```` ```plan ```` block SHALL be read as a **block plan** (design: "Grammar"): `step <id>
[confirm]` blocks with `who:`, `after:`, `within:` and the sections `require`, `do`, `ensure` (required), `else`
(required: `fix <N>` — at most N rounds of fixing this same step | `rollback (<how>)` | `stop` | `run <recovery id>`),
applied when `ensure` is not met; a failed `require` stops the step (nothing was done); `if <id>: <condition>` with `then` and an
optional `otherwise` body; `for <var> in <list>:`; `recovery <id>`; `noreturn <step id>`. A file without such a block is
a table plan, read exactly as before. A block plan SHALL have a `## Proposal` with Why, What changes, What does not
change, Risks and Rollback, each with text; it is part of the agreed content.

#### Scenario: a step block is parsed
- **WHEN** a block plan has `step switch confirm` with `who: ops`, `after: preflight`, an `ensure` and `else run switch-back`
- **THEN** `check` accepts it; `show` lists `switch` (ops, after preflight, Confirm, else → switch-back)
NEW

#### Scenario: a step without a result
- **WHEN** a step has no `ensure`, or its `ensure` has no number, link, `command` or state word
- **THEN** `check` says "step switch: 'ensure' cannot be checked — …", code 1
NEW

#### Scenario: a block plan without a proposal
- **WHEN** the `## Proposal` section lacks "Risks"
- **THEN** `check` says "proposal: no Risks", code 1
NEW

### Requirement: Loops are unrolled before the agreement
A `for <var> in <list>:` body SHALL be copied once per item before `check`, with `${<var>}` replaced; a step `<id>` in it
becomes `<id>[<item>]`, each with its own marks and handover. `after: <id>` of a loop step means all its iterations. An
empty list is a `check` error.

#### Scenario: confirm in a loop
- **WHEN** `step gateway confirm` is inside `for gw in gw-1 gw-2:`
- **THEN** each of `gateway[gw-1]`, `gateway[gw-2]` needs its own go; with `for gw in gw-1 gw-2 confirm:` one go at the
  first iteration covers both in this run
NEW

#### Scenario: one step per gateway
- **WHEN** `for gw in ${GATEWAYS}:` with `GATEWAYS=gw-1 gw-2` holds `step gateway`
- **THEN** the plan has `gateway[gw-1]` and `gateway[gw-2]`; `accept` (after `gateway`) is ready only when both are ✅
NEW

### Requirement: A condition is decided once by its actor, with a proof
`aia playbook decide <plan> <if id> yes|no --proof "<…>"` (or, when the `if`'s actor is a person, `/playbook agree
<plan> <if id> yes|no` from their own prompt, or in the chat — the waiting session raises `aia playbook ask <plan> <if id>` and the two
buttons of the confirmation are the answer: a pressed ❌ decides `no`, no answer before the timeout decides nothing)
SHALL be accepted only from the `if`'s actor, only when its `after`
are done, once per agreement; the decision is journaled. The steps of the branch not taken are marked skipped and count
as done for `after` and for the end of the plan; the steps of the branch taken become ready as usual. An `if` whose
condition is not checkable is a `check` error.

#### Scenario: nothing to carry over
- **WHEN** `if carried` (actor ops) is decided `no --proof "test -f … exits 1"`
- **THEN** `carry-opt` is skipped, `switch` (after preflight, carry-opt) becomes ready and ops is told once
NEW

#### Scenario: a second answer
- **WHEN** `decide … carried yes` after it was decided `no`
- **THEN** code 1, "carried was decided no at <time>"
NEW

#### Scenario: a person's condition answered in the chat
- **WHEN** the waiting session raises `aia playbook ask ship-now carried` and the person presses ❌
- **THEN** `carried` is journaled `decide` `no` with `via: "chat"`, the then-branch is skipped, the otherwise-branch
  becomes ready, and the ask exits 0 (a press of no is an answer)
NEW

#### Scenario: a person's condition unanswered
- **WHEN** the timeout of that ask passes with no press
- **THEN** nothing is journaled, `carried` stays ⏳, and the ask exits 1
NEW
### Requirement: A failure may run a recovery step
`else run <recovery id>` SHALL, when its step fails, make that recovery step ready and hand it to its actor; a recovery
step is never ready otherwise and is not needed for the end of the plan. When a recovery step is done the plan is
stopped (rolled back) and the curator, else the person, is told. `check` refuses `run` to an id that is not a recovery,
and after a `noreturn <step>` marker refuses `else rollback` on the steps that follow it.

#### Scenario: switch fails
- **WHEN** `switch` (else run switch-back) is failed with `--why "check red"`
- **THEN** `switch-back` is ready for its actor; when it is ✅ the plan is ⛔ "rolled back by switch-back: check red"
NEW

### Requirement: A concept and the values of a case
`aia playbook new <name> --concept <path> --values <path>` SHALL record the two paths (not copies). The plan is the concept
with `${NAME}` replaced by the values (`NAME=value` lines, `#` comments); `$${…}` is a literal. `check` SHALL refuse an
unexpanded `${…}`, a value the concept does not use, a malformed values line and a missing file. `show` SHALL print the
expanded plan — the real names and addresses — while the plan is not agreed (and always with `--full`), then each
source path with its sha256; a running plan shows the marks.

#### Scenario: a typo in the values
- **WHEN** the values say `NEW_IPP=203.0.113.5` and the concept uses `${NEW_IP}`
- **THEN** `check` says "unexpanded ${NEW_IP}" and "value NEW_IPP is not used by the concept", code 1
NEW

### Requirement: A case folder is agreed with its README
`aia playbook new [<name>] --case <dir>` and `aia playbook render --case <dir>` SHALL read a case folder: `<dir>/values.env` (with
the `# concept: <path>` line naming its concept) and `<dir>/README.md` (why, the person's decisions, the window, links).
The plan's name defaults to the folder's name without a `YYYYMMDD-HHMM_` prefix. The agreement is the digest of the
three files in the order concept, values, readme, with their paths, plus the include entries after them (a pair without
a README and without includes digests as before); an edit
of the README withdraws the agreement and `show` names it; `result.md`, written after the work, is not part of it.
`show` and `render` print the README above the expanded plan and the paths of all agreed files with their sha256 below. `check`
refuses a case without `values.env`, without the concept line, or without `README.md`.

#### Scenario: the window moves in the README
- **WHEN** case `runs/20261130-1900_app-to-b` is agreed and its README's window is edited
- **THEN** `show app-to-b` prints "not agreed: readme …/README.md changed after the agreement of <time>"
Test: `tests/test_plan_blocks_run.py` (Case)

### Requirement: A concept may include shared fragments
A concept SHALL be allowed directive lines `# include: <path>`: the text of that file is spliced in at the place of the
directive, before the values of the case are substituted, so a fragment is parameterized by `${NAME}` of the case and
names used only by fragments do not count as unused values. Path resolution SHALL be the one of `# concept:` — relative
to the root of the git repository of the file that carries the directive, else to its directory, and without git to the
working directory. An `# include:` inside an included file SHALL be a `check` problem (depth is 1, so cycles are
impossible by construction). A missing included file SHALL make `check` refuse the plan and `show` print it as MISSING.
The included files SHALL join the agreement as `include` entries after concept, values and README, in the order the
directives appear, and an edit of a fragment SHALL withdraw the agreement of every case whose concept includes it.
Because the directive line starts with `#`, a plugin version without includes (and a plan read as plain text) ignores
it as a comment — the agreed text stays valid, only without the fragment.

#### Scenario: a fragment of shared access checks
- **WHEN** concept `app-move.md` has `# include: work-plans/preflight-access.md` inside its ```plan fence
- **THEN** `show app-to-b` prints the fragment's steps in place, its `${OLD}`/`${NEW}` of the case, and the file table lists `include|work-plans/preflight-access.md` with its sha256
NEW

#### Scenario: a fragment includes another
- **WHEN** `preflight-access.md` itself has an `# include:` line
- **THEN** `check` refuses: "include … itself includes … — depth is 1"
NEW

#### Scenario: a plan without includes digests as before
- **WHEN** a concept without any `# include:` line is expanded for a case
- **THEN** its digest is the same string as before includes existed (a pinned reference)
Test: `tests/test_plan_blocks_run.py` (Include)
