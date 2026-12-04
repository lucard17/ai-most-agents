# Tasks: reply-shape-guard

Code starts only after the maintainer's «да» on this proposal and design and the answers to the open questions.

- [ ] 1.1 Tests that fail on the current code: an 800-character plain answer is a wall; the same text with a list passes;
  short and code-only answers pass; a 1000-character paragraph inside a marked-up answer fires; the repeated stop passes;
  `remind` sets the mark and the next prompt carries the line; `off` does nothing; a no-person session never fires.
- [ ] 2.1 `reply_shape.py`: cutting code and quotes, the rules, the settings block in `config.py`.
- [ ] 2.2 `hooks.stop` runs it after `ask_guard`; the mark and the reminder on `hooks.prompt`.
- [ ] 3.1 `/session-config reply-shape off|remind|block|default` and its line in `show`.
- [ ] 3.2 The log file and `aia stats` (firings per 100 answers).
- [ ] 4.1 Mutations list (the block condition removed, thresholds, code/quote cut, repeated stop, mode off ignored) and its
  entry in `tools/mutation-tests.json`.
- [ ] 4.2 Spec `openspec/specs/skills` or a new `reply-shape` capability at archive; a decision in `docs/decisions.md`;
  README line.
