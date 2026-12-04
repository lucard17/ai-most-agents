# Tasks: playbook-mattermost

Code starts only after the maintainer's «да» on this proposal and design and the answers to the open questions.

- [ ] 0.1 Digest v2 in `plan_source` (paths from the repository root, executable bit and newlines from the git blob); a test:
  the same files under two paths digest the same. Prerequisite of everything shared; needs its own PR.
- [ ] 0.2 `playbook-group-actor` (PR #20) — the shared mode builds on it.
- [ ] 1.1 The vectors (`tests/vectors/`): the fold, the parser, the step fingerprint, the digest, the guards — cases of today's
  local code as JSON, run by the Python tests.
- [ ] 2.1 `mattermost-plugin/` skeleton: manifest, build, tables and migrations, the database interface.
- [ ] 2.2 The API: publish, agreement (person in a web session only; PAT and bots refused), event (the actor's account only; `sha` /
  `sfp` computed by the server), folded state; the parser port; tests incl. the vectors and the write rules against a live local
  Mattermost (a bot agrees, a bot marks another's step, a forged button context, a PAT, an update or delete through the API).
- [ ] 2.3 Interactive messages: the person's ok and the agreement as buttons.
- [ ] 3.1 `aia playbook share | sync`, shared `start` / `done` / `fail` / `take`, `verify` against the server.
- [ ] 3.2 Mutations and the CI job for the plugin; D-entry in `docs/decisions.md`; README.
- [ ] 4.1 Phase 2: the web interface (its own change).
- [ ] 5.1 Phase 3: the work Mattermost — by the maintainer's word, after the agreeing users are limited to those the playbook
  or the plugin settings name.
