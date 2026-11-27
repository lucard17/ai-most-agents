# context Specification

## Purpose
A session that does not compact pays for its whole context on every turn, and a model does not see its own context size —
it guesses by "how long the conversation feels", both ways wrong. Three parts: **tiers** — per-session thresholds;
**budget** — a hook that tells the session its real context size and when to compact; **stats** — a read-only view of
whether sessions actually compact.

## Requirements

### Requirement: Thresholds per session, set at launch
`tiers` SHALL map a session name (glob, first match wins) to three numbers: advice %, require `/self-compact` %, and
Claude Code autocompact % (`context.tiers` in config). `aisess tiers settings <name>` prints the JSON for
`claude --settings` (`{"env": {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": …, "AISESS_CONTEXT_TIERS": "a d c"}}`), empty for a name not
listed. Every launch path of the plugin (`tab open/bg`, `compact` resume, `restart` return) MUST pass it — the caller's
environment does not reach a background session, and `--settings` is not kept across `--resume`.

#### Scenario: listed and not
- **WHEN** tiers are `[["review-*", 20, 35, 50]]`
- **THEN** `settings review-42` prints the JSON with 50 and "20 35 50"; `settings scout` prints nothing, code 0
Oracle: `context-tiers.test.sh` (1, 2, 4)

### Requirement: The budget hook tells the real size
A PostToolUse hook SHALL read the tail of the session transcript (last 512 KB), take the last answer's usage
(input + cache read + cache creation) and window (as in `idle`), and with thresholds from `AISESS_CONTEXT_TIERS`
(default `context.default_tiers`, none — silent) add context: at advice % — "context N %: plan a /self-compact at the next
step boundary"; at require % — "context N %: run /self-compact now". Each threshold once per crossing, not on every tool call.
The hook MUST never block and never fail the tool call.

#### Scenario: crossing require
- **WHEN** thresholds are 20 35 50 and the last answer used 380k of 1M
- **THEN** the hook's context says "38 %: run /self-compact now", once
NEW

### Requirement: stats — do sessions compact
`aisess stats [--since YYYY-MM-DD] [--all] [--json]` SHALL show per live session: name, autocompact % and tiers of its
process (from `--settings` in `/proc/<pid>/cmdline`, then environ; a background session's — from the tiers table, marked
`~`), last context (tokens, %), compactions today and total (auto / manual, from `compact_boundary` in the transcript),
time of the last one, and ⚠ when an answer above the autocompact threshold was followed by another request without a
compaction. No known threshold — no ⚠. With ai-most installed — its inbox mode column. Read-only.

#### Scenario: high and not compacting
- **WHEN** autocompact is 50 and the session answered at 62 % and took another request without a boundary
- **THEN** the row shows 62 % and ⚠
Oracle: `context-stats.test.sh` (1.1–1.5)
