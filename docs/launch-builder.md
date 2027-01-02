# Launch builder — behaviour canon

Every place that starts or restarts a `claude` session asks `launch.build` for its arguments instead of assembling
them itself. This file is the source of rules; `Test:` names the tests that keep them.

## Why one builder

A `claude` command line may carry only one effective `--settings`: a second `--settings` **replaces** the first, it
does not merge. The launch is assembled from layers — provider profile, role thresholds and window, the session's own
overrides, explicit flags — and the builder merges them into one `--settings` JSON and one argument list.
`Test: tests/test_launch.py::test_second_layer_never_replaces_the_first`.

## Layers (later = more specific = wins)

1. **provider profile** — the file a `claude-<provider>` launcher passes itself
   (`~/.claude/providers/<provider>.json`, or `$AI_DELEGATE_PROVIDERS_DIR`): its `env` (base URL, default models,
   `CLAUDE_CODE_MAX_CONTEXT_TOKENS`), `model`, `apiKeyHelper`.
2. **role tiers row** — `context.tiers` in the config: `[[name glob, advice, require, autocompact, (window)], …]`,
   first matching row by the session name.
3. **agent manifest** — the manifest's `session` dict (`tiers`, `window`, `model`, `ping`; docs/agent.md), layer `agent`,
   and its `plugins`; it sits between the role row and the session, so the session still wins.
4. **session settings** — the recipe `settings` (`tiers`, `window`, `model`, `plugins`; see [`session-settings.md`](session-settings.md)),
   layer `session` (the old per-session window file, layer `recipe`, was removed: nothing wrote it).
5. **explicit flags** — the caller's own `extra_args`: `--model`, `--settings`, `--resume`, prompts.

## Model and ceilings

- Model: `--model` in the caller's flags (or the flags already assembled by the caller, `have` — the agent's claude-harness flags (`harnesses.claude.args`, an older role `launch:` line) included) → otherwise the session's own `model` setting
  (layer `session`; the builder adds `--model <it>` once) → otherwise the profile's `model` / `ANTHROPIC_MODEL`.
  `Test: tests/test_launch.py::SessionModel`.
- Model aliases `sonnet`, `opus`, `haiku` resolve through the profile's `ANTHROPIC_DEFAULT_<ALIAS>_MODEL` to the real
  model name; the ceiling and the layer display use the resolved model. An alias the profile does not map stays as it
  is and the window is not checked.
  `Test: tests/test_launch.py::test_a_model_alias_resolves_to_the_profiles_model_and_keeps_its_ceiling`.
- Ceilings are hand-written per provider model in `<provider>.aia.json` next to the profile:
  `{"max_context": {"<model>": tokens}}` (the fallback is an `aia` block inside the profile). The `aia` block never
  reaches `--settings`. `Test: tests/test_launch.py::test_the_aia_block_never_reaches_settings`.
- An OAuth subscription (provider object `"oauth": true`) and plain Claude Code have no table of their own: the
  ceiling comes from the static part of the rules `claude.session_window` knows (`launch.rule_ceiling`) — a `[1m]`
  suffix (1M), the config's `context.windows` rows, opus/fable/mythos (1M) and haiku (200k); another family (a bare
  `sonnet` alias) is unknown at launch (the runtime rule sees its tokens). A key gateway keeps its profile table; the
  name rule is not applied there. `aia launch show` writes the ceiling and its source: layer `ceiling` with `table`
  or `rule`.
  `Test: tests/test_launch.py::ClaudeRules::test_an_oauth_opus_1m_window_is_kept_without_a_warning`,
  `tests/test_launch.py::ClaudeRules::test_an_oauth_haiku_window_is_clamped_to_200k_with_a_warning`,
  `tests/test_launch.py::ClaudeRules::test_an_oauth_opus_without_a_window_gets_the_rule_ceiling_and_does_not_warn`,
  `tests/test_launch.py::ClaudeRules::test_an_oauth_sonnet_alias_is_unknown_statically_and_is_not_clamped`,
  `tests/test_launch.py::ClaudeRules::test_plain_claude_uses_the_same_rules`,
  `tests/test_launch.py::ClaudeRules::test_the_rule_agrees_with_the_session_window_rules`,
  `tests/test_launch.py::ClaudeRules::test_launch_show_writes_the_source_of_the_ceiling`.
- Window precedence: session `settings.window` (`session`) → role tiers row
  5th value (`tiers`) → the model's ceiling from a gateway table (`provider`) → the profile's own
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS`. A gateway table ceiling is also its default window (the builder sets
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS`). A rule ceiling only checks and displays: Claude Code's own window stands (layer
  `window` `Claude Code`, layer `rule`); without a ceiling the same line has layer `default` — not a warning. No tiers
  row on a gateway: the table ceiling is the default window.
- A window above the model ceiling is clamped to the ceiling with a warning `window N requested, M applied: ceiling
  of <model>`. The warning that the window is not checked is printed only when a window is set and the ceiling is
  unknown (no table row, none of the rules) — a key gateway with a model outside its table, or a bare `sonnet` alias,
  keeps it.
  `Test: tests/test_launch.py::test_above_the_ceiling_is_clamped_with_a_warning`,
  `tests/test_launch.py::ClaudeRules::test_a_key_provider_keeps_its_table_and_no_name_rule`,
  `tests/test_launch.py::ClaudeRules::test_a_key_provider_warns_about_an_unknown_model_only_when_a_window_is_set`.

## Thresholds

Session `tiers` (layer `session`) win over the role row (layer `tiers`); they are merged into `--settings` env as
`AIA_CONTEXT_TIERS = "<advice> <require> <autocompact>"` and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE = "<autocompact>"`.
`Test: tests/test_launch.py::test_session_tiers_override_the_role_row`.

## Plugins

`launch.plugin_layers` gives the effective plugin map with sources (provider's `enabledPlugins` <- manifest `plugins` <- session
`plugins`); the builder writes the names whose value differs from the provider's own into `enabledPlugins` of the ONE
`--settings`, one layer line `plugin <name>=on|off (agent|session)` each. No difference: no key, no `--settings` of its own,
the argv is the old one. A `--settings` that holds only these switches is a generated snapshot (`generated_settings`,
`person_settings` drop it), so a return never keeps the old switches.
`Test: tests/test_agent_layer.py::Plugins`.

## One `--settings`

- Every `--settings` found in the inputs (`extra_args`: the call's, the agent's claude-harness flags' (manifest `harnesses.claude.args`, an older role `launch:` line), the person's from the recipe) is split out and deep-merged (later wins,
  keys merged, scalars and lists replaced) into ONE `--settings <inline json>` emitted before the caller's other flags.
  `Test: tests/test_launch.py::test_an_explicit_inline_settings_is_merged_and_wins`.
- A profile launcher (`claude-go`, …) passes its profile file itself. When nothing beyond the profile has to be added,
  the builder emits no `--settings` and the launcher's own profile goes through.
- A `--settings` whose value is the launcher's own profile file path is the provider layer, not an explicit layer: it
  must not override the window or thresholds the builder computed (the command line of a provider session shows that
  path). An explicit settings file of another provider or a user JSON is still the explicit layer.
  `Test: tests/test_launch.py::test_the_launchers_own_profile_as_an_explicit_settings_is_not_a_layer`.
- An explicit `--settings` may be inline JSON or a file path (relative — from the session's working directory). An
  unreadable file or invalid JSON is an error; an inline value is never repeated in an error message (it may hold a key).
  `Test: tests/test_launch.py::test_a_broken_inline_json_error_does_not_print_the_value`.

## Bypass flag

The bypass flag is `--dangerously-skip-permissions`. A non-Anthropic provider has no permission classifier, so a
session on it without the flag stops at the first permission question.

- The caller passes `bypass=True` (background/replace/restart launches): the builder adds the flag once, unless the
  flags already have it, or the shell's `claude` wrapper adds it (`restart.wrapper_adds` — only for a plain `claude`
  command typed in a shell, `via_shell`).
- Static check: a provider launcher with a profile, when the config wants the bypass (`tab.bg_args`) and the flag is
  absent, gives a warning; `strict` (restart run) turns it into an error. A restart refuses only when the session needs the
  bypass (the recipe's `args` have it, or the config wants it and the program is a provider) and the return lost it.
  `Test: tests/test_launch.py::test_a_provider_launcher_without_the_flag_is_a_warning_and_strict_makes_it_an_error`,
  `tests/test_restart.py::test_a_provider_return_carries_the_profile_once_and_keeps_the_bypass`.

## What the recorder takes from a command line

A return is built from the recipe alone. A live command line is read in one place, the recorder (`recipe.record`, the
SessionStart hook), and only ONCE per recipe (until it has the `args_observed` mark): `launch.carried` puts into the
recipe's `args` everything of the line except the OWNED set (`launch.OWNED`): the conversation flags and the prompt, a
generated `--settings` (of an inline one only the keys whose value is not the builder's now stay: `launch.person_settings`), a declared
`--model`, `--agent`/`-n`. A hand-written `--settings` (a file path stays a path) and unknown flags are kept; at a return the
hand-written one goes to the builder as the explicit layer (one merged `--settings`). Details and decisions — [`session-lifecycle.md`](session-lifecycle.md).
`Test: tests/test_launch.py::Carried`.

## Static checks (no network, no probe call)

- A listed provider launcher without a profile → warning (`nothing of its address and model is merged`). This is
  also what a router launcher gets (a wrapper that picks the real provider at start, e.g. between two provider
  wrappers): the builder cannot know which profile will apply, so it merges none and adds no `--settings` of its own
  profile; run the session on a concrete provider when the window, the thresholds or the model must be built.
- **Exception — a config-driven launcher** (`claude-minimax` → `bin/claude-compat`, any `claude-<provider>` with no
  profile file): its profile is made from the config object of the provider (`providers.profile_for` /
  `compat_profile`): `model`, `env` (`ANTHROPIC_BASE_URL`, `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL`,
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, the object's `window` → `CLAUDE_CODE_MAX_CONTEXT_TOKENS`), the ceilings
  (`aia.max_context` from `window` for the object's `models`) and `apiKeyHelper` = `<launcher> --aia-key` (the launcher
  prints the key; the key itself is never in the settings or argv). So there is no warning and no gap: the provider
  layer is merged into the one `--settings`, the window is clamped to the object's window, and — for a background
  session (`claude --bg`) — the gateway rides in the arguments: its spare process inherits the daemon's environment,
  not the wrapper's (without this: `No LLM gateway: session stopped`).
  `Test: tests/test_launch.py::CompatProvider`, `tests/test_claude_deepseek.py::Minimax::test_aia_key_prints_the_key_for_the_builders_api_key_helper`.
  The provider folder (`~/.config/providers/<provider>/`: `key`, `proxy`, `tz`, `claude/`) adds its `proxy`/`tz` to that
  `env` (folder → config object) and gives the session its own `CLAUDE_CONFIG_DIR`; see
  [`multi-provider.md`](multi-provider.md).
  `Test: tests/test_providers_dirs.py::CompatProfile`.
- Window clamped, or a set window with no known ceiling → warnings.
- Unreadable explicit `--settings` → error.
- Errors refuse the start in the callers that check (`aia up`, `tab open`, `compact`); `aia launch show` exits 1 on
  errors.

## Commands

- `aia launch show <name>` — the built launch: program, then each layer as `key value (layer)` (`provider`, `model`,
  `window`, `thresholds`, `bypass`), warnings and errors. Settings values and keys are never printed.
  `Test: tests/test_launch.py::test_launch_show_prints_layers_and_warnings_without_secrets`.
- `aia providers limits <provider>` — reads the provider's `<base>/v1/models` (`limit.context`; the base is
  `ANTHROPIC_BASE_URL` without its `/anthropic` or `/v1` tail, or `aia.models_url` of the provider block) and prints
  the difference against the ceilings of `<provider>.aia.json`. Read-only: nothing is written; the profile is edited by
  hand; the key goes only into the request header and is never printed.
  `Test: tests/test_launch.py::test_providers_limits_prints_a_diff_and_writes_nothing`.

## Identity composition

The builder's arguments are for the provider program; an identity (account wrapper) is put in front of it by the
caller: `launch.compose(identity, program, args)` gives `AIA_INNER=<program> AIA_IDENTITY=<identity> <identity> <args>` (plain `claude`:
`AIA_INNER=claude-capped`; no identity — `<program> <args>`, exactly as before), `launch.shell_join` writes it as a shell line
(the value of an assignment is quoted, not the word: a path with a space stays one value), `launch.unset_prefix` adds
`unset AIA_INNER AIA_IDENTITY && ` to a typed line without an identity when this process carries them, and
`launch.runner(identity, program)` gives `(program to run, env to set)` for a launch that is not typed into a shell
(`claude --bg`; `None` removes a variable). The window, thresholds and model are computed for
the provider program, never for the wrapper. Used by `aia tab open|bg`, `aia up`, `aia restart run` and `/self-restart`,
the background resume of idle compaction, and the recipe's `command`.
`Test: tests/test_identity.py::Compose`, `tests/test_identity.py::Starts`.

## One place for "what to run": `launch_plan`

`src/aia/launch_plan.py` decides WHAT a launch runs; the callers only decide where to type it and how to wait. It owns the
program choice (`return_program`, `return_identity`, `declared_program` for a first start from the recipe), the person's recipe
extras (`recipe_extras`, `person_args`), the role files (`role_file`, `role_field`, `role_workdir`, `role_launch`: `tab`
keeps the same names) and three builders over `launch.build`: `bg_plan` (a `claude --bg` argv: `--bg`, `tab.bg_args`,
`--agent`, `-n`, the one `--settings`, extras, `--model`, `--resume` or a fresh start, the prompt; the runner program and
`CLAUDE_CONFIG_DIR` in `Plan.program` / `Plan.env_add`), `return_line` (the line a restart types) and `open_plan` (the line
`aia tab open` types), with `plan(...)` as the one entry (`bg=True` / `False`). Callers: `restart.return_command`,
`tab.cmd_open`, `tab.cmd_bg`, `compact.relaunch_bg`, `recipe` (the recorder). `--agent` is the recipe's (a `tab bg` call
names the role), `-n` the session name, the settings the builder's one; the recipe's `--model` is dropped when the call or the
session's own settings name a model — in EVERY launcher (the background relaunch kept it before). `launch_plan.wait_sid`
is the one way to find the id of the session that came back (`idle=True`: a return in a pane; `after=<old id>`: a `/clear`, until the recipe carries a new id — compact and idle; else a background resume). `deliver.type_one` is the one typing step of a line.
`launch_plan` imports no module that imports it at the top: `recipe` takes it inside functions (the settings and the providers
reach `recipe`), `restart`, `tab` and `compact` import it.
`Test: tests/test_launch_plan.py` (`Program`, `ResumeOrFresh`, `SameLine::test_open_bg_return_and_relaunch_bg_agree`,
`SameLine::test_the_session_model_replaces_the_recipes_model_in_a_relaunch`, `NewSessionId`, `NewSessionId::test_after_waits_for_the_recipe_to_carry_a_new_id`, `TypeOneAndStale`).

## Callers

`aia tab open` / `aia tab bg`, `aia restart run` / `/self-restart` (the return command), background resume in idle
compaction (`compact.py`), `aia up` (through `tab open`), the panel's «Параметры сессии» and «Новый агент» dry runs,
and the thin `tiers.settings` wrapper all pass through `launch.build`.

## Account token under a provider key

A provider profile with an `apiKeyHelper` is launched with `CLAUDE_CODE_OAUTH_TOKEN` set to an empty string in the
builder's `--settings` env: the account token of the user settings would only make Claude Code warn about two credentials,
and the provider's key is the one that must be used. The key is builder-managed, so the recorder never takes the blank for
a personal flag. Test: `tests/test_launch.py` (`test_a_provider_key_helper_blanks_the_account_token`).

The launcher's side of the same rule: `bin/claude-compat` does not export `ANTHROPIC_AUTH_TOKEN` when the effective
(last) `--settings` argument — inline JSON or a file — carries `apiKeyHelper`; the helper (`<launcher> --aia-key`) is
then the only credential, and Claude Code does not warn about two auth sources set. Without such a settings argument
(plain launcher use, direct or through the builder without a merge) the token env stays.
`Test: tests/test_claude_compat.py::ProxyAndSettings::test_a_settings_api_key_helper_is_the_only_auth_source`.
