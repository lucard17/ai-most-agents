# Tasks: agree-case-folder

Code starts only after the maintainer's «да» on this proposal and design (step 1 of owner/agree-case-folder).

## 0. Order
- [x] 0.1 `plan-includes` (D16) is merged; this change is built on `main` with it.
Check: `plan_source.INCLUDE` exists on `origin/main`.

## 1. A red run first
- [x] 1.1 Tests that fail on the current code: a script edited after `/agree` leaves the plan agreed; a script added
      after the agreement is not named; the pinned reference digest of a folder without extra files (green on both).
Check: `python3 -m pytest tests/test_plan_blocks_run.py -k CaseFolder` — red on `origin/main` before 2.

## 2. The folder in the source
- [x] 2.1 `plan_source`: the walk (recursive, sorted, ignore list, symlink refusal, limits) and the keys
      `file:<path>` in `keys()`; `files()` / `digest()` / `changed()` follow (new, changed, removed).
- [x] 2.2 `check`: a symlink, an unreadable file, a folder over the limits.
Check: the tests of 1.1 green; the existing plan tests stay green.

## 3. What the person and a step see
- [x] 3.1 `show` / `render`: the list of agreed files with sha256 (and the digest line at agreement time).
- [x] 3.2 `aia plan verify <name>`: per-file match, exit 0 / 1, read-only (if Open Question 4 is approved).
Check: tests of the output and of the exit code.

## 4. Mutations, skill, docs
- [ ] 4.1 `tools/mutations-playbook-*.json`: folder files not in the digest; ignore list ignored; removed file not noticed;
      symlink accepted; `verify` always 0.
- [x] 4.2 `skills/playbook` and `docs/decisions.md` (D20 — D17–D19 were taken).
Check: `python3 tools/mutate.py tools/mutations-playbook-source.json -p test_plan_blocks_run.py` — every line KILL.
