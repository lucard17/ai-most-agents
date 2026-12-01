# plan — delta: plan blocks

## ADDED Requirements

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
`aia plan decide <plan> <if id> yes|no --proof "<…>"` (or, when the `if`'s actor is a person, `/agree <plan> <if id>
yes|no` from their own prompt) SHALL be accepted only from the `if`'s actor, only when its `after`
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
`aia plan new <name> --concept <path> --values <path>` SHALL record the two paths (not copies). The plan is the concept
with `${NAME}` replaced by the values (`NAME=value` lines, `#` comments); `$${…}` is a literal. `check` SHALL refuse an
unexpanded `${…}`, a value the concept does not use, a malformed values line and a missing file. `show` SHALL print the
expanded plan — the real names and addresses — while the plan is not agreed (and always with `--full`), then each
source path with its sha256; a running plan shows the marks.

#### Scenario: a typo in the values
- **WHEN** the values say `NEW_IPP=203.0.113.5` and the concept uses `${NEW_IP}`
- **THEN** `check` says "unexpanded ${NEW_IP}" and "value NEW_IPP is not used by the concept", code 1
NEW

## MODIFIED Requirements

### Requirement: Only the person agrees, to exact content
A plan SHALL become agreed only by the person: in the terminal by typing `/agree <name>` (applied by the
`UserPromptSubmit` hook from the person's own prompt — a prompt that starts with the command; a message of another
session is never a command), or in the chat by the bridge's owner confirmation (`aia plan ask <name>` → `aimost confirm`,
when the bridge is installed). `/plan` is Claude Code's own command, so the person's command is `/agree`. The agreement
records the **digest of the content**, who, how (`terminal` | `chat`) and when, into the journal. The digest is the
sha256 of `plan.md`; for a concept + values pair it is the sha256 of `concept\t<path>\t<sha256>\nvalues\t<path>\t<sha256>\n`
(fixed order, with the paths), and the record keeps both file digests. A plan whose current digest differs from the
agreed one is **not agreed** — any edit of either file withdraws the agreement until the person agrees again; `aia plan
show` says so and names the file that changed (one concept edited withdraws the agreement of every case built on it). A
session can neither write an agreement itself (`aia plan` has no such command) nor make an edited plan count as agreed.

#### Scenario: an edit after the agreement
- **WHEN** a plan is agreed, and then a step is added to `plan.md`
- **THEN** `show` prints "not agreed: changed after the agreement of <time>", and `start` of any step is refused
NEW

#### Scenario: the concept is edited
- **WHEN** two cases `app-to-b` and `app-back` use the concept `app-move.md`, both agreed, and the concept is edited
- **THEN** `show` of each prints "not agreed: concept …/app-move.md changed after the agreement of <time>"; `start` is refused in both
NEW
