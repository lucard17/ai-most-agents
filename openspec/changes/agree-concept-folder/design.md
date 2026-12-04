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

## Decisions added after the code review

- A subfolder of the concept folder that holds a `values.env` is a case folder (agreed by its own digest): it is excluded
  entirely, at any depth, so a case beside `runs/` no longer withdraws every agreement when it is edited.
- The concept folder also skips the top-level `.work/` (session homes), `.hg/` and a plain file `.git` (a worktree or
  submodule marker). The case folder (D20) keeps its own list.
- Nothing is listed twice: a path already in the agreement as values, readme, include or `file:` is left out of the concept
  folder. Paths are compared by `os.path.realpath` on both sides, so a concept reached through a symlinked directory
  still dedups an include. A pair `--concept d/plan.md --values d/values.env`, or a case folder that is the concept folder
  itself, lists each file once.
- `runs` is excluded as a DIRECTORY only: a regular file or symlink named `runs` is an entry (a symlink is refused).
- A FIFO, socket or device is neither a regular file nor a symlink: the walk skips it, so nothing hangs on it and it never
  enters the agreement (symlinks stay refused by `check`).
- An unreadable directory does not disappear silently: `check` refuses it, in the same words as an unreadable file.
- The work is bounded: the walk stops after 200 + 1 entries (so `show`, `verify` and `watch` stay cheap on a huge folder and
  `check` still says "more than 200 files"), and files are hashed in 1 MiB chunks, not read whole; the digest is
  byte for byte the same. A total of more than 5 MB is still reported by `check`.
- A concept `plan.md` at a repository root is allowed, but then its folder is the whole repository: the 200 files / 5 MB
  limits apply and `check` refuses it when it is bigger.

## Resolved

Answers of the requester, 04.12: (1) only `<dir>/plan.md`, with the warning for the others; (2) `runs/` inside `<dir>` is
excluded; (3) an include from the same folder stays an `include:` entry, no duplicate.

## Open Questions

None.
