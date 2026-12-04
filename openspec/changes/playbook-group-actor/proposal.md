# Change: a step may be done by one of several performers, and handed over between them

## Why

A playbook runs on its own once the person has agreed to it: every step has one named actor, who does it and marks it.
When something happens in the middle — the session of that actor dies, is compacted for long, or is simply busy — the
step stays with a name that cannot act, and the only way on is an edit of the playbook, which withdraws the agreement.
A step that any of several equal performers may take, and a way to hand a started step over from one to another, keeps
the work going **inside the agreement**. Requested through a user of the plugin (a server-retirement case with several
approvers) and confirmed by the maintainer on 04.12: for now the playbook stays autonomous and works exactly as today,
with this one addition. Where the agreement and the journal are kept (a shared store for several machines) is a separate,
later question and is not touched here.

## What changes

- `who:` of a step may list several performers: `who: ai-most, devops`. One name behaves exactly as today (a playbook
  without a list digests byte for byte as before, no agreement is withdrawn).
- Any listed performer may `start` the step once it may start; the journal records who did. The step is then that
  performer's until it is done, failed or stopped.
- A started step can change hands: `aia playbook take <name> <n> --why "<…>"` by another listed performer, on a started or
  rolling-back step (a Confirm step needs the person's go again) — the journal records `from → to`, the previous owner and the curator are told, and the previous owner's later marks are refused.
- A ready step is announced to the live sessions among the listed performers; the first to `start` wins (the journal
  append becomes a locked step), the others are told it is taken.
- `check` knows the group: every listed name must be a known actor; `show` / `render` print the list.

## Out of scope

- Where the agreement and the marks are stored (a shared store, a chat plugin, a plan server) — later.
- An interface for viewing playbooks and their marks (the Mattermost plugin planned for the shared store) — later,
  together with the store; here `show` / `render` only print the list of performers.
- A condition "not the author of the merge request" — a different rule on top of this one.
- A person inside a group (the person's own ok stays a step of that person, as today).
- Anything that makes a step need a person where it does not today.
