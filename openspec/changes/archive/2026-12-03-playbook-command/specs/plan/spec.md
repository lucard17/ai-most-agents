# plan — delta: playbook-command

The capability is renamed **playbook** when this change is archived (`specs/plan/` → `specs/playbook/`); the delta
below is written against the requirement names as they live now. The rename of the surface is one new requirement;
requirements quoted here carry the new command names in their text at archive time — their meaning is unchanged.

## ADDED Requirements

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

## MODIFIED Requirements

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
