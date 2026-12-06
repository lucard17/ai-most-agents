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
- `/playbook autorun <name>` — typed by the person (the prompt hook applies it, as every agreement; no command writes it).
  `<name>` — the concept's folder name for `<dir>/plan.md`, else the file name without `.md`; `aia playbook concepts` lists
  the known ones with their status.
- Before agreeing, `aia playbook show concept <name>` prints the concept expanded with placeholders, the `autorun:` block, the
  includes and the files beside it; `check` must pass (the block valid, every value bounded).
- Its digest: the concept file, its includes, its `concept-file:` entries (D23) — the same keys and v2 rules as a run, minus
  values / README / case files. Stored per concept in the data dir (`concepts/<sha of realpath>.json`: path, digest, by, t).
- Withdrawn when the digest changes (an edit of the concept, an include, a script beside it) or by `/playbook autorun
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

## Decisions after the design review (06.12; the three marked * confirmed by the maintainer)

The review of this design found ways for a bot to leave the bounds. They are closed as follows; these rules **override**
anything above that says otherwise.

1. **Values change parameters, never the structure (*).** In a concept with `autorun:`, a placeholder may stand only in `do`,
   `ensure` and `require`; one in `who`, `after`, `within`, `for`, `if`, `else`, `confirm`, a table cell other than Done-when,
   the title or the `autorun:` block makes `check` refuse. A bounded value (`in`, `matches`, `any`) must be of the safe alphabet
   `[A-Za-z0-9._:/@,=+-]` and spaces — no `` ` ``, `$`, `|`, `;`, `#`, quotes, newlines or other line separators; anything else
   is out of bounds. Additionally the parsed skeleton of the run (step ids, kinds, who, after, within, confirm, else, the
   number of steps) must equal the skeleton of the concept parsed with the placeholders unexpanded — a mismatch is out of
   bounds. `matches` is a full match.
2. **The run's folder holds only `values.env` (*).** A run started by autorun has no README and no files of its own (they
   would be written by the bot and never seen by the person); a README or any `file:` entry makes the run a draft. The reason
   of the run is given as a value (bounded like any) and is journaled.
3. **The limit and the decision are atomic per concept.** A lock and an append-only journal per concept
   (`concepts/<id>.lock`, `concepts/<id>.autoruns.jsonl`): inside one lock — count the window, check the bounds, write the
   run's `approve` and append to the concept's journal. Deleting a run folder does not reset the count. The limit counts runs
   **started by autorun** per concept; `limit:` is required; drafts made by autorun are limited too and the person gets one
   summary line per period for them, not one per draft.
4. **The same bytes are checked and recorded.** The bounds are checked on the bytes whose hash goes into the run's
   `approve`; the record stores the run's files and requires that the concept, includes and `concept-file:` hashes equal those
   of the standing agreement record (not only "a standing agreement exists").
5. **Only the latest standing agreement counts.** A standing agreement is valid only for the digest of the **latest** agreed
   version of the concept: agree v1, agree v2, revert to v1 → not valid (ABA). `off` is sticky for that digest. `off` does not
   stop runs already started — each run is stopped as any run (`aia playbook stop`).
6. **The person's command is its own verb.** `/playbook autorun <concept> [off]` (not `/playbook agree concept …`, which the
   current grammar reads as a step's ok). The hook's answer prints the concept's realpath and digest8. Two concepts with the
   same name → refused, naming both paths; a concept reached through a symlink → refused. The concept digest is computed on
   its own (concept, includes, files beside it), canonically, not derived from a run.
7. **Who may start (*).** Only a named bot session whose **role** (recipe / agent file, not the free-text title) is in `by:`;
   a person in `by:` is refused by `check`; a bare script has no identity and cannot start an autorun — a trigger wakes the
   bot's session through its inbox and the bot creates the run. On one machine this is procedural protection (one OS user);
   the Mattermost plugin will enforce it by account. Stated in the decision.
8. **The record says who did it.** `approve` of an autorun: `by: <the bot>`, `via: autorun`, `standing_by: <the person>`,
   `standing: <digest>`; the fold counts it as an agreement; show / ls / handover print "agreed by autorun (standing agreement
   of <person> @<digest8>), started by <bot>".
9. **The invariant is modified, not bypassed.** The spec delta MODIFIES "Only the person agrees": the one exception is a run
   inside a current standing agreement, written only by `new`; the skill's "there is no such command" is updated.
10. **Values are read once, strictly.** For an autorun, `values.env` with control characters or line separators other than
    `\n`, duplicate names or parse errors → draft; the bound check uses the same `parse_values` result that is substituted.
11. **Exit codes of `new`:** 0 — created and agreed by autorun; 3 — created as a draft (the reason on stderr); 1 — refused.
    `--json` prints the outcome.
12. **Several persons:** any person of `playbook.people` may give or withdraw the standing agreement; the record names who.
    A draft is not re-evaluated when the bounds are widened later.

## Decisions after the Opus review (06.12, second round)

These override the points above where they differ.

13. **Name lookup trusts only the person's side.** `/playbook autorun <name>` searches `playbook.concept_dirs` and the standing
    records — never the concepts of existing runs (a bot writes those, so a decoy copy with a run pointing at it could make the
    name ambiguous and keep the permission alive). `off` by name withdraws EVERY active record of that name. The verb also takes
    a path (`/playbook autorun <path> [off]`).
14. **Only `<dir>/plan.md` may carry `autorun:`.** A flat concept has no files-beside-it in its digest, so a bot could edit its
    script unseen; `check` refuses the block with that reason, and `show concept` / the verb print it.
15. **Only a listed caller takes the autorun path.** A caller whose role is not in `by:` (a person, a session without a role)
    gets the ordinary `new --case` (exit 0, README required, a draft as always) and never counts toward the draft limit.
16. **The role is verified against the session id.** For the autorun door the recipe gives a role only when its `session_id` is
    the caller's own (`caller(strict=True)`); a session titled like the bot gets none. `caller()` itself is unchanged.
17. **The verb is refused from a session that has a role** (a recipe of that session with `agent`, or `--agent` in its command
    line) **or runs in the background**, with the reason.
18. **A space is allowed only in a value bounded by an explicit `in (…)` list**; for `any` and `matches` the safe alphabet
    excludes it (`x --force -H root@evil` is argument injection).

19. **The protection is procedural on one OS user.** Setting `CLAUDE_CODE_SESSION_ID`, rewriting a recipe, `setsid` /
    `systemd-run` (a process outside the claude chain) or calling the hook handler directly bypass the role and verb checks;
    they only keep an honest or confused bot inside the bounds. The Mattermost plugin enforces it by account. Within the
    checks: the verb is refused when ANY claude process up the chain has `--agent`, `--bg` or `-p` / `--print`; a relative
    path of the verb is resolved against the session's directory; `off` of a name nobody agreed also lists the active
    agreements whose concept file moved.

## Resolved (the maintainer, 06.12)

1. A value the concept uses but the block does not name makes the block invalid — `check` refuses.
2. The person is told of every autorun start, one line.
3. A run outside the bounds or over the limit is created as a draft and waits for the person, with the reason.

## Open Questions

None.
