# Change: a check of the shape of the agent's final answer

## Why

The maintainer's rule for every agent session is "not a wall of text": the point first, lists, short paragraphs. It is a
communication principle, not a rule of one project, and today it is only asked for in prose — a long unstructured answer
in a terminal with many tabs is skipped, and the person has to ask again. The plugin already stops a turn that ends with
a question in text (`ask_guard`, `aia-hook stop`): the same point, the same block mechanism, the same test and mutation
cycle fits a shape check. Requested through the harness owner (04.12, maintainer's button on the design) — the full
solution text is `reply-shape-guard-design.md` of that session; its decisions are copied into `design.md` here, so this
repository stands alone.

## What changes

- A new check `reply_shape` runs in `aia-hook stop` after `ask_guard`: it looks at the last text answer of the turn,
  after cutting code blocks and quotes, and decides "wall of text" by fixed rules (design: "What is a wall").
- Three modes: `off`, `remind` (the answer is not blocked; a mark is set and the next prompt gets one reminder line),
  `block` (the stop is blocked once per turn with a "rewrite with structure" reason; the repeated stop passes).
- The mode is per session: `/session-config reply-shape off|remind|block|default`; the default comes from the config
  (`reply_shape.mode`, interactive sessions `remind`, background sessions and roles `off`).
- Thresholds are one settings block in the config, so they are tuned without a release.
- Every firing is logged (session, length, rule, mode); `aia stats` shows firings per 100 answers.

## Out of scope

- Rewriting an answer or judging its meaning — only the form.
- Posts to the chat (`aimost post` has its own check and stays as is).
- Turns without a person (background wake-ups, timers, `-p`).
- A rule line in a project's `AGENTS.md` (the harness owner's part, after the release) and Codex (no hook there).
