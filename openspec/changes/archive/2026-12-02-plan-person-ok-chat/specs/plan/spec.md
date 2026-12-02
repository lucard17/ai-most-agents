# Plan — delta for `plan-person-ok-chat`

## MODIFIED Requirements

### Requirement: The tool hands the work over
When a step becomes ✅, the tool SHALL wake every actor whose step now has all its `After` done, with
"plan <name>, step <n> «<step>» is yours — `aia plan start <name> <n>`": through the bridge inbox when installed,
else into the session's pane or by resuming the background session (as `idle` and `restart` deliver); an actor that is
not running is started by its return recipe, or for a role by `aia tab bg <role>`. A person's step and every ⛔ go to the
person: a question with buttons through the bridge, else a line in the plan owner's session. A person's step is marked by
the person, the same way as an agreement — in the terminal (`/agree <name> <step>` typed there, with the person's words
as the proof) or in the chat (`aia plan ask <name> <step>` raised by the waiting session → `aimost confirm`; the proof
is `chat: ok from <person>`). The waiting call writes the mark into the journal the plan has, so a plan running on a
machine where the person has no session is marked on the machine its journal lives on; the bridge itself writes into
no plan store. A press of no marks nothing (the step stays ⏳ until the person is ready), and so does an answer that
did not come before the timeout; if the plan was edited while the person was asked, nothing is written. A session
cannot mark a person's step on its own. When the last step is ✅ the plan is done and the person is told once.

#### Scenario: parallel steps meet
- **WHEN** steps 1 and 2 are ✅ and step 3 (`devops`, after 1, 2) is ⏳
- **THEN** `devops` gets "plan delivery, step 3 … is yours" once, at the moment the second of them is done

#### Scenario: the person's ok reaches a plan running on another machine
- **WHEN** a plan's journal lives on the executor's machine, the person has no session there, and the waiting session
  runs `aia plan ask app-back 6`; the person presses ✅ in the chat
- **THEN** `journal.jsonl` on the executor's machine gains `done` with the person as author and `via: "chat"`,
  and `show` there prints step 6 ✅

#### Scenario: declined or expired
- **WHEN** on an open `aia plan ask app-back 6` the person presses ❌, or the timeout passes
- **THEN** nothing is marked, step 6 stays ⏳, and the waiting `ask` exits 1

### Requirement: A condition is decided once by its actor, with a proof
`aia plan decide <plan> <if id> yes|no --proof "<…>"` (or, when the `if`'s actor is a person, `/agree <plan> <if id>
yes|no` from their own prompt, or in the chat — the waiting session raises `aia plan ask <plan> <if id>` and the two
buttons of the confirmation are the answer: a pressed ❌ decides `no`, no answer before the timeout decides nothing)
SHALL be accepted only from the `if`'s actor, only when its `after`
are done, once per agreement; the decision is journaled. The steps of the branch not taken are marked skipped and count
as done for `after` and for the end of the plan; the steps of the branch taken become ready as usual. An `if` whose
condition is not checkable is a `check` error.

#### Scenario: nothing to carry over
- **WHEN** `if carried` (actor ops) is decided `no --proof "test -f … exits 1"`
- **THEN** `carry-opt` is skipped, `switch` (after preflight, carry-opt) becomes ready and ops is told once

#### Scenario: a second answer
- **WHEN** `decide … carried yes` after it was decided `no`
- **THEN** code 1, "carried was decided no at <time>"

#### Scenario: a person's condition answered in the chat
- **WHEN** the waiting session raises `aia plan ask ship-now carried` and the person presses ❌
- **THEN** `carried` is journaled `decide` `no` with `via: "chat"`, the then-branch is skipped, the otherwise-branch
  becomes ready, and the ask exits 0 (a press of no is an answer)

#### Scenario: a person's condition unanswered
- **WHEN** the timeout of that ask passes with no press
- **THEN** nothing is journaled, `carried` stays ⏳, and the ask exits 1
