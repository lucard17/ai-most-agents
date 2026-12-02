# Change: a concept may include shared fragments

## Why

Two host-move plans of the same customer repeat their common parts — above all the check of the actor's access and
rights, which is identical for every host move. l17 wants the shared logic to live in one fragment **and to be part of
what each case agrees to**: an edit of the fragment withdraws the agreement of every open case built on it (there are
two — an acceptable price). Duplication of preflight/accept/report between concepts is the same problem wider.
Requested by the maintainer's devops session, on l17's decision of 01.12 (the mode: OpenSpec change and a Draft MR at once).

## What changes

- A concept may carry directive lines `# include: <path>`. At the place of the directive the text of that file is
  spliced in, before the values are substituted — so a fragment is parameterized by `${NAME}` of the case. The
  directive line starts with `#`, so an older plugin (and a plan read without the plugin) ignores it as a comment: the
  agreed text stays valid, it simply does not have the fragment.
- Path resolution is the one of `# concept:` (root of the git repository of the file, else its directory; without git,
  the working directory).
- Depth is 1: an `# include:` inside an included file is a `check` problem. By construction there are no cycles.
- A missing included file is a hard error: `check` refuses, `show` prints it as MISSING.
- The included files join the digest, after concept/values/readme, as `include\t<path>\t<sha256>\n` entries with
  repo-relative paths, in the order the directives appear. **A concept without includes digests exactly as before**,
  byte for byte (a test pins the old reference digest).
- `show`/`render` list the included files with their sha256 like the other three; `changed()` names an included file
  that changed ("include:<rel> … changed"), and one that appeared after the agreement.
- Nothing about table plans, steps, decisions, recovery, handover changes.

## Out of scope

- Fragment-level parameters of their own, conditionals, dedup of repeated steps.
- The digest of a whole case folder as one tree hash (harness-lead's adjacent proposal — separate).
- The mp-workspace side (the fragment file, `# include:` lines in two concepts, rebuilding the cases) — the applicant's.

## Impact

- Affected: `src/aia/plan_source.py` (directive, splice, keys), `src/aia/plan.py` (`render` builds a src directly),
  specs of `plan`. Agreed plans of today keep their digest — no re-agreement is forced.
- Tests: `tests/test_plan_blocks_run.py` (8 new).
- Decisions: D16 in `docs/decisions.md`.
