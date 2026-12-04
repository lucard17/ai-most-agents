# Design: reply-shape-guard

## Context

`aia-hook stop` runs `ask_guard.check(cfg, data)`; a reason → `{"decision": "block", "reason": …}`. The hook input has
`last_assistant_message`, `transcript_path`, `stop_hook_active`. `ask_guard` already knows: the turn's records, the last
text, "no person" sessions (background, `-p`), the repeated stop. The shape check reuses these helpers; it does not
duplicate them.

## Decisions (proposed — the maintainer approves)

### What is a wall
The text is the last assistant text answer of the turn, with fenced code blocks and `>` quotes cut out.
- At most ~600 characters of the rest — passes always.
- More, and no markdown element at all (list item, bold, heading, table row) — a wall.
- A paragraph longer than ~900 characters or ~6 lines without a blank line — a wall, even if the rest has markup.
- More than half of the original text is code or quote — passes (it is output, not prose).
Starting numbers 600 / 900 / 6 / one half; they are the `reply_shape` settings (`short`, `paragraph_chars`,
`paragraph_lines`, `code_share`), softer than the chat's, a terminal being more tolerant.

### Modes
| mode | effect |
| --- | --- |
| `off` | nothing — default for roles and background sessions |
| `remind` | the answer is not blocked; the session gets a mark and the next prompt (UserPromptSubmit hook) adds one line: "the last answer was a wall of text — structure: the point in the first line, lists, paragraphs of 3–4 lines" |
| `block` | the stop is blocked once per turn with "rewrite with structure …"; the repeated stop of the same turn (`stop_hook_active`) passes — no loop |
Default for interactive sessions: `remind`; after a week and the metric, the maintainer decides `block`.

### Where the mode lives
Config `reply_shape.mode` (default for sessions with a person), a per-session override in the state kept like the idle
compaction mode, set by `/session-config reply-shape off|remind|block|default` (applied by the prompt hook, as the other
`/session-config` lines). `show` lists it.

### The log and the metric
Each firing appends `{t, session, length, rule, mode}` to a state file; `aia stats` prints firings per 100 answers (answers
counted from the same records). A firing marked false by the maintainer is a line in the same file; `block` is proposed
when false firings are under 5 %.

### Order against `ask_guard`
`ask_guard` first (a question in text blocks first), then the shape check — a single block per stop; a turn blocked by
either is not blocked again by the other on the repeated stop.

## Resolved

Answers of the maintainer, 04.12 (buttons in the harness thread, all the recommended options):

1. **Thresholds:** 600 characters / a paragraph of 900 characters or 6 lines / code or quote over one half passes. Confirmed.
2. **Default mode:** `remind` for sessions with a person, `off` for background sessions and roles; `remind` for a role only
   by the maintainer's word.
3. **Roles in interactive tabs:** a role session in a terminal tab has a person at the other end — it is interactive
   (`remind`). Only background sessions and `-p` count as "no person".
4. **False firings:** the move to `block` waits for less than 5 % false firings over a week.
5. **Language:** characters, not bytes (confirmed by the harness owner).

## Open Questions

None.
