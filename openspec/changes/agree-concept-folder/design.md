# Design: agree-concept-folder

## Context

`plan_source.keys(src)` lists the entries of the agreement: concept, values, readme, `include:<path>`, and (D20)
`file:<path>` for the case folder. `files()` hashes them (bytes for `file:`), `digest()` writes `file:` entries without the
folder's absolute path. The concept's folder is `dirname(concept)`.

## Decisions

### When a concept has a folder of its own
Only when the concept file is named `plan.md` — a concept in `<dir>/plan.md` owns `<dir>`. Any other name (a concept among
other concepts in a shared directory) owns nothing, because `<dir>` then holds other concepts and, maybe, cases.

### What is in
Every regular file under `<dir>` recursively, except: `plan.md` itself (it is the concept entry), the D20 ignore list
(`result.md`, `__pycache__/`, `.git/`, `*.pyc`, `*.pyo`, `*.log`, `*.swp`, `*~`, `.DS_Store`), the `runs/` subfolder (cases
are agreed by their own digest), and a file that is an `include:` entry (listed once, as the include). Order: after the
`file:` entries of the case folder, bytewise by path. Key `concept-file:<POSIX path from <dir>>`, raw bytes, the executable
bit as the `\tx` suffix, the absolute path of `<dir>` stays out of the entry — exactly as D20.

### What it does
An edit, an added or a removed file changes the digest of every case built on that concept: `changed()` says
`concept-file:scripts/move.sh … changed / is new / is no longer part of the plan`; `start` refuses; `verify` lists them.

### Limits and refusals
200 files / 5 MB under `<dir>` (without `runs/`), symlink and unreadable file: `check` refuses, as for the case folder.

### The warning
A concept that is not `plan.md` in its own folder: `check` prints a warning, exit code unchanged — "the concept has no folder
of its own — the files next to it are not part of the agreement". (Decided with the requester; a refusal would break every
existing case of that layout.)

### Compatibility
No `concept-file:` entries (a concept without a folder of its own, or one whose folder holds only `plan.md`, `runs/` and
ignored files) → the digest is byte for byte as before. A case whose concept folder holds scripts becomes "not agreed" until
agreed again — the intended effect.

## Resolved

Answers of the requester, 04.12: (1) only `<dir>/plan.md`, with the warning for the others; (2) `runs/` inside `<dir>` is
excluded; (3) an include from the same folder stays an `include:` entry, no duplicate.

## Open Questions

None.
