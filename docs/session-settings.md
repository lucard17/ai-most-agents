# Per-session settings — behaviour canon

A named session may override, for itself, its context-compaction thresholds, its context window and its idle-compaction
ping (mode, thresholds, period). The overrides are kept in the session's recipe and edited with `/session-config`.
This file is the source of rules; `Test:` names the test that keeps each rule.

## Storage

`{data}/recipes/<name>.json` may carry an optional `settings` object:

```json
{"tiers": [advice, require, autocompact], "window": 1000000,
 "ping": {"mode": "off|remind|force", "pct": 70, "tokens": 100000, "lead": 600, "growth": 50000, "period": 0}}
```

- Every key is optional; absent — the role or config default answers. A stored value that does not validate is ignored
  (the next source answers).
- Ranges: `tiers` — three integers 1..100, rising (`advice <= require <= autocompact`); `window` — 1000..10000000;
  `ping.mode` — `off`, `remind` or `force`; `ping.pct` — 1..100; `ping.tokens` and `ping.growth` — 0..10000000;
  `ping.lead` and `ping.period` — 0..86400 (seconds).
- `settings` is not a `recipe set` field and never appears in `user_set`. Rewriting the recipe (`recipe.record`,
  `recipe.refresh`) and renaming the session keep it.
  `Test: test_recipe.py::test_rename_keeps_the_settings`, `tests/test_session_settings.py`.

## Layers and precedence

Launch builder (`launch.build`) layers, later wins:

1. provider profile (`claude-<provider>` profile, `<provider>.aia.json` ceilings);
2. role tiers row (`context.tiers`; its 5th value is the role window);
3. the session's recipe `settings`;
4. explicit flags (`extra_args`), including an explicit `--settings` (it is merged last and wins).

- Thresholds: the session's `tiers` wins over the role row (`layer "session"`), and is emitted as `AIA_CONTEXT_TIERS`
  plus `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`. The budget hook reads the session `tiers` first, then the process env
  (`AIA_CONTEXT_TIERS`), then `context.default_tiers`.
  `Test: tests/test_launch.py::test_session_tiers_override_the_role_row`, `tests/test_tiers_budget.py::test_recipe_tiers_override_env`.
- Window precedence: `settings.window` (`layer "session"`) → legacy per-session state file (`"recipe"`) → role tiers row
  window (`"tiers"`) → model ceiling from the provider (`"provider"`) → the profile's own
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS`. A requested window above the model ceiling is clamped and a warning says so.
  `Test: tests/test_launch.py::test_session_window_overrides_the_tiers_window`,
  `tests/test_launch.py::test_session_window_above_the_ceiling_is_clamped_with_a_warning`.
- `aia up` / restart rebuild the launch from the current recipe settings; a builder-generated `--settings` snapshot left
  in the recipe args is dropped, a user-supplied `--settings` is kept as the explicit layer.
  `Test: tests/test_sessions.py::test_no_role_up_rebuilds_settings_from_the_recipe`.
- `aia launch show <name>` and the panel's «Параметры сессии» print the built layers with their layer name.

## One window source

`claude.session_window` is the one place that resolves a session's context window: session `settings.window`
(source `session`), legacy per-session state file (`session`), process `CLAUDE_CODE_MAX_CONTEXT_TOKENS` (`process`),
a `[1m]` model (`model-1m`), config `context.windows` (`config`), legacy `AIA_CONTEXT_WINDOW` / `idle.window` (`legacy`),
the model name rule (`model`). The budget hook, `aia idle` and `aia stats` all ask it.
`Test: tests/test_session_window.py::test_recipe_window_is_the_session_source`.

## Idle compaction ping

Effective options of one session: config `idle` defaults (`pct` 70, `lead` 600, `compact_tokens` 100000,
`min_growth` 50000, `period` 0) overridden by the session's `ping` keys (`tokens` over `compact_tokens`,
`growth` over `min_growth`).

- Mode: the session's `ping.mode` (source `session`) → `aia idle set` mark (`mark`) → role frontmatter
  `idle-compact:` → `remind` (default).
- Token threshold: the session's `ping.tokens` wins over the CLI `--tokens` and the config `compact_tokens`; `0`
  disables the token trigger. `aia idle check` exits 2 only when no layer has a threshold (config, CLI, or some live
  session's `ping.tokens`).
- `period`: minimum seconds between two actions on the same session; the last action time is kept in the idle state
  `last.json` and written only on a real action (dry-run writes nothing). `0` — no extra cooldown (every timer tick).
- `aia idle set <name> <mode>` / `unset <name>` write the session's recipe `ping.mode` when its recipe exists (and clear
  a legacy mark); without a recipe they write a mark. `/session-config compact <mode>|default` and
  `/session-config ping <mode>|default` do the same and clear a legacy mark, so `default` really returns to the role
  default.
  `Test: tests/test_idle.py::SessionSettings::test_idle_set_and_unset_change_the_recipe_ping_mode`,
  `tests/test_session_config.py::test_compact_default_and_mode_set_clear_an_old_mark`.
- `period`, `pct`, `tokens`, `lead`, `growth` overrides: `tests/test_idle.py::SessionSettings`.

## `/session-config`

The `UserPromptSubmit` hook applies the command by the session id and returns one line; the model only relays it.
A setting needs the session's name (`/rename`) and its recipe (written at session start); without them the command
explains and changes nothing.

- `/session-config` — show name, home, recipe, idle compaction mode and source, session ping keys (if any), inbox mode,
  reply shape, context window with source, context thresholds.
- `tiers <a> <r> <c>|default` — session thresholds; `default` drops the override, the role row answers again.
- `window <N>|default` — session window (also clears the legacy state file); `default` drops it.
- `compact off|remind|force|default` — alias of the ping mode.
- `ping` — show effective ping options with sources; `ping off|remind|force|default` — mode;
  `ping <pct|tokens|lead|growth|period> <N>|default` — one option.
- Invalid values keep the current setting and the reply names the range.
- `session_config.compact_tool` in the config is ignored: the recipe is the only storage of the ping mode.
  `Test: tests/test_session_config.py::test_compact_tool_is_ignored`.

## Panel

«Параметры сессии» (`panel/collectors/params.py`) passes the recipe settings to the launch builder, shows the layers
(`session` where the recipe sets them), effective context thresholds, and the row «Пинг» — mode with its source
(the live process row, or the recipe's `agent` for a stopped session) plus the overridden keys.
`Test: panel/tests/test_params.py`.
