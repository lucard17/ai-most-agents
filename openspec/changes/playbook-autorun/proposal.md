# Change: a playbook a person agreed to once runs on its own, inside agreed bounds

## Why

A playbook is reusable: one concept (with its scripts) and many runs (cases), each with its own values. Today every run
needs the person's agreement. That is right for a server retirement, and wrong for a repair that should start on its own
when a condition is met (an alert, a failed check) — the person would be woken at night to press a button for a run of a
playbook she already read and approved. Decided with the maintainer on 06.12 (four predictions, all "right"):

1. The person agrees **once to the playbook** (the concept with its scripts) as "may run without me". A bot then creates a
   run from a trigger with its own values and starts it at once, without a button. An edit of the playbook or its scripts
   withdraws that permission until the person agrees again.
2. The permission has **bounds**: which values are allowed, which bots may start a run, how many runs per period. A run
   outside the bounds does not start by itself — it waits for the person's agreement like any run.
3. **A person's steps stay a person's**: autonomy removes only the agreement of the run; a Confirm step or a person's ok inside
   an autonomous run still waits for the person. A fully autonomous playbook simply has none.
4. It works **locally** (no server) and later in the Mattermost plugin, which shows such runs too.

## What changes

- A concept may carry an `autorun:` block (part of the concept's text, so part of what the person agrees to): who may start
  (`by:`), the allowed values (`values:`), the limit (`limit:`).
- The person gives the **standing agreement** to the concept: `/playbook autorun <name>` (terminal, the prompt hook, as
  any agreement). Its digest is of the concept, its includes and the files beside it (D23) — not of any case.
- A run created by a listed bot (`aia playbook new --case <dir>`), whose values are within the bounds and under the limit, is
  **agreed by the standing agreement**: the journal records `approve` by the bot with `via: autorun`, the person and digest of the
  standing agreement; the run's folder holds only `values.env`, and values only parameterise `do` / `ensure` / `require`
  (see design: "Decisions after the design review").
- Otherwise the run is a draft and needs the person, with the reason printed (`out of bounds: HOST=x is not in (…)`, `limit
  3 per 1d reached`, `l17-x may not start it`).
- `show`, `ls` and the handover say a run was started by autorun and by whom; the person is told after the fact (one line).

## Out of scope

- What triggers a run (an alert router, a timer, a monitor) — the caller; this change gives it a safe door.
- The Mattermost plugin (`playbook-mattermost`) — it will show and store these runs; its spec gets one paragraph.
