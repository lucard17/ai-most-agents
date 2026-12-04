# Change: the agreement of a case also covers the files next to its concept

## Why

D20 made every file of the **case folder** part of the agreement. A user of the plugin keeps shared work plans as
`work-plans/<plan>/plan.md` with their scripts **once**, beside the concept (`work-plans/<plan>/scripts/`), and cases
(`runs/<case>/`) hold only `values.env` and a README: in one day two host moves went there and back — four runs of the same
scripts with different values. Those scripts are not in the agreement: one can be edited after `/playbook agree` and the run
goes by code nobody agreed to. Requested by that user and approved by the maintainer on 04.12.

## What changes

- For a concept named `plan.md` in **its own folder**, the agreement of a case adds one entry `concept-file:<path from the
  concept's folder>` for every file of that folder (recursively), except the fixed ignore list of D20, the `runs/`
  subfolder, and the files that are already an `include:` entry (listed once, as the include).
- An edit, an addition or a removal of such a file withdraws the agreement of **every case** of that concept, as an edit of
  the concept does. `show`, `render` and `aia playbook verify` list and compare them.
- `check` refuses a symlink, an unreadable file, more than 200 files or 5 MB in that folder (as for a case folder).
- A concept that is **not** `plan.md` in its own folder (`work-plans/app-move.md` among other concepts) gets nothing from
  its neighbours — and `check` **warns** (not refuses): "the concept has no folder of its own — the files next to it are
  not part of the agreement". Otherwise the layout "scripts beside it" could be had unnoticed, without the protection.
- A case whose concept folder has no extra files digests exactly as before.

## Out of scope

- Table plans, the case folder's own files (D20), where marks are kept for several machines (`playbook-mattermost`).
- Storing copies of the files.
