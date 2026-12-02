# Change: /wake-up carries the focus of the request

## Why

After `/compact` the summary is the only carrier of the task: `/wake-up` arrives as a bare command, and what the session
must do first lives in whatever the model wrote into the summary. The maintainer ruled
(02.12, through the bridge session): the brief for the first moves must be prepared by the session itself — the focus
line it wrote before compaction — and must not be lost to the summary. Requested also because a session whose
`context.md` is stale or badly rewritten still gets its own focus line back verbatim.

## What changes

- The typed wake-up is `/wake-up <focus>`, not `/wake-up` (interactive typing, background resume, and the manual
  code-3 lines — the person gets both lines to paste). The same focus the request was filed with; `--no-wake` unchanged.
- The focus of every request that names a titled session is kept in `<state>/compact/last-focus.json`
  (`at`, `sid`, `title`, `focus`) — a record next to the log, not a request; losing it never fails a request.

## Out of scope

- The "Wake-up: what to do in the first moves" block convention in `context.md` — that is how the person writes the
  focus; documented in the skills, nothing to enforce here.
- Per-session focus history (one last record as asked), waking without a focus (a bare `/wake-up` stays valid).

## Impact

- Spec `compact`: modified "/wake-up follows /compact" (the line now carries the focus, and the last focus is kept)
  and "A background session is compacted by resume" (the second resume carries the focus).
- Code: `compact.py` (`_manual` gains the second line; `_keep_focus`; two wake lines carry the focus).
- Skills `self-compact` and `wake-up`: the focus is the wake-up brief; both manual lines to paste.
- Tests: `tests/test_compact.py`; mutation lines in `mutations-compact.json`.
