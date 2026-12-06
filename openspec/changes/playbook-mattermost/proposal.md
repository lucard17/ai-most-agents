# Change (Draft): playbooks shared through a Mattermost plugin

Status: **design only** — no code ships with this change until the maintainer's «да» on this proposal and design. It
replaces the earlier draft `server-plans` (a plan on a separate plan server), which the maintainer dropped on 04.12.

## Why

An agreed playbook lives where its journal lives: one machine. The agreement (`/playbook agree`) and the marks of its
steps cannot be seen or made from another machine, so work that moves between sessions on different machines, or a
person's ok pressed from another computer, has no common place. The maintainer decided (04.12) that the common place is
**Mattermost itself**: a plugin of our own, in this repository, holding the agreement, the marks and an interface to look
at playbooks — with machinery for marks by bots and by people. Mattermost's own Playbooks product was looked at and is not
it: it is a checklist for people to tick, with no agreement of content (the digest), no agent executors, no `ensure`
proofs, no branching or recovery.

The playbook stays **autonomous**: a plan on one machine keeps working exactly as today, with no server. The shared mode
is opt-in per playbook.

## What changes

- A **Mattermost server plugin** (new directory `mattermost-plugin/`, Go; MIT as the repository) with its own tables in
  the server's database (through the plugin API's database handle): playbooks, agreements, an append-only journal of
  marks.
- A **REST API** of the plugin for `aia` (and the interface): publish a playbook, read its agreement, append a mark, read
  the folded state. Bots write marks under their own bot account; a person agrees and confirms through the interface or an
  interactive message (buttons).
- `aia playbook share <name>` publishes a local playbook to the server; `start` / `done` / `fail` / `take` of a shared
  playbook go through the server; `aia playbook verify` compares the recomputed digest with the agreed one on the server.
- The **whole playbook is readable in Mattermost**: the plan with every step, the README, and a copy of every agreed file
  (scripts included), with a diff when a file changed; a person agrees after reading it there. The full page and panel come in
  phase 2; phase 1 already shows it in the post and a plain page.
- Tested on the maintainer's own Mattermost first; the work Mattermost gets it after it is ready, by a separate word.

## Out of scope

- Mattermost's Playbooks plugin; a plan server (`ai-plan`) — dropped.
- Changing how a local, unshared playbook works.
- The ai-most bridge's own chat features (its repository); the plugin uses Mattermost's interactive messages itself.
- A step performed by one of several performers (a separate change, `playbook-group-actor`; the shared mode builds on it).
