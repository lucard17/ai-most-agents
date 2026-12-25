# Per-session settings — behaviour canon

A named session may override, for itself, its context-compaction thresholds, its context window, its model and its
idle-compaction ping (mode, thresholds, period). The overrides are kept in the session's recipe and edited with
`/session-config` or `aia session set`.
This file is the source of rules; `Test:` names the test that keeps each rule.

## Storage

`{data}/recipes/<name>.json` may carry an optional `settings` object:

```json
{"tiers": [advice, require, autocompact], "window": 1000000, "model": "<a --model value>",
 "ping": {"mode": "off|remind|force", "action": "compact|clear", "pct": 70, "tokens": 500000, "lead": 600, "growth": 50000, "period": 0}}
```

- Every key is optional; absent — the role or config default answers. A stored value that does not validate is ignored
  (the next source answers).
- Ranges: `tiers` — three integers 1..100, rising (`advice <= require <= autocompact`); `window` — 1000..10000000;
  `ping.mode` — `off`, `remind` or `force`; `ping.action` — `compact` or `clear` (what the scheduled reset does:
  `/compact` or `/clear`; the config default is `compact.action`, `compact`); `ping.pct` — 1..100; `ping.tokens` and `ping.growth` — 0..10000000;
  `ping.lead` and `ping.period` — 0..86400 (seconds); `model` — the rule of a `--model` value (latin letters of any case,
  digits and `. _ / ~ : @ + [ ] -`, starting with a letter, digit or `~`, at most 101 characters, no spaces).
- `settings` is not a `recipe set` field and never appears in `user_set`. Rewriting the recipe (`recipe.record`,
  `recipe.refresh`) and renaming the session keep it.
  `Test: test_recipe.py::test_rename_keeps_the_settings`, `tests/test_session_settings.py`.
- The per-role settings stores (Codex, OpenCode) are one generic store, `session_settings.store_of|store_set_values|
  store_path(<harness>, <role>)`; `codex_*` / `opencode_*` are its two named faces, and callers reach it as
  `harness.get(<name>).settings_of|settings_set|settings_path` (capability `settings`; `/session-config` finds the role of
  a session id through every such harness of the registry).
- A **Codex role** (`adapter = "codex"`) has no Claude recipe: its `settings` object lives in
  `{data}/codex-settings/<role>.json` (a stale Claude recipe of the same name is not theirs; same keys and validation,
  accessed by `session_settings.codex_of|codex_set_value`). `codex.launch_argv` applies `model` (`-m`) and `window`
  (`-c model_context_window=<N>`, replacing a wake-list override) at the next start; `aia hook budget` reads `tiers`;
  `aia idle` reads `ping` and `ping.mode`.
  `Test: tests/test_session_config.py::CodexConfig`, `tests/test_codex.py::Budget`,
  `tests/test_idle.py::CodexIdle::test_codex_ping_settings_drive_the_idle_pass`,
  `tests/test_compact.py::ClearSettings::test_ping_action_setting_accepts_only_compact_or_clear`.
- An **OpenCode role** (`adapter = "opencode"`) has its settings in `{data}/opencode-settings/<role>.json`
  (`session_settings.opencode_of|opencode_set_value`, same keys and validation; `aia session-config` resolves the role
  by the shell's `--cwd`, `/session-config` by the session id of the bridge map). `model` is applied through the V2
  service API at the next `aia up`/`aia restart run`, `window` overrides the window used by the idle trigger and the
  config display, `ping`/`ping.mode` drive `aia idle`; `tiers` are stored but OpenCode has no PostToolUse hook to
  deliver budget advice. `Test: tests/test_opencode.py::Settings::test_opencode_settings_file_and_validation`,
  `tests/test_opencode.py::Settings::test_session_config_for_an_opencode_role`,
  `tests/test_opencode.py::Up::test_session_model_setting_is_applied_at_up`.

## Layers and precedence

Launch builder (`launch.build`) layers, later wins:

1. provider profile (`claude-<provider>` profile, `<provider>.aia.json` ceilings);
2. role tiers row (`context.tiers`; its 5th value is the role window);
3. **the agent manifest's `session` dict** (`<agent.dirs>/<name>/agent.json`, docs/agent.md) — the agent's default, layer
   `agent`; read in ONE place, `session_settings.agent_layer` (validated key by key like `aia session set`: an invalid
   value or a key that is not a settings key is skipped with a warning, never an error). It is stronger than the role
   row and the config, weaker than the session's own settings;
4. the session's recipe `settings` (thresholds, window, model, plugins);
5. explicit flags (`extra_args`), including an explicit `--settings` (it is merged last and wins).

- **The agent layer** — for `tiers`, `window`, `model` and `ping.*` the order is: explicit flag → session → **agent**
  (`agent`) → role → provider / process → config → built-in default. Where each concept is resolved it asks the layer
  there, not its callers: `effective.tiers`, `effective.ping`, `idle.mode_of` (session, mark, agent, role), `claude.session_window`,
  `launch.build` (model, window, thresholds), `session_settings.{tiers,window,ping,model}_of`. `aia session show` prints
  the source word `agent` and `own` stays empty (the value is not the session's own). Restart keys act at the next start,
  as for a session's own values. A manifest value for `provider`, `identity`, `cwd`, `args`, `inbox_mode`, `home`,
  `reply_shape` is not applied (warning: those live in the recipe or the bridge, not in the settings block).
  `Test: tests/test_agent_layer.py::Precedence`.
- **`plugins`** — a session key `plugins` (a map `name@marketplace` -> bool), set with
  `aia session set <name> plugins.<plugin@marketplace>=on|off|-` (`-` or `default` removes the session's own value: back to
  the agent's, else the provider's; a bad name or word writes nothing; acts at the next start). Effective map: the provider's
  own `enabledPlugins` (its Claude config dir) <- the manifest's top-level `plugins` <- the session's `plugins`. The builder
  writes only the DIFFERENCE from the provider's map as `enabledPlugins` into the ONE `--settings` (a name off in the
  provider's map and not listed counts as off); with no difference nothing is added and the launch stays byte-identical. A
  `--settings` of a returning command line that carries only these switches is the builder's own snapshot, not the person's
  layer. Verified live on a non-Anthropic provider: Claude Code honours `enabledPlugins` from `--settings` (a plugin set
  to false is absent from the `system/init` plugin list). `aia launch show` prints one line `plugin <name>=on|off
  (agent|session)` per difference; `aia session show` prints `plugins.<name>` rows with the source; `aia agent show` lists
  the effective differences. `Test: tests/test_agent_layer.py::Plugins`.
- Thresholds: the session's `tiers` wins over the agent's, which wins over the role row (`layer "session"`), and is emitted as `AIA_CONTEXT_TIERS`
  plus `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`.
- **The one order of thresholds** (`effective.tiers(cfg, name|sid)` → `(advice, require, autocompact), source`; the budget
  hook, the Codex hook, `aia stats`, the launch builder, `aia session show` and `/session-config` all ask it): session
  `tiers` (`session`) → the role row of `context.tiers` (`role`) → the process's own `AIA_CONTEXT_TIERS` (`process`) →
  `context.default_tiers` (`config`; two values: no autocompact tier) → none (`Claude Code default`). The builder asks
  with `fallback=False` (only session and role: it emits what the session or the role set); a show asks with
  `env=False` (the caller's environment is not the session's). The same words print everywhere
  (`effective.describe_tiers`: `20/35/50 % (session)`).
  `Test: tests/test_effective.py::TiersOrder`, `tests/test_effective.py::AllCallersAgree`,
  `tests/test_launch.py::test_session_tiers_override_the_role_row`, `tests/test_tiers_budget.py::test_recipe_tiers_override_env`.
- Model: an explicit `--model` of the very call (`aia up|restart run|tab open|tab bg --model`) → the session's `model` (`layer "session"`) → the role's launch line / provider profile. Every path that
  starts a session applies it when the call has no `--model` of its own: `restart.return_command` (the recipe's
  old `--model` is replaced, once), `compact.relaunch_bg`, `tab.cmd_open` (the role's launch line's `--model` is
  replaced whenever the session has a model or the call has its own: two `--model` would make the builder take the
  first for the window ceiling), `tab.cmd_bg`, `sessions.up` (also replacing the recipe's `--model`). The recipe recorder
  (`recipe.record`) never copies the session's model into the recipe's `args`. A session model REPLACES the recipe's
  `--model` on a restart.
  **Clearing the model.** The editor remembers the model it last put on the session in the recipe field
  `applied_model` (kept when the setting is cleared). A restart (`return_command`) and `aia up` from the recipe drop a
  `--model` equal to `applied_model` when the session model is not set, so the provider/role default applies and the
  window follows it; the recorder forgets `applied_model` once the session runs without that flag. Until the restart
  `aia session show` says `value` = what will run, `live` = the old model, `pending: true`. A `--model` nobody set
  through the editor (e.g. from the launch line) survives a restart when the session model is not set, and `show`
  warns about it.
  `Test: tests/test_launch.py::SessionModel`, `tests/test_restart.py::SessionModelReturn`,
  `tests/test_session_edit.py::ClearModel`, `tests/test_tab.py` (`test_up_with_a_model_replaces_the_roles_launch_lines_model`,
  `test_the_calls_model_replaces_the_roles_launch_lines_model_without_a_session_model`),
  `tests/test_compact.py` (`test_relaunch_bg_uses_the_session_model`),
  `tests/test_tab.py` (`test_the_session_model_is_added_and_beats_the_roles_launch_line`),
  `tests/test_sessions.py` (`test_no_role_up_puts_the_session_model_in_place_of_the_recipes_and_the_explicit_one_wins`).
- Window precedence: `settings.window` (`layer "session"`) → the agent's (`"agent"`) → role tiers row
  window (`"tiers"`) → model ceiling from the profile table (`"provider"`) → the profile's own
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS`. An OAuth subscription or plain Claude Code has no table: its ceiling comes from
  the static rules `claude.session_window` knows (`launch.rule_ceiling`) and only checks and displays — Claude Code's
  own window stands (`window` `Claude Code`, layer `rule`). A requested window above the model ceiling is clamped and
  a warning says so.
  `Test: tests/test_launch.py::test_session_window_overrides_the_tiers_window`,
  `tests/test_launch.py::test_session_window_above_the_ceiling_is_clamped_with_a_warning`,
  `tests/test_launch.py::ClaudeRules::test_an_oauth_haiku_window_is_clamped_to_200k_with_a_warning`.
- `aia up` / restart rebuild the launch from the current recipe settings; a builder-generated `--settings` snapshot left
  in the recipe args is dropped, a user-supplied `--settings` is kept as the explicit layer.
  `Test: tests/test_sessions.py::test_no_role_up_rebuilds_settings_from_the_recipe`.
- `aia launch show <name>` and the panel's «Параметры сессии» print the built layers with their layer name.

## One window source

`effective.window` (the body is `claude.session_window`) is the one place that resolves a session's context window:
session `settings.window` (source `session`), process `CLAUDE_CODE_MAX_CONTEXT_TOKENS` (`process`),
a `[1m]` model (`model-1m`), config `context.windows` (`config`), the model name rule (`model`). The budget hook,
`aia idle`, `aia stats` and every show ask it. Removed (nothing wrote them): the `{state}/window/<sid>` file as a
setting, `AIA_CONTEXT_WINDOW`, `idle.window` — they answer nothing now.
`Test: tests/test_session_window.py::test_the_removed_legacy_sources_answer_nothing`,
A `settings.window` above the model's ceiling is capped at it, as the launch builder caps it (`launch.ceiling_of`: the
launcher from the recipe, the model from `settings.model`, else the observed one): Claude Code really runs on the
ceiling, so the tiers count from it. Without a known ceiling, or under it, the window stands.
`Test: tests/test_session_window.py::test_recipe_window_is_the_session_source`,
`tests/test_session_window.py::test_recipe_window_above_the_model_ceiling_is_capped`,
`tests/test_session_window.py::test_recipe_window_under_the_ceiling_is_unchanged`.

## Idle compaction ping

Effective options of one session (`effective.ping(cfg, name)`: the `idle` section over `config.DEFAULTS`, the one place
the defaults live; idle, `/session-config ping` and `aia session show` all ask it —
`Test: tests/test_effective.py::Ping`): config `idle` defaults (`pct` 70, `lead` 600, `compact_pct` 50,
`min_growth` 50000, `period` 0; `compact_tokens` unset — an explicit absolute threshold) overridden by the session's
`ping` keys (`tokens` over `compact_pct`/`compact_tokens`, `growth` over `min_growth`).

- Mode: the session's `ping.mode` (source `session`) → `aia idle set` mark (`mark`) → role frontmatter
  `idle-compact:` → `remind` (default).
- Token threshold: the session's `ping.tokens` wins over the CLI `--tokens` and the config (`compact_pct` % of the
  session window by default; `compact_tokens` an absolute threshold); `0` disables the token trigger. `aia idle check`
  exits 2 only when no layer has a threshold (config, CLI, or some live session's `ping.tokens`).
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
- `window <N>|default` — session window; `default` drops it. After `window` or `tiers` (here and in
  `aia session set`) the reply says: "takes effect in Claude Code after a restart: aia restart run <name>" — the hooks
  (budget, idle, stats) use the new value at once, Claude Code itself reads both at its start (`WHEN` = `restart`).
  `Test: tests/test_effective.py::RestartNote`.
- `compact off|remind|force|default` — alias of the ping mode.
- `ping` — show effective ping options with sources; `ping off|remind|force|default` — mode;
  `ping <pct|tokens|lead|growth|period> <N>|default` — one option.
- Invalid values keep the current setting and the reply names the range.
- `session_config.compact_tool` in the config is ignored: the recipe is the only storage of the ping mode.
  `Test: tests/test_session_config.py::test_compact_tool_is_ignored`.

### Codex roles

`aia session-config [args…]` (skill `$ai-most-agents:session-config`; the Codex role runs it in Bash and relays the
answer) gives a Codex role the same answers: show (name, home, model, idle compaction, ping, inbox mode, context
window from the current rollout plus any session override, thresholds, reply shape), `mode`, `pin`, `compact`, `ping`,
`tiers`, `window`, `model` and `reply-shape`; invalid values keep the setting and name the range; `window`/`model`
apply at the next start (`$ai-most-agents:self-restart`). Settings stay in `{data}/codex-settings/<role>.json`;
`reply-shape` uses the per-session mode file keyed by the session id (see
[`hooks-and-work-home.md`](hooks-and-work-home.md) — the Codex Stop hook runs the same checks).
`Test: tests/test_session_config.py::CodexConfig`.

## `aia session show|set` — the editor's engine

`aia session move <name> <provider> [--model M] [--dry] [--json]` — the same as `set provider=<provider> model=<M|default>`
(see `docs/session-lifecycle.md`, «One domain»).

`session_edit` is the one place that validates and writes a session's whole configuration; the CLI and the panel use it.
Editable keys and when each acts:

| key | acts | stored in |
| --- | --- | --- |
| `provider` | next start | recipe `launcher` (`providers.apply`; an identity is kept, see below) |
| `identity` | next start | recipe `identity` (`recipe.set_field`) |
| `model`, `window`, `tiers` | next start | recipe `settings` |
| `cwd` | next start | recipe `cwd` (an existing directory; marks `user_set`) |
| `args` | next start | recipe `args` (the person's own extras, ONE shell-quoted line; split by `shlex`, an empty line or `default` clears; marks `args_observed` and `user_set`) |
| `ping.mode`, `ping.pct`, `ping.tokens`, `ping.lead`, `ping.growth`, `ping.period` | at once | recipe `settings` |
| `inbox_mode` (`cli`, `chat`, `auto`) | at once | the ai-most bridge (`aimost inbox mode`) |
| `home` (a directory, created; `off` unpins) | at once | the work-home pin of the session id |
| `reply_shape` (`off`, `remind`, `block`, `default`) | at once | the reply-shape state of the session id |

Not editable: the role (`--agent`, kept by Claude Code in the transcript), the bypass flag (it comes from the launcher
and `tab.bg_args`), remote and mcode agents. `provider`, `cwd` and `inbox_mode` cannot be cleared (`identity` can: no wrapper); every other key is
cleared with `None` / `default` (`home`: `off`). The session id of `home` and `reply_shape` is the live session's, else
the recipe's `session_id`.

- `aia session show <name> [--json]` — per key: the effective `value`, the recipe's `own` value (null when unset), its
  `source` (`session`, `role`, `provider`, `config`, `default`, `recipe`), `choices`, `range`, `when` (`now` or
  `restart`), `live` (what the live process runs on for that key — launcher name, `--model` value, window, tiers list,
  cwd, for `args` the live line's own extras as one shell-quoted line — or null when not live or unknown; other keys are
  always null), `detail` (a short display note or null) and
  `pending`: a launch-time key whose recipe value differs from what the live process runs on
  (`CLAUDE_CODE_MAX_CONTEXT_TOKENS` and `AIA_CONTEXT_TIERS` of its command line or environment, its `--model`,
  `AIA_LAUNCHER` or `AIA_IDENTITY`, its cwd; for `args` the person's extras a return would put on the line, from the
  recipe and from the live line). A session that is not live, and a background session whose process is the daemon's, have no
  pending key. Also `name`, `live`, `kind`, `providers`, `models` (per provider alias, from the profiles) and
  `warnings`. No secrets and no environment values are ever in it.
  `inbox_mode` `value`/`own` is exactly `cli`, `chat` or `auto`; the bridge's status text is never copied: `detail` is
  built from the mode words only (`auto, answered in chat`), so no thread id, time or user name can reach it.
  `tiers` `value` is three integers or null; the config's `context.default_tiers` is the hook's built-in default and
  may have only two (advice, require — no autocompact tier): then `value` is null and `detail` says
  `default 60/75 (advice/require; no autocompact tier)`.
  `Test: tests/test_session_edit.py::Show`, `tests/test_session_edit.py::Pending`.
- `aia session set <name> <key>=<value>… [--dry] [--json]` — validate every change by the rules of `/session-config`
  (and `tab.MODEL` for the model), then write; one bad value and nothing is written (all-or-nothing); `--dry` only
  validates. Everything that can fail is checked before the first write, including that a `home` folder can be created.
  The inbox mode is written first (the bridge is the one write that can fail on the far side), then the settings, the
  provider, the cwd, the args, the home pin and the reply shape. A write that still fails stops the rest and never raises: the
  answer is `{"applied": {...}, "restart": [...], "now": [...], "errors": {key: short message}, "written": [...]}`;
  `written` lists the keys that WERE written (empty on a validation failure and on `--dry`), and after a failed write
  `applied`, `restart` and `now` are empty. Error messages never carry the bridge's own text. The CLI prints
  `written before the failure: …` and exits 1. Exit 0 done, 1 refused or invalid or no recipe, 2 usage.
  `Test: tests/test_session_edit.py::Apply`, `tests/test_session_edit.py::WriteFailures`, `tests/test_session_edit.py::Cli`.
- Paths: the session's own project config (`config.load(<recipe cwd>)`: providers, protected launchers, idle, context)
  decides, never the caller's directory. A relative `home` is resolved against that project's root like
  `/session-config pin` does; a `cwd` must be absolute or start with `~`, a relative one is refused.
  `Test: tests/test_session_edit.py::Paths`.
- `inbox_mode=cli` is refused for a background session also when it is not running (the recipe's `kind`).
  `Test: tests/test_session_edit.py::Nits`.
- `models` of plain `claude` are the aliases `opus`, `sonnet`, `haiku`; provider aliases list what their profiles name.
  `Test: tests/test_session_edit.py::Nits::test_plain_claude_lists_its_model_aliases`.
- `/session-config` and the editor write through the same functions (`session_settings.set_values`,
  `session_config.set_inbox_mode|pin|unpin`, `providers.apply`, `recipe.set_field`).
  `Test: tests/test_session_edit.py::Apply::test_session_config_still_writes_the_same_values`.

## Identity (the account wrapper)

The identity is the account a session works under: a wrapper program (a bot's git and host-CLI configuration, push
credentials) that ends with an `exec` of the program that runs claude. It is independent of the provider, which is the
model backend (`claude-go`, …). Changing one never changes the other.

- Contract of a wrapper (files outside this repo): it exports `AIA_LAUNCHER=<its own name>`, then ends with
  `exec "${AIA_INNER:-claude-capped}" …` — one line: the program named by the environment variable `AIA_INNER`,
  `claude-capped` when it is unset. **Every start path sets both variables itself** (`launch.compose` / `launch.runner`):
  `AIA_INNER=<provider program>` (plain claude: `claude-capped`) and `AIA_IDENTITY=<the identity>` — so an inner provider
  wrapper that overwrites `AIA_LAUNCHER` (`claude-go` exports `AIA_LAUNCHER=claude-go`) cannot make the session forget its
  account: the next SessionStart hook sees `AIA_IDENTITY`. A launch WITHOUT an identity removes both from the environment it
  hands on (a typed line starts with `unset AIA_INNER AIA_IDENTITY && ` when the starting process carries them; `claude --bg`
  starts remove them; the fresh-environment script drops them), so nothing leaks from the session that starts it.
  `Test: tests/test_identity.py::Review`. An old wrapper with a hard `exec claude-capped …` is brought to this by `aia identity fix <name>` (diff first, backup, undo) — see [`recipes-and-restart.md`](recipes-and-restart.md), "Wrapper contract".
- Discovery: `providers.identities(cfg)` — the sorted names of executables on `PATH` whose name starts with a
  `protected_launcher_prefixes` entry, plus the config list `identities`. Names only; a wrapper is never read.
- Key `identity` of `aia session show|set`: `when restart`; `choices` = the discovered list; `own` = the recipe's identity (whoever recorded it — the person or the hook; `null` when none), so a recorded one can be cleared; `pending` when the recipe identity differs from the live process's (`AIA_IDENTITY`, else
  `AIA_LAUNCHER` when it names an identity; none = no wrapper). `identity=default` (or `-`, `none`) clears it: no wrapper.
  A name that is not discovered is refused and nothing is written. The `provider` key's `live` is the live
  `AIA_LAUNCHER` unless that names an identity (a wrapper on its own is plain claude underneath).
  `Test: tests/test_identity.py::Editor`.
- `aia check` / `aia up` report «the wrapper does not run AIA_INNER» when a recipe has a provider and an identity but the
  live `AIA_LAUNCHER` shows only the identity (the provider wrapper that should have run under it left no mark).
  `Test: tests/test_identity.py::Review::test_the_wrapper_that_does_not_run_aia_inner_is_reported`.
- A provider change keeps the identity. A provider alias whose program is itself an identity wrapper is refused
  (choose it as the identity). The old guard (`protected_launcher_prefixes` refusing a provider change) is gone: an old
  recipe whose `launcher` starts with a protected prefix is migrated by reading it (`identity=<it>`, `launcher` unset,
  the `user_set` mark follows; the file is rewritten in the new shape by the next write), so there is nothing left to
  refuse; `aia recipe set <name> launcher <wrapper>` with such a name is recorded as the identity.
  `Test: tests/test_identity.py::Recipe`, `tests/test_sessions.py::Providers::test_a_provider_change_keeps_the_identity`.

## `aia session copy <from> <to> [--dry] [--json]`

A new named session from the recipe of `<from>`: its role (`agent`), `identity`, `launcher`, `args` (the bypass flag
and the like), `settings` and the directory a start needs — under a NEW name, with no `session_id` (a fresh conversation)
and no work home (the default home is created when the session starts). The person's marks (`agent`, `launcher`,
`identity` in `user_set`) travel; the environment mark, the applied model and the id do not. Exit 1: no recipe for
`<from>`, `<to>` is not a valid session name, a recipe or a live session of that name exists (the recipe file is linked into
place, so two copies racing for one name cannot both succeed), the source is a background session (a copy is always
interactive) or its provider is unknown (`launcher_unknown`: set it first); 2: usage. The copy marks `launcher` and `identity`
as the person's words (`user_set`): a start takes them from the recipe only then, the hook of the new process rewrites the
rest. A copy of a session without a role file starts with `--agent <role>` (no transcript carries it yet). The answer
(`{"from", "to", "dry", "copied": [field names]}`, or `{"error"}` with `--json`) names fields only: no flags, no
settings values, no paths. Start the copy with `aia up <to>`.
`Test: tests/test_identity.py::Copy`.

## Panel

«Параметры сессии» (`panel/collectors/params.py`) passes the recipe settings to the launch builder, shows the layers
(`session` where the recipe sets them), effective context thresholds, and the row «Пинг» — mode with its source
(the live process row, or the recipe's `agent` for a stopped session) plus the overridden keys.
`Test: panel/tests/test_params.py`.
