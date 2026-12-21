---
name: self-compact
description: Compact this OpenCode session's context by itself — move the state into files (/pre-compact), file a request, and the engine compacts the session through the V2 API after the turn ends and sends the wake-up skill with the pointers-only focus. The session id stays the same. Use on "/self-compact", "compact yourself", or when the context is about to be compacted.
---

# /self-compact on OpenCode — compact yourself

Why not a bare compaction: the important part goes into files first, and the summary is pointers only. The session id
stays the same.

`aia` is on `PATH` (`~/.local/bin/aia`). OpenCode V2 has no Stop hook: the engine (`aia compact type`) waits for this
session to be idle, calls `POST /api/session/<id>/compact` on the V2 service, waits for the compaction to finish
(`compactionCount` in the context usage), and then sends the wake-up skill with the focus through the prompt API.

## Steps

1. **Rewrite the work home's `context.md` in place** (`aia home show` names it; `aia home set <dir>` pins one):
   decisions of the person with quotes, the next step, what we do not do and why, state outside git, alarms and
   background tasks. A request with a `context.md` older than 15 minutes is refused with code 4. Then run
   **`/pre-compact` in full**. The home's files in order of reading: `focus.md` (cleared and written anew at every
   compaction) → `context.md` → `log.md` (history).
2. **Focus** — one line, up to ~1500 characters, pointers not a retelling: the home path, open branches / PRs with their
   ids, alarms, promises to sessions, decisions of the person with dates, what waits for the person. End with the
   sentence "Do not retell command outputs, diffs and logs — they are in files." No secrets, no values from `.env`.
   Clear the home's `focus.md` and write it anew (never append to the old text; it is the first file of the home and
   outlives the conversation) and show it in your answer.
3. **Request:** `aia compact request "<focus>"` (the role comes from the wake list's `--cwd` of this shell; the session
   id from the bridge's session map)
   - code 0 — the request is accepted; after this turn ends the engine compacts the session through the V2 API and
     sends the `wake-up` skill with the focus. Without the wake-up: `aia compact request --no-wake "<focus>"`.
   - code 4 — `context.md` is not fresh: rewrite it and repeat the request.
   - code 3 — the shell runs outside a known role directory or the role has no mapped session: show the person the
     printed answer and ask for the compaction yourself (built-in `/compact` in the TUI).
4. **End the turn at once**, with one line: "State saved (<where>); the compaction and the wake-up come by themselves —
   starting nothing else." After the request — no tool calls and no new work: the turn must end, otherwise the engine
   waits for the next idle and the summary misses what you did after the request.
5. After the compaction the `wake-up` skill comes by itself (with `--no-wake` — call it yourself): read `focus.md`
   first, then `context.md`; check the summary against the files and the world — where they disagree, trust the files.

OpenCode also compacts automatically when its context window fills (`compaction.auto`, `window.compactionTrigger` in
`GET /api/experimental/session/<id>/context/usage`): `context.md` is the anchor either way — keep it current.
