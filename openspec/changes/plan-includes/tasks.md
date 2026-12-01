# Tasks: plan-includes

Code starts after the applicant's brief and l17's button of 01.12 (the mode: OpenSpec change and a Draft MR at once).

## 1. Includes in the source
- [x] 1.1 `plan_source`: the `# include: <path>` directive, path resolution shared with `# concept:`, `with_includes(src)`
      (keys `include:<repo-relative>`, in the order of the directives), applied in `read_source`, `case_source` and
      `plan.py:render`
- [x] 1.2 `build`: splice at the directive before `expand` (a fragment takes the case's values; a name used only by a
      fragment is not "unused"); a missing fragment — hard error; an `# include:` inside a fragment — problem
- [x] 1.3 `keys()` returns base + include keys; `digest()`/`files()`/`changed()` follow; `changed()` names a key that
      appeared after the agreement and one that left it
Check: `tests.test_plan_blocks_run` (Include) — including the pinned digest of a concept without includes; the existing
plan tests stay green.

## 2. Skill, docs, mutations
- [x] 2.1 `skills/agreed-plan`: the directive, what it means for the agreement
- [x] 2.2 `docs/decisions.md`: D16 — includes in a concept (what changed against D13/D14 and why)
- [x] 2.3 `tools/mutations-plan.json`: fragment not in the digest; fragment not spliced; depth limit gone; missing
      fragment accepted
Check: `python3 tools/mutate.py tools/mutations-plan.json -p 'test_plan_blocks*.py'` — every line KILL.
