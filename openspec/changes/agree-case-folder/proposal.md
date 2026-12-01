# Change: the agreement of a case covers the whole case folder

## Why

A case folder `runs/<plan>/` holds more than `values.env` and `README.md`: a host move keeps its own scripts there
(`scripts/…`) and the plan's steps run them. Today the agreement is the digest of concept + values + README (and, with
`plan-includes`, the included fragments). A script in the folder is **not** part of it: it can be edited after the
person's `/agree`, and the plan still counts as agreed — the person agreed to a text that says "run `scripts/move.sh`",
not to what `move.sh` does. A user of the plugin works around it by pinning the sha256 of each script by hand in the
case README — a check done by hand, outside the tool, and silent when forgotten. Requested by a user of the plugin,
approved by the maintainer on 01.12.

## What changes

- The agreed content of a case folder becomes **every regular file in it** (recursively) except a short fixed ignore
  list (design: "What is in"). Each file is one digest entry `file\t<path in the folder>\t<sha256>\n`, in sorted path
  order, after concept, values, readme and the include entries of `plan-includes` (D16, which lands first).
- **A case folder with no extra files digests exactly as before**, byte for byte — a pinned reference digest in the
  tests. An agreement already given on such a folder stays valid; a folder that already holds scripts becomes "not
  agreed" until the person agrees again (the scripts were never agreed to — that is the gap being closed).
- `show` / `render` list the agreed files with their sha256; `changed()` names a file that changed, appeared or was
  removed after the agreement (`file:scripts/move.sh … changed`). The person sees the list of files at `/agree` time.
- The check "is the folder still the one agreed" is the one that already guards every `start` of a step; a read-only
  `aia plan verify <name>` lets a step re-check right before it runs a script (design: "Where the check sits").
- The temporary sha256 pin in the case README stops being needed and is removed by the user.

## Out of scope

- Table plans, steps, decisions, recovery, handover; a concept + values pair without a case folder (digest as before).
- Storing the agreed content of the files (the record keeps digests, not copies — a diff of a script is the person's
  `git diff` / the folder's own history, not the tool's).
- The user's side (removing the pin from the README, moving scripts) — the applicant's.

## Impact

- Affected: `src/aia/plan_source.py` (the folder walk, the keys, `files`/`digest`/`changed`), `src/aia/plan.py` (`show`,
  `render`, `check`, the new `verify`), the `plan` spec, `skills/agreed-plan`.
- Depends on `plan-includes` (D16): both extend the digest keys; this change is written against the spec with it.
- Consequence: a case that already holds scripts (open cases of the applicant) becomes "not agreed" and needs a new
  `/agree` once this ships — the scripts were never agreed to.
- Decisions: D17 in `docs/decisions.md` (written with the code, after the maintainer's approval).
