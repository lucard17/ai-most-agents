# Design: agree-case-folder

## Context

`plan_source.keys(src)` lists what the agreement is of: `concept`, `values`, `readme` (case only), plus, in
`plan-includes`, `include:<path>` keys. `files()` hashes each (bytes, `newline=""`), `digest()` hashes
`"<key>\t<path>\t<sha>\n"` per key, `changed()` compares with the `files` map kept in the approve record. Every `start`
recomputes the digest and refuses on mismatch ("A step runs only inside the agreed plan"). The folder's files join the
same mechanism; nothing new has to be invented for the refusal itself.

## Decisions (proposed — the maintainer approves)

### What is in
Every regular file under `<case>/`, recursively, **except**:
- `result.md` (written after the work — already excluded), `values.env` and `README.md` (already their own keys);
- directories `__pycache__/` and `.git/`, files `*.pyc`, `*.pyo`, `*.log`, `*.swp`, `*~`, `.DS_Store`.

Rationale: a run's own output must not withdraw an agreement (logs, bytecode, editor swap files); everything the plan
may execute or read must be in. An allow-list (`scripts/` only) was rejected: a script put next to the README would
silently stay outside. The ignore list is fixed in code, not configurable per case — a per-case list is one more
unreviewed file that decides what is reviewed.

Symlinks: `check` refuses a symlink inside the folder (it can point outside, or change without the folder changing).
Anything unreadable: hard error, like a missing file.

### Order and normalization
- Path = POSIX, relative to the case folder, no `./`. Sorted bytewise on the path (not locale). The key is
  `file:<path>`, so entries do not collide with `concept`/`values`/`readme`/`include:…`.
- Content = the file's bytes as they are (no newline, encoding or whitespace normalization) — what the script runs is
  what is hashed; this is also how `files()` hashes today.
- The case folder's own absolute path stays out of the file entries (a checkout in another place, the same content,
  the same entries). The three base entries keep their absolute paths exactly as now — that is the old digest.
- The executable bit is part of the entry (`file:<path>` + `\tx` suffix when set) — a script made executable is a
  change of what runs. (Open Question 3.)

### Compatibility with agreements already given
- A case folder with no files beyond the base three: **no new entries → the old digest, byte for byte**; its agreement
  stays valid. A test pins a reference digest computed by the old code.
- A case folder that has files (a case with `scripts/`): the new entries are "new since the agreement"
  → `show` says "not agreed: file:scripts/move.sh … is new since the agreement", the person agrees again. This is the
  intended effect; no grandfathering (a grandfathered folder would stay unchecked exactly where the gap is).
- The approve record already keeps `files` as a map key → {path, sha}; new keys fit it. Records of old agreements
  simply lack them, which `changed()` already reads as "new since the agreement".

### What the person sees
- At `/agree` time (`aia plan show <name>` before the agreement, the line that prints the digest): the list of agreed
  files — count, then one line per file with its sha256 prefix and size — so "I agree to these 3 scripts" is visible,
  not "to a digest".
- After an edit: `changed()` lines, one per file: `file:scripts/move.sh … changed`, `… is new since the agreement`,
  `… is no longer part of the plan` (removed). The tool keeps digests, not contents, so it cannot show a diff; the
  person looks at the folder with git. (Out of scope: storing copies.)

### Where the check sits
- The gate stays where it is: the digest is recomputed at every `start`; a changed folder refuses the step. That
  covers "edited between agreement and the start of a step".
- It does not cover "edited between `start` of the step and the moment the script runs" (a step may run minutes). Option
  proposed: a read-only `aia plan verify <name>` — recomputes, prints the per-file match, exit 0 / 1 — which a plan's
  `preflight` step (and any step that runs a script) calls as its first command. No new write path, no agreement
  logic: only a check a step can ask for. (Open Question 4.)
- `render` (CI, no local state) prints the file list with the sha256 as a section of the rendered plan.

### Removing the pin from the README
A user keeps the sha256 of each script in the README of the case, checked by hand by `preflight`. After
this ships and the cases are re-agreed, that pin and its manual check are redundant and are removed by the applicant
(the plan step becomes `aia plan verify`). This repository changes none of it.

### Limits
A folder with more than 200 files or 5 MB in total is a `check` problem ("a case folder is not a data store" — outputs
go to `result.md` or elsewhere). (Open Question 5.)

## Open Questions

For the maintainer; none is decided by the author.

1. **Scope of "what is in".** Everything except a fixed ignore list (proposed) or only named subfolders (`scripts/`)?
   Is the ignore list above the right one — in particular, may a case have other result files than `result.md`
   (e.g. `result/…`, `*.log`) that must stay out?
2. **Symlinks.** Refuse (proposed) or hash the target path / the target content?
3. **Executable bit** in the entry (proposed: yes) or content only? Content-only means `chmod +x` after the agreement
   goes unnoticed — or, the other way, that a repo checkout which loses the mode does not withdraw the agreement.
4. **`aia plan verify`** (proposed) — is a new read-only command acceptable, or is the gate at `start` enough and the
   window between `start` and execution an accepted risk?
5. **Limits** 200 files / 5 MB — right numbers, or no limit?
6. **Overlap with `plan-includes`** (uncommitted, D16: `# include:` fragments in the digest). Both extend the digest
   keys of a case and both modify the requirement "A case folder is agreed with its README". Which lands first? This
   change is written against the main spec; entries order proposed: concept, values, readme, `include:…`, `file:…`.
   A file that is both in the folder and an include would be listed once, as the include.
7. **Re-agreement of the open cases that hold scripts:** once this lands they become "not agreed"
   until re-agreed — acceptable, and who tells the applicant?
8. **Tree entry vs per-file entries.** Per-file (proposed) names the changed file and is the same shape as the rest;
   one tree hash would be a shorter record but "something in the folder changed" only. Confirm per-file.
