# Design: session-window

## Decisions

1. **One function, every caller.** The bug is three orders of the same sources; a fourth source added to one place
   would repeat it. `session_window` returns the source with the number so `/session-config` and `stats` can say why.
2. **The person's setting wins.** It is the only source that knows the account (a 1M Sonnet is an account property, not
   a model name). Kept per session id in `state_dir("window")/<sid>`; `default` removes the file.
3. **A process limit beats tables.** `CLAUDE_CODE_MAX_CONTEXT_TOKENS` is what the process is actually capped at (a slot
   of a shared KV pool); a table about the model cannot know the slot.
4. **The table is by model, not by session name.** The window follows the model a session runs; the session name
   already selects thresholds (`tiers`). Example for an account where Sonnet has 1M:
   `"context": {"windows": [["claude-sonnet-5*", 1000000]]}`.
5. **`[1m]` is read where it exists** — the process's argv and environ — and is cheap; on machines where it is absent
   the table answers.
6. **Legacy variables stay readable one release**, below the table, so the machine-wide `AIA_CONTEXT_WINDOW=1000000`
   no longer overrides a slot. `aia stats` prints one line when a legacy source answered.

## Values

- The window is an integer of tokens, 1000 ≤ N ≤ 10 000 000; anything else is refused by `/session-config` with the range.
- A hook without a pid (the budget hook runs inside the session) uses `os.getppid()` chain up to the `claude` process,
  as the refusal check of `playbook autorun` (pull request 27) does; no pid found — sources 2 and 3 are skipped.
