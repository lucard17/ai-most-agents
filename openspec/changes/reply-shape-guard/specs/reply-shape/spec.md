# Reply shape — delta for `reply-shape-guard`

## ADDED Requirements

### Requirement: The final answer of a turn is checked for a wall of text
The Stop hook SHALL, after the question check, judge the last text answer of the turn — with code blocks and quotes
cut out — a wall of text when it is longer than the `short` setting (default 600 characters) and has no markdown
element, or has a paragraph longer than `paragraph_chars` (900) or `paragraph_lines` (6) lines; an answer that is more
than `code_share` code or quote passes. A session without a person (background, `-p`) SHALL never be judged.

#### Scenario: a plain 800-character answer
- **WHEN** mode is `block` and the turn's last answer is 800 characters of prose with no markup
- **THEN** the stop is blocked once with a "rewrite with structure" reason, and the repeated stop of the turn passes
Test: `tests/test_reply_shape.py`

### Requirement: Three modes, per session
`off` SHALL do nothing; `remind` SHALL not block, but mark the session so the next prompt carries one reminder line;
`block` SHALL block the stop once per turn. `/session-config reply-shape off|remind|block|default` SHALL set the
session's mode; the default is `reply_shape.mode` of the config.

#### Scenario: remind
- **WHEN** mode is `remind` and an answer is a wall
- **THEN** the stop is not blocked, and the next prompt gets the reminder line once
Test: `tests/test_reply_shape.py`

### Requirement: Every firing is logged and counted
Each firing SHALL be recorded (session, length, rule, mode) and `aia stats` SHALL show firings per 100 answers.
Test: `tests/test_reply_shape.py`
