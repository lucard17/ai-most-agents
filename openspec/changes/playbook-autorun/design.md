# Design: playbook-autorun

## Context

The agreement today is per run (a case = concept + values + README + files; D13–D16, D20, D23): `approve` record with the
digest, the fold counts marks only under the current agreement. A concept has no agreement of its own. Persons are
`playbook.people`, actors are sessions/roles; who started a mark is `by` (and `as`, D22).

## Decisions (proposed — the maintainer approves)

### The `autorun:` block lives in the concept
```
autorun:
  by:     l17-devops, ep-devops
  values: HOST in (host-a, host-b); SERVICE in (api, worker); REASON any
  limit:  3 per 1d
```
- `by:` — the actors (sessions / roles / bot usernames) that may create a run that starts by itself.
- `values:` — every value the concept uses must be bounded: `NAME in (a, b, …)`, `NAME matches /regex/` (full match), or
  `NAME any` (explicit). A value not named → the block is invalid (`check` refuses): an unbounded value is the hole.
- `limit:` — at most N runs started by autorun per period (`1h`, `1d`, `7d`), counted from the journal of autoruns of this
  concept, sliding window.
- Being in the concept, the block is part of what the person reads and agrees to; editing it withdraws the standing agreement.

### The standing agreement
- `/playbook agree concept <name>` — typed by the person (the prompt hook applies it, as every agreement; no command writes it).
  `<name>` — the concept's folder name for `<dir>/plan.md`, else the file name without `.md`; `aia playbook concepts` lists
  the known ones with their status.
- Before agreeing, `aia playbook show concept <name>` prints the concept expanded with placeholders, the `autorun:` block, the
  includes and the files beside it; `check` must pass (the block valid, every value bounded).
- Its digest: the concept file, its includes, its `concept-file:` entries (D23) — the same keys and v2 rules as a run, minus
  values / README / case files. Stored per concept in the data dir (`concepts/<sha of realpath>.json`: path, digest, by, t).
- Withdrawn when the digest changes (an edit of the concept, an include, a script beside it) or by `/playbook agree concept
  <name> off`.

### A run started by autorun
`aia playbook new --case <dir>` (or `--concept … --values …`) by a caller listed in `by:`:
1. the concept has a current standing agreement;
2. every value is within the bounds (exact string compare after the values are parsed);
3. the limit is not reached;
4. `check` of the run passes.
Then `new` writes `approve` with `via: autorun`, `by: <the person of the standing agreement>`, `standing: <its digest>`,
`started_by: <caller>`, and the run is agreed — the caller starts its steps at once. Any failed condition → the run is a draft,
`new` prints the reason and exits 0 (the run exists; the person may agree it as usual). The check runs under the playbook
lock (D22) so two simultaneous triggers cannot both pass the limit.

### Persons inside
A person's step, a Confirm step's go, a person's condition — unchanged: they wait for the person. `check` warns when a
concept with `autorun:` has person steps ("this playbook stops for a person at step N").

### What the person sees
After an autorun start, one notice to the person (the bridge if any, else the log): "playbook <run> started by autorun (<caller>,
values …)". `show` / `ls` mark the run `autorun by <caller>`; the agreement line says `agreed by autorun (standing agreement of
<person> @<digest8>)`.

### Mattermost
The plugin (`playbook-mattermost`) shows concepts with their standing agreement and the autorun runs; the standing agreement
there is a person's act like any agreement (non-bot, web session). One paragraph added to that spec.

## Open questions (the maintainer answers before the «да»)

1. **Values not named in the block:** refuse the block (as proposed) — or treat them as `any`?
2. **Notice to the person after each autorun start:** always (proposed), only on failure/stop, or never?
3. **A run outside the bounds:** stays a draft waiting for the person (proposed) — or is it refused outright, nothing created?
