# Re-agreeing an edited plan keeps the marks of the steps the edit did not touch

## Why

An edit of an agreed plan already asks nothing to be believed silently: it withdraws the agreement and the plan runs
again only after the person agrees to the new content (D13). But the new agreement also forgot every mark — even on
steps the edit never touched. A 10-step plan with 4 steps done and one late step reworded restarted from scratch on
paper: actors had to redo and re-mark steps whose text had not moved, and in a live plan people did the workaround by
hand — re-approving with the same proof, which duplicated journal entries and blurred which proof was given when.

## What changes

- Every mark record carries a **fingerprint of its step's content** (`sfp` — the sha256 of the step's parsed content
  as canonical JSON), stamped by the tool when the record is appended.
- `fold` counts a record under the agreement of its sha, and after an edit with a fresh agreement also a record whose
  step's fingerprint matches the current text of that step. Unchanged steps keep ✅ (with their proofs); an edited,
  added or renumbered step falls back to ⏳.
- The agreement stays the agreement to exact content — an edit is never silently agreed — and a **go** for a Confirm
  step stays bound to the exact sha: after a re-agreement the person gives the go again.

## Out of scope

- Carrying a go across an edit — a go belongs to a digest of the whole plan, not to a step's text.
- Rewriting the journal — it stays append-only; the carry is a rule of the fold.
- Deciding an edited plan is agreed without the person — an edit always needs the person's `/agree` again.
