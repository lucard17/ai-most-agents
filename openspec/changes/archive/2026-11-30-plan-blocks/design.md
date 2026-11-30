# Design: plan blocks

## Context

D13 made the agreed plan a Markdown table: one row per step, the agreement is the sha256 of the file. The format is
strict on purpose — what is read is what is agreed, and the tool can refuse anything outside it. Live plans of host work
(an application moved between hosts, a database moved by a file copy) broke the table: a step needs preconditions, a
list of actions, a checkable result and a way back. Plans are now reviewed in a merge request before the agreement, and
the same kind of work repeats with other hosts. This change keeps every guarantee of D13 and widens what a plan can say.

## Goals / non-goals

Goals: a step as a block; conditions, loops and recovery branches the tool understands; a reusable concept plus the
values of one case; the agreement covers exactly the files reviewed; the person reads the expanded plan before agreeing.

Non-goals: the tool does not run commands or evaluate conditions itself (D13: actors do the work, the tool keeps the
order and the record); no general programming language (no variables assigned at run time, no `while`, no arithmetic);
no conditions on live metrics; no storage of plans in a repository by the tool (a plan points to files, wherever they
live).

## The file

A block plan is Markdown. The agreed content is the whole file (or both files of a pair), not only the code block.

````markdown
# Plan: move the app from ${OLD} to ${NEW}
Goal: the app runs on ${NEW}; nothing points to ${OLD_IP}
Curator: ops-curator

## Proposal
**Why.** …  **What changes.** …  **What does not change.** …  **Risks.** …  **Rollback.** …

```plan
step preflight
  who:     ${EXECUTOR}
  within:  10m
  require  ${NEW} is up; the app's containers there are stopped
  do       ${MOVE} verify
  ensure   `${MOVE} verify` exits 0
  else     stop

if carried: `ssh ${OLD} test -f /opt/app/.deployed-after-leave` exits 0
  who:     ${EXECUTOR}
  after:   preflight
  then
    step carry-opt
      do       rsync /opt/app from ${OLD} to ${NEW}
      ensure   `diff -r` of the two trees is empty
      else     fix 1

step switch            confirm
  who:     ${EXECUTOR}
  after:   preflight, carry-opt
  do       ${MOVE} go
  ensure   `${MOVE} check` exits 0; ${OLD_IP} in the proxy config — 0
  else     run switch-back

for gw in ${GATEWAYS}:
  step gateway
    who:     ${EXECUTOR}
    after:   switch
    do       on ${gw}: upstreams ${OLD_IP} → ${NEW_IP}, `nginx -t`, reload
    ensure   ${OLD_IP} in the file on ${gw} — 0; a request through ${gw} returns 307
    else     fix 2

noreturn accept
step accept
  who:     ${EXECUTOR}
  after:   gateway
  ensure   `verify after` shows no red line
  else     run move-back

recovery switch-back
  who:     ${EXECUTOR}
  do       ${MOVE} rollback
  ensure   the app answers on ${OLD}
  else     stop

recovery move-back
  who:     ${EXECUTOR}
  do       the same move from ${NEW} to ${OLD}
  ensure   `verify` on ${OLD} exits 0
  else     stop
```
````

### Grammar

Indentation-based, two spaces per level; one statement per line; continuation lines of a section are indented deeper
than its keyword. Keys are fixed and English; text is free and in any language.

- `step <id> [confirm]` — `<id>`: `[a-z][a-z0-9-]*`, unique. Fields: `who:` (required), `after:` (ids, comma-separated;
  an id of a loop step means all its iterations; an id inside an `if` that was decided "no" counts as done), `within:`
  (`30m`, `2h`, `1d`), sections `require` (preconditions — the actor checks them before acting; not met → the step is
  **stopped**, never `else`: nothing was done, there is nothing to fix or undo), `do` (actions), `ensure` (required: the
  checkable result — the same rule as "Done when" in D13), `else` (required; what happens when `ensure` is not met):
  - `fix <N>` — the actor fixes **this step** and checks again, at most N rounds, then stop. N is a count of rounds, not
    a step: there is no jump to another step (a jump is `run`);
  - `rollback (<how>)` — the actor undoes this step, then stop;
  - `stop`;
  - `run <recovery id>` — a recovery step takes over.
- `if <id>: <condition>` — a decision point. The condition must be checkable (the same rule as `ensure`), or a question
  to the person when `who:` is a person ("is the window now?"); the person decides by `/agree <plan> <if> yes|no` from
  their own prompt, as for a person's step. Fields `who:` and `after:` as in a step; then `then` with a nested body, optionally `otherwise` with a nested body. Steps inside are
  ordinary steps; inside a branch the steps of that branch wait for the decision.
- `for <var> in <list>:` — unrolled before anything else: one copy of the body per value, `${<var>}` replaced; a step
  `gateway` becomes `gateway[gw-1]`, `gateway[gw-2]`, …, each with its own marks. The list is a value of the case
  (space- or comma-separated), or a literal list in the concept — for what does not change from case to case (service
  names); hosts and addresses come from the values (a convention for the authors; the tool cannot tell a host from a
  name). An empty list is a `check` error. `confirm` on a step inside a loop asks for the go **per iteration**;
  `for <var> in <list> confirm:` asks once for the whole loop — the go given at the start of its first iteration covers
  the others of this run.
- `recovery <id>` — a step that runs only when a step's `else run <id>` sends there; otherwise it is never ready and not
  required for the end of the plan. After a recovery step is done the plan is **stopped** (rolled back) and goes to the
  person, as `rollback` does now.
- `noreturn <step id>` — a marker: once that step has started, the steps after it that say `else rollback (…)` are
  refused by `check` (the way back past this point is a `recovery`, not a local undo). It is documentation the tool
  enforces at `check`, not at run time.

`Curator:`, `Actors:`, `Goal:` and the `# Plan:` title keep their D13 meaning. A file with a ```` ```plan ```` block is a
block plan; without one — a table plan, parsed exactly as now.

### Proposal header

A block plan SHALL have a `## Proposal` section with the five bold labels (Why, What changes, What does not change,
Risks, Rollback), each with text. In a pair, the concept carries the proposal of the kind of work; the values file may
add the case's own reasons as comments. Both are in the agreed content.

## Concept + values

- Values file: `NAME=value` lines, `#` comments, blank lines; names `[A-Z][A-Z0-9_]*`; a value may be quoted; no shell
  expansion. Comments carry the case: why this case, the person's decisions, the window — they are part of what the
  person agrees to.
- `aia plan new <name> --concept <path> --values <path>` records `{"concept": <abs path>, "values": <abs path>}` in
  `{data}/plans/<name>/source.json`. No copy: the tool reads the files each time, so the agreement is of the files the
  merge request reviewed, and an edit of the concept withdraws the agreement of every case using it.
- Expansion: `${NAME}` → value; `${var}` of a `for` → the item; `$${…}` → a literal `${…}`. One pass, no recursion.
  `${PLAN}` is built in — the name of the case (a person's step: `ensure "ok" from alice: /agree ${PLAN} ci-var`); the
  values may not set it.
- `check` refuses: an unexpanded `${…}` after expansion; a value the concept does not use; a value file that is not
  `NAME=value`; a missing file.
- `show` prints the **expanded** plan, then the sources: each path and its sha256, so the person can compare with
  `sha256sum` of the merged files.

## The agreement

- Table plan / single block file: as now — sha256 of `plan.md`.
- Pair: sha256 of the text `concept\t<path>\t<sha256>\nvalues\t<path>\t<sha256>\n` — fixed order, with the paths. Moving
  either file, or editing it, changes the digest.
- `show` on a changed pair names which file changed since the agreement (the journal's agreement record keeps both
  digests).

Alternative considered — the agreement of the expanded text only: rejected, because then an edit of the concept that
happens to expand to the same text would keep the agreement, and the merge request's files and the agreed thing would
be two different objects. With the pair digest "what was reviewed is what was agreed" holds literally; the expanded text
is a deterministic function of it.

## Running

- Step addresses: an id (`preflight`), a loop step (`gateway[gw-2]`), a recovery (`switch-back`). Table plans keep numbers.
- `aia plan decide <plan> <if id> yes|no --proof "<…>"` — only the `if`'s actor, only when its `after` are done, once per
  agreement. Journal record `{"ev": "decide", "if", "value", "proof"}`. "no" marks the `then` steps as skipped (and makes
  `otherwise` ready); "yes" the reverse. A skipped step counts as done for `after` and for the end of the plan.
- `else run <recovery>`: the failing actor marks `fail … --why`; the tool makes the recovery step ready and hands it over.
- `require` is checked by the actor; a failed precondition is `fail --why "require: …"` and follows `else`.
- Everything else as in D13: start/done/fail/stop, proofs, handover once, curator marks, `Within`, `Confirm`, `watch`.

## Parsing in the tool

A new module `plan_blocks.py` parses the block into the same step dicts `plan_format` produces (num → id, plus
`kind: step|recovery`, `branch: (if id, then|otherwise)`, `require`, `do`), so `plan_store.fold`, handover and the CLI
work on one shape. `plan_format.parse` dispatches on the ```` ```plan ```` block. Expansion and the pair digest live in
`plan_source.py`.

## Risks / trade-offs

- An actor answers `if`: the tool cannot verify the condition itself. The proof is required and journaled; a wrong answer
  is visible to the curator and the person. Same trust model as `done --proof`.
- Indentation errors: `check` reports the line; `show` prints the parsed structure, not the raw text, so a step nested by
  mistake is visible before the agreement.
- Reference mode: a plan breaks if its files move (a repository is checked out elsewhere). That is the intended safety —
  the agreement is withdrawn and `show` says which file is missing.

## Settled in review (the first customer's two plans)

- `fix <N>` keeps its D13 meaning — rounds of the same step; read as "fix step N" it was ambiguous, so the grammar says
  it in words and a jump is only `run <recovery>`.
- A failed `require` stops the step; `else` is only for a failed `ensure`.
- `confirm` in a loop: per iteration by default, once per loop with `for … confirm:`.
- An `if` may be decided by the person (`/agree <plan> <if> yes|no`).
- Literal lists in a concept: allowed, for what does not change between cases.
