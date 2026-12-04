# Design: playbook-group-actor

## Context

`who` of a step is one string everywhere: the parser (`plan_format`, `plan_blocks`), `check` (known actors), the guard of
`start` / `done` / `fail` (`_actor_check`: the caller's session name or role equals `who`), the handover (`plan_handover`:
announce to `who`), per-actor `modes`, and the condition `if` (decided by its actor). The journal already records `by`
for every mark.

## Decisions (proposed — the maintainer approves)

### Syntax
`who: a, b` — a comma-separated list (a pipe would clash with the table form). One name is a list of one. A list comes
out of the values too (`who: ${PERFORMERS}`). The playbook text is part of the agreement: changing the list is an edit and
withdraws the agreement like any other edit — a playbook that never uses a list digests exactly as before.

### Who may act
- `start`: any listed performer (session name or role, as now), if the step may start. The record keeps who did.
- `done` / `fail` / `stop`: the performer who holds the step — the one who started it, or who took it over.
- A condition `if` with a list: any listed performer decides, once (the answer is already once-only).
- A step already started by one performer: `start` by another is refused with who holds it.

### Handing over
`aia playbook take <name> <n> --why "<…>"`: another listed performer takes a **started** step. Journal: `{ev: take,
step, from, by, why}`. After it, marks by the previous owner are refused ("step n is now <by>'s"). The previous owner (if
reachable) and the curator get one line each. Any listed performer may take — that is the point (the owner may be gone);
a take is visible and journaled, the agreement is untouched. A step that is only ready (not started) needs no take: any
listed performer starts it.

### Announcements
A ready step is announced once to **every** listed performer (today: to its one actor). The first `start` wins; a later
`start` is refused as above. Per-actor `modes` (idle compaction, inbox modes) apply to the performer who runs it.

### check
Each listed name must be a known actor (session, role). A duplicate name in a list is a problem. A person's name in a list
with actors is a problem (a person's step is the person's own).

## Open questions (owners answer before the «да»)

1. **Announce to all or to the first live?** All is simpler and the step cannot be missed; it costs one message per
   performer. (maintainer)
2. **May any listed performer take a started step, or only with a reason and after the owner is silent for a time?**
   Proposed: any, with `--why`, journaled and told to the owner. (maintainer)
3. **A mixed group with a person** — refused by `check` as proposed, or allowed (the first to answer wins)? (maintainer)
