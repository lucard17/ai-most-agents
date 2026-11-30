# Tasks: plan blocks

The maintainer said "yes" on 30.11; done and checked (352 tests, 12 mutations KILL).

## 1. Parse block plans
- [x] 1.1 `plan_blocks.py`: the grammar of design.md → the step dicts of `plan_format` (+ `id`, `kind`, `branch`,
      `require`, `do`); line numbers in errors
- [x] 1.2 `plan_format.parse` dispatches on the ```` ```plan ```` block; table plans unchanged
- [x] 1.3 `check`: ensure checkable, else forms, `run` to a recovery, `noreturn` vs `rollback`, proposal labels, cycles
      over ids, unknown keys
Check: `PYTHONPATH=src python3 -m unittest tests.test_plan_blocks` (new) — fails until 1.1–1.3 are done.

## 2. Concept + values
- [x] 2.1 `plan_source.py`: `source.json`, values parsing, one-pass expansion, `$${…}`, unused / unexpanded checks
- [x] 2.2 pair digest; agreement record with both file digests; `show` names the changed file
- [x] 2.3 `aia plan new --concept --values`; `show` prints the expanded plan and the sources with sha256
Check: `tests.test_plan_source` (new) — the typo scenario and the concept-edit scenario fail on unfinished work.

## 3. Running: loops, conditions, recovery
- [x] 3.1 `for` unrolling; `after` of a loop id = all iterations; step addresses `id[item]` in the CLI
- [x] 3.2 `aia plan decide`; skipped marks in `fold`; handover of the branch taken
- [x] 3.3 `else run`: recovery ready on fail; plan stopped (rolled back) after it; curator/person told
Check: `tests.test_plan_blocks_run` (new); the existing `tests/test_plan*.py` stay green.

## 4. Skill and docs
- [x] 4.1 `skills/agreed-plan`: the block format, concept + values, `decide`, recovery
- [x] 4.2 `docs/decisions.md`: D14 — plan blocks (what changed against D13 and why)
Check: `grep -c 'decide' skills/agreed-plan/SKILL.md` ≥ 1.

## 5. Mutations
- [x] 5.1 `tools/mutations-plan.json`: unused value accepted; unexpanded `${…}` accepted; concept edit keeps the
      agreement; second `decide` accepted; skipped step not counted as done; recovery ready without a failure
Check: `python3 tools/mutate.py tools/mutations-plan.json -p 'test_plan*.py'` — every line KILL.
