# Tasks: idle-compact-tokens

- [x] 1. `idle.compact_tokens` default (config) + second trigger outside the cache window (`_pass`)
- [x] 2. `aia idle check [--tokens N] [--dry-run]` with exit codes 0 / 10 / 2; `once` unchanged contract
- [x] 3. Threshold wording in the reminder (tokens, not cache expiry); docstrings and README config example
- [x] 4. Tests: boundary at the exact threshold, `0` disables, config/CLI override precedence, shared once-per-answer
      between `once` and `check`, exit codes, usage errors, invisible session without a transcript; the old window
      oracle kept over a disabled threshold
- [x] 5. Mutations: new lines (trigger, boundary, exit codes, argument parsing, config default), one re-pinned;
      every line KILL
- [x] 6. Live check with the bridge maintainer on real idle bridge sessions at landing (invited) — 02.12, ai-most ran `aia idle check --tokens 100000`: rc=10, three sessions reminded, form approved
- [x] 7. On merge: README shipped to l17's eyes via the plugin cache update (version bump 0.3.4 released with this release)
