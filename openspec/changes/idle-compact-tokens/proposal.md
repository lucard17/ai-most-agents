# Change: an absolute token threshold for idle compaction

## Why

The compaction window is measured in % of the context window and in the life of the 1-hour prompt cache. Both are
about *when it is cheap* to compact, and both miss a session that is simply **big and idle**: its cache is the 5-minute
kind (short answers, no 1-hour cache written), or its expiry is far off, or it already passed — such a session waits
forever with 100k+ tokens in context. A teammate's session, idle between bridge messages, is exactly this case. The
requested fix: an absolute threshold — an idle session whose last answer carried `idle.compact_tokens` (default
100000) tokens is reminded/forced regardless of the cache window.

The machine running the timer is not always the plugin's own: a session that owns a sweep of sessions (a harness
timer) wants to ask *with its own threshold* and to learn *whether anything happened* from an exit code — without
starting a second scheduler. Hence `aia idle check --tokens <N>`: the same pass, exit code as the answer.

## What changes

- `idle.compact_tokens` (config, default 100000; `0` — off): a second trigger of the pass, **outside** the cache
  window: an idle session whose last answer reached the threshold is acted on per its mode. Inside the cache window
  nothing changes (the % rule alone decides there), so every current behavior stays.
- `aia idle check [--tokens <N>] [--dry-run]` — the same pass with the threshold from the CLI (default: the config).
  Exit codes for an external timer: `0` — nothing crossed the threshold; `10` — at least one session acted (or would
  act, with `--dry-run`); `2` — a usage error, or no threshold configured and none given. `--tokens 0` — the cache
  window alone.
- The once-per-answer memory is shared between `once` and `check` (they are the same pass): two timers on one machine
  never act on the same answer twice.
- `aia idle once` keeps its contract: it now also honors the configured threshold, and still exits 0.
- The reminder for a threshold-triggered session says why — the token size, not the cache expiry ("150k tokens in
  context, over the idle threshold").
- "Tokens" is the whole prompt side of the last answer (input + cache read + cache creation) — what the context holds.
  Counting only uncached input would make 100k unreachable: for a session on 1-hour caches almost all of the context
  sits in `cache_read`.
- `aia idle ls` shows `?` instead of a % for a session whose transcript the pass cannot read — a timer looking blind
  says so, it does not go silent.

## Out of scope

- A second shipped timer — `check` is called by whoever owns the sweep; the package still ships the one example unit.
- Reading another machine's sessions: `check` sees the sessions of its own machine (`claude.live()`), as `once` does.
- Token counts from anything but the session's transcript (`usage()` unchanged — no transcript, no measurement).

## Impact

- `src/aia/idle.py` (the pass factored to `_pass`, `check`, threshold in the trigger), `src/aia/config.py` (default),
  `src/aia/cli.py` (help line), `skills`/README mention the threshold, README config example.
- Spec: `idle` — MODIFIED "Only idle sessions in the compaction window" (second trigger), ADDED "A token threshold
  pass answers an external timer".
- `tools/mutations-idle.json` — new lines for the threshold, the exit codes and the argument parsing; one line
  re-pinned (its old pattern was the condition line this change rewrote).
- PR base note: starts from `main`, whose CI tail (runner/mutation wall) is fixed by PR #2/#3 — same repo-wide red as
  sibling PRs.
