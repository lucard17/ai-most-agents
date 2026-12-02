# Proposal: the surface is `/playbook` — the agreed plan gets one command

## Why

The word "goal" is taken: in ai-plan (the maintainer's work tracker) a **goal** means goal-setting, a different
thing (l17, 02.12). The agreed plan is, in the maintainer's words, "a playbook for the llm" — and its surface today
is scattered: the person's hook command `/agree`, the agent CLI `aia plan …`, the skills `agree` and `agreed-plan`,
and a half-designed pair of mode skills that would have collided with ai-plan's "goal". One command, one word.

## What changes

- **The person's command**: `/playbook agree <name>` (agreement), `/playbook agree <name> <step>` (the person's ok
  and the go for a Confirm step), `/playbook agree <name> <if id> yes|no` (a condition). The hook applies it from the
  person's own prompt, as `/agree` did.
- **The agent CLI**: `aia playbook new|render|check|show|ls|start|done|fail|stop|decide|ask|watch` — the same
  subcommands under a new primary name.
- **One skill** `playbook` (renamed from `agreed-plan`, absorbing the `agree` relay) carries the rules **and** the
  mode: by the skill, an agent working its steps of an agreed playbook does not ask between steps; anything off-plan
  stops and asks (a button through the bridge when installed). `/playbook free` lifts the mode back to ordinary
  confirmations — the mode lives in the conversation the skill is invoked into, no new state.
- **The durable names**: `{data}/plans/` becomes `{data}/playbooks/` (a one-time move on first touch), config keys
  `playbook.*` (with `plan.*` read as a fallback), the capability spec becomes `playbook`.
- **Deprecated for one release** (kept working, removal in the next release, with a printed notice): `/agree` as the
  person's command, `aia plan …`, `plan.*` config keys, `{data}/plans/` as the store root (after the move the old
  path is only the source of the migration).

## What does not change

The meaning of every requirement of the plan capability: the check before agreement, agreement by the person to the
exact digest (includes and case folders), step lifecycle and proofs, the journal and step fingerprints, handover and
conditions (also through the chat), watch, blocks grammar, concepts and values. Files inside a case keep their names
(`plan.md`, `values.env`, `README.md`, `journal.jsonl`) — old cases stay readable. The `plan`-shaped grammar
(```` ```plan ```` fence, `step/who/after/require/do/ensure/else`) keeps its tokens — the fence is agreed content,
renaming it would un-agree existing playbooks.

## Risks and rollback

- Public interface break for anyone typing `/agree` or `aia plan`: mitigated by the one-release aliases; rollback is
  reverting the change, the data move back is the same one-time rename.
- Mutation pins and tests reference the old identifiers: every touched list is re-pinned and re-run in this change
  (repo rule), and `plan` → `playbook` renames the mutation list file, its map entry and the nightly matrix row.
