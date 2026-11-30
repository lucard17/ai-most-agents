# Plan blocks: an agreed plan written as pseudocode with conditions, loops and branches

## Why

The first format of an agreed plan (D13) is one strict Markdown table: a step is one row. Real infrastructure work does
not fit a row: a step has preconditions, actions on several hosts, a checkable result and a way back, and in a cell they
run together. The maintainer did not accept the table for such work, and reviewing plans in a merge request — where they
are now reviewed before the agreement — is hard when the diff is a table.

Two more needs come from live plans:
- **the same kind of work repeats** (move an application from one host to another, move a database): the order of the
  work is the same, only the hosts, addresses and window differ. A reusable plan with placeholders plus the values of one
  case avoids writing the plan again and keeps addresses out of the reusable part;
- **work branches**: "if a rollout happened on the old host after we left it — carry its files over first", "for each
  gateway — the same change with its own check", "past this step there is no rollback, only the reverse move".

## What changes

- A plan may be written as **blocks**: a fenced ```` ```plan ```` block of `step` blocks (`who`, `after`, `within`,
  `confirm`, `require`, `do`, `ensure`, `else`), with `if` (a checkable condition, decided once and journaled), `for`
  (unrolled into one step per value before the agreement) and `else` branches that start a recovery step.
- A **proposal header** (Why · What changes · What does not change · Risks · Rollback) is required in a block plan and is
  part of the agreed content.
- **Placeholders** `${NAME}`: a plan may be a pair — a reusable **concept** (with `${…}`, no addresses) and the **values**
  of one case (`NAME=value` lines with comments), two paths in any directories. `aia plan new <name> --concept <file>
  --values <file>` records the two paths — it does not copy them; the tool expands them deterministically; `show` prints
  the **expanded** plan (with the real hosts and addresses) — that is what the person agrees to, not the template.
- **The agreement stays the sha256 of what was read** (D13): of the plan file, or for a pair — of both files, in a fixed
  order with their paths. The person reviews the very files of the merge request, and the tool reads those files, not
  copies: an edit of the concept after the agreement withdraws it from every case built on it, and `show` names the file
  that changed. `check` refuses an unexpanded `${…}` and a value the concept does not use (a typo would silently aim a
  step at the wrong host).
- Steps are addressed by name (`aia plan start <plan> preflight`, `gateways[gw-2]` for a loop step); numbered table
  plans keep working unchanged.

## What does not change

- One agreement by the person (`/agree <name>` from their own prompt, or the bridge's owner button); no session can agree.
- A checkable result at every step (`ensure`); refusals outside the agreed plan, for another actor, before predecessors.
- Done only with a proof; the journal of marks; handover to the next actor; curator, thread, modes, `Within`, `Confirm`.
- The table format: a plan without a ```` ```plan ```` block is read as before.

## Risks

- A richer language is easier to get wrong: mitigated by `aia plan check` (unresolved `${…}`, unknown keys, an `if`
  without a checkable condition, an `else run` to no recovery step, cycles) and by `show` printing the expanded plan the
  person reads before `/agree`.
- Conditions decided by an actor, not by the tool: the tool does not run commands (D13); an `if` is answered by its actor
  with a proof (`aia plan decide`), journaled like a mark, and can be answered once.

## Rollback

The change is additive: a table plan is parsed by the same code as now. Reverting the change removes block plans; plans
already agreed in the block format cannot be continued by the old version (it refuses to parse them — nothing runs).
