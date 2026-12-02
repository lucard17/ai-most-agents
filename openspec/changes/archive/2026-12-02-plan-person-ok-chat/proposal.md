# Change: the person's answer reaches the plan it waits for

## Why

A plan lives where its journal lives: `aia plan new --case` on an executor's machine stores it there, and a person's
step is marked by `/agree <name> <step>` typed in the terminal — which only works where a session of the person runs.
A live plan ran on a remote executor's machine with a person's step; the person had no
session there, and the chat answer did not help: the bridge's plan answer sink writes into the plan storage on the
machine the bridge lives on — a remote plan's journal has no path to it. The owner of the step could not confirm it by
any route; marking it under another actor was refused by the person. Requested by the maintainer's bridge-maintainer
session on the maintainer's word of 01.12 ("must be fixed"); the aia/bridge boundary agreed with it.

## What changes

- `aia plan ask <name> <n>` — for a step (or `if` id) whose actor is a person: the waiting call asks through the
  bridge's owner confirmation (`aimost confirm --spec`, `--timeout` = `plan.ask_timeout`) and writes the answer into
  **this** journal itself — `done` `via "chat"` with the person as author (the same record `/agree <name> <n>` makes),
  or `decide yes|no` for a condition (the two buttons are the answer; a pressed **no** is a real answer). The writer is
  the one who waits, so a remote executor's plan is marked on the machine its journal lives on, the bridge writes into
  no plan store, and the answer needs no addressing.
- Pressed no marks nothing for a step (it stays ⏳ until the person is ready); a no answer to a condition decides `no`;
  an expired ask marks nothing in both cases.
- If the plan was edited while the person was asked, the mark is not written (the freshness rule `aia plan ask <name>`
  already has).
- The bridge changes nothing and no answer sink is touched. On the maintainer's decision of 01.12 this stays the route for
  **local** plans (the role's home); work shared between machines will live on the ai-plan **server** as server plans
  (a separate change, with `ai-plan` and the bridge) — shared window plans will not live on one machine and will be
  confirmed through the server, so the async `ref`-addressing once considered for a "second wave" is not pursued.

## Out of scope

- Server plans (the shared-space direction of 01.12 — a separate change across `aia`, `ai-plan` and the bridge).
- The bridge's own plan answer sink (the `ai-most` side) — not this repository.
- The agreement of the plan (`aia plan ask <name>`), Confirm steps' go — as they are.

## Impact

- Spec `plan`: "The tool hands the work over", "A condition is decided once by its actor" (delta).
- Code: `src/aia/plan.py` (`ask_step`, its wiring); no store/format change; `skills/agreed-plan/SKILL.md` names the
  new form; six mutation lines — plus nine pre-existing lines re-pinned to the current source (their patterns rotted
  since carry-marks; unnoticed because CI never reaches the mutation step).
