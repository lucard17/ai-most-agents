# Tasks: agree-concept-folder

Code starts only after the maintainer's «да» on this proposal and design.

- [x] 1.1 Tests that fail on the current code: a script beside `<dir>/plan.md` edited after `/agree` withdraws the agreement of
  every case of the concept (two cases); an added and a removed file likewise; `runs/`, the ignore list and `plan.md` are not
  entries; a file that is an include is listed once as `include:`; the executable bit; a symlink, an unreadable file, >200
  files refused by `check`; a concept that is not `plan.md` gets no entries and `check` warns (exit 0); a concept folder with
  no extra files digests as before (pinned); `verify` and `show` / `render` list the files.
- [x] 2.1 `plan_source`: the walk of the concept folder and the `concept-file:` keys; the digest line; `changed()` wording.
- [x] 2.2 `plan.problems` / `check`: refusals and the warning.
- [x] 3.1 Mutations (`tools/mutations-playbook-*.json`): concept files not in the digest; `runs/` not excluded; include listed
  twice; non-`plan.md` concept gets entries; the warning missing.
- [x] 3.2 Skill `playbook`, `docs/decisions.md`, README line.
