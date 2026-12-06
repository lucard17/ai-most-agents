## 1. One function
- [ ] 1.1 `claude.session_window(cfg, sid, pid, tokens, model)` with the six sources; unit tests per source and per order pair.
- [ ] 1.2 Hook, `idle.usage`, `stats.collect` call it; remove `_window_override`, `_env_window` and the inline orders.
- [ ] 1.3 The hook finds its `claude` process up the parent chain (one helper with autorun's refusal check once both are merged).

## 2. Per-session setting
- [ ] 2.1 `/session-config window <N>|default`, state file by session id, range check; show line with the source.
- [ ] 2.2 `aia stats`: source column; one deprecation line when a legacy source answered.

## 3. Checks
- [ ] 3.1 Mutations (`tools/mutations-context-window.json`): order swapped (slot before session, legacy before slot,
  table before slot); `[1m]` ignored; table glob ignored; `default` not removing; range not checked; one caller bypassing
  the function.
- [ ] 3.2 Full suite green; README and `skills/session-config` mention `window`.
