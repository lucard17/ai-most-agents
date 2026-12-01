## MODIFIED Requirements

### Requirement: The journal is the record
Every mark SHALL be appended to `journal.jsonl` (never rewritten) with time, step, mark, actor session and its id,
plan sha256, a **fingerprint of the step's content** (`sfp` — the sha256 of the step's parsed content as canonical
JSON), proof or reason. A mark counts under the agreement whose sha it carries; after the plan is edited and the
person agrees again, a mark of a step whose content the edit did not change counts under the new agreement too — by
its fingerprint — while a mark of a step whose text was edited (or of a step that no longer exists under the same
content) does not. `aia plan show <name>` prints the table with the current mark of each step, the agreement state,
and what waits for whom; `aia plan ls` lists plans with their state (draft, agreed, running, stopped, done).

#### Scenario: show
- **WHEN** steps 1, 2 are ✅, 3 is ▶
- **THEN** `show` prints the table with ✅ ✅ ▶ ⏳, "agreed by alice · terminal · <time>", "running: step 3 (devops)"
NEW

#### Scenario: an edit re-agreed keeps the marks it did not touch
- **WHEN** steps of a running plan are ✅ and ⏭, a later step's text is edited, and the person `/agree`s the new content
- **THEN** the untouched steps stay ✅/⏭ with their proofs (their `sfp` matches), the plan is running again from where
  it stopped, and its next ⏳ step starts without redoing anything
NEW. Test: `tests/test_plan_blocks_run.py` (Run.test_an_edit_reagreed_resumes_where_it_stopped)

#### Scenario: an edited step loses its mark
- **WHEN** a ✅ step's own text is edited and the person `/agree`s again
- **THEN** that step is ⏳ with an empty proof again; the other steps are untouched
NEW. Test: `tests/test_plan_blocks_run.py` (Run.test_an_edit_reagreed_resets_the_edited_step)

### Requirement: A Confirm step asks for the go at its start
A step with `Confirm` = `yes` SHALL start only after the person's go for this run: given in the terminal (`/agree <name>
<n>` on a session's step) or asked by `start` itself through the bridge's owner confirmation; without it `start` is
refused with how to give it. One go — one run: after a `fail` round the next start needs a new go. A go belongs to the
exact digest it was given for: after an edit and a fresh agreement a Confirm step needs a new go, even when its own
text did not change.

#### Scenario: a rollout step
- **WHEN** devops runs `aia plan start delivery 3` (Confirm yes) and the person has not given the go
- **THEN** code 1 "step 3 needs the person's go at its start — the person: /agree delivery 3", or with the bridge the button is posted and the step starts on ✅
NEW
