# Provider folders and several Claude config dirs — behaviour canon

A provider is a folder and its own launcher (`claude-<provider>` → `bin/claude-compat`): a subscription can have its own
key, proxy, time zone and Claude Code config dir, and its limits, spend and sessions are counted per provider.
This file is the source of rules; `Test:` names the tests that keep them.

## One resolution of the provider

The provider is resolved in ONE place: `src/aia/provider_spec.py` (`spec(cfg, provider, role, env)`, `key_of(...)`).
It owns the precedence: family object < provider object < `agents.<role>.<provider>`; the built-in family defaults
(deepseek, minimax) under them; `<PROVIDER>_MODEL|SUBAGENT_MODEL|BASE_URL|WINDOW|PROXY|TZ|CLAUDE_CONFIG_DIR` over all
of it; the provider folder (`key`, `token`, `proxy`, `tz`, `claude/`); the key and where it came from. The spec never
holds the key value (`key_source` says `folder`, `env` or `<file>:<VAR>`); `key_of` returns it for the process that
uses it. `bin/claude-compat` has no copy of these rules: it asks `aia providers resolve <provider> [--agent ROLE]
--shell --with-key` and, when that fails, stops with exit 2 and a message instead of running with empty values.
`providers.compat_profile(cfg, provider, role)` (the Python `--settings` layer, `launch.build` passes the session
name as the role) is built from the same spec, so a role's own model and the `<PROVIDER>_*` overrides reach it too.
`providers.family_of` stays the one family rule (`spec()["family"]`); `preset` is the object's `preset` or the provider
name (it picks the built-in defaults).
`aia providers ls [--json]` lists the config `providers` table as rows — alias, launcher program and what the spec
resolves for it (preset, model, base_url, window, oauth); read-only, never a key. The list of providers on a machine is
asked here, not copied into role files or docs.

`Test: tests/test_provider_spec.py::Matrix` (the launcher's `--aia-show` equals `spec()` field by field),
`tests/test_provider_spec.py::ProfileFromSpec::test_role_own_model_reaches_the_python_profile_and_the_builder`,
`tests/test_provider_spec.py::ProfileFromSpec::test_env_override_and_family_default_reach_the_profile`,
`tests/test_providers_dirs.py::ProvidersList::test_ls_prints_every_alias_with_its_program_and_model`,
`tests/test_providers_dirs.py::ProvidersList::test_ls_json_is_the_rows`,
`tests/test_providers_dirs.py::ProvidersList::test_ls_refuses_an_extra_argument`.

## The provider folder

`$XDG_CONFIG_HOME/providers/<provider>/` (default `~/.config/providers/<provider>/`, mode 700; `$AIA_PROVIDERS_DIR`
replaces the root in tests) holds:

- `key` — one key per file: the whole trimmed file is the key (`chmod 600`), never printed or put in argv/settings;
- `proxy` — an HTTP proxy URL (`http://host:port`): the session and its limit request go through it;
- `tz` — an IANA time zone name for `TZ`;
- `claude/` — the provider's own Claude Code config dir (mode 700), its `CLAUDE_CONFIG_DIR`.

Values are read in the order: environment `<PROVIDER>_PROXY` / `<PROVIDER>_TZ` / `<PROVIDER>_CLAUDE_CONFIG_DIR`
(provider name upper-cased, `-` → `_`) → the folder's `proxy` / `tz` → the config object's `proxy` / `tz` /
`claude_dir`. The key comes from the folder's `key`; otherwise `<PROVIDER>_API_KEY` → `key_env` → `key_file` with
`key_var_template` (one key per agent) → `key_file` with `key_var` → a `key_file` with neither (`key_var_template` nor
`key_var`): the whole file is the key. `aia providers init <provider> [--proxy URL] [--tz ZONE]` creates the folder
with `claude/`, the optional files and an empty `key` stub (mode 600; paste the key there — unused for an OAuth
subscription); an existing file is kept and no key value is written or read by `init`.
`claude-<provider> --aia-show` prints `proxy=`, `tz=`, `claude_dir=` and only `key=found(source)|missing`.
`Test: tests/test_claude_compat.py::ProviderFolder`,
`tests/test_claude_compat.py::ProxyAndSettings::test_proxy_and_tz_go_to_the_settings_file_and_exported_env`,
`tests/test_providers_dirs.py::ProviderFolder`,
`tests/test_providers_dirs.py::ProvidersInit`.

## Proxy and TZ reach the session

Claude Code's main `~/.claude/settings.json` overrides `HTTPS_PROXY` / `HTTP_PROXY` from the environment, while a
`--settings` file overrides the main settings. So a launcher with a proxy or TZ writes
`<provider folder>/claude-settings.json` (`{"env": {"HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "TZ"}}`, mode 600) and
passes it as `--settings <file>` unless the caller already passed `--settings` (the builder's `--settings` comes last
and carries the same values through `compat_profile`). The launcher also exports `HTTPS_PROXY` / `HTTP_PROXY` /
`ALL_PROXY` and `TZ`; `NO_PROXY` is left alone, or set to `localhost,127.0.0.1,::1,192.168.0.0/16,10.0.0.0/8` when
empty. `providers.compat_profile` adds the folder's proxy/TZ to the profile env (folder → config object), so a
background session and an identity-wrapped launch get them in the one `--settings` as well.
`Test: tests/test_claude_compat.py::ProxyAndSettings::test_existing_settings_arg_skips_the_provider_one`,
`tests/test_claude_compat.py::ProxyAndSettings::test_no_proxy_keeps_a_given_no_proxy`,
`tests/test_providers_dirs.py::CompatProfile`.

## An OAuth subscription provider (Claude subscription)

A Claude subscription has no API key: it is an OAuth login kept in the provider's own `claude/` dir. Its config object
names no key and no base_url — `"sub": {"preset": "claude", "oauth": true}` — with its launcher in `providers`
(`"sub": "claude-sub"` → `bin/claude-compat` symlinked as `~/.local/bin/claude-sub`); `aia providers init sub` makes the
folder and `claude/`. The launcher requires that `claude/` dir (otherwise exit 2 with the init hint), needs no `key` and
no `base_url`, and `--aia-key` is refused (the profile carries no `apiKeyHelper` and no `ANTHROPIC_BASE_URL`); `proxy`,
`tz`, `window` and an optional `model` still come from the folder / the object (`ANTHROPIC_MODEL`). On launch it drops any
gateway/model env of the calling shell (`ANTHROPIC_*`, `CLAUDE_CODE_SUBAGENT_MODEL`), exports the provider's
`CLAUDE_CONFIG_DIR`, proxy and TZ, and keeps the bypass flag as the other launchers; `providers.models` lists Claude's
own aliases (`opus`, `sonnet`, `haiku`) for it (then whatever models the object names).
Signing in: `aia providers login --provider <alias>` / `setup-token --provider <alias>` / `auth-status --provider <alias>`
runs the sign-in command of a provider from the `providers` list (an unknown alias is refused with the list; it prints
`provider <alias> → <launcher> …` and the launcher names the provider, proxy and claude dir); the launcher's
`claude-<provider> auth login` (or `setup-token`) runs the CLI's own command plain — no bypass flag, no
`--settings`, with `CLAUDE_CONFIG_DIR`, proxy and TZ exported. In a terminal Claude Code opens the sign-in link with
`$BROWSER <url>` when `BROWSER` is set (and not `true`), else `xdg-open` — set `BROWSER` to a wrapper that opens only the
intended browser/profile (or `BROWSER=true` to open nothing, copy the printed URL by hand, and paste the redirect code
back at the «Paste code here if prompted» prompt). A long-lived token from `claude setup-token` (one year, inference
only) may be kept in the provider folder's `token` file (mode 600, the whole trimmed file): normal launches export it as
`CLAUDE_CODE_OAUTH_TOKEN`, while `auth` and `setup-token` do not, so a re-login is not overridden by it; `--aia-show`
prints `token=present|absent`, never the value. The limits of a claude-family subscription are read from the status
line snapshot `claude-usage-<launcher>.json` like plain claude (`limits.providers.<alias>: {"source": "claude"}`).
`Test: tests/test_claude_compat.py::OAuthProvider`,
`tests/test_providers_dirs.py::OAuthCompatProfile`.

## The provider's own Claude config dir

When the provider folder has `claude/` (or the config object names `claude_dir`), `claude-compat` exports
`CLAUDE_CONFIG_DIR` and prepares the dir before every launch, idempotently (`src/aia/provider_dir.py`; `aia providers
init` calls the same preparation). The dir starts fresh for a new account — nothing of another account is carried in:
shared pieces of the main `~/.claude` that exist there are symlinked (`CLAUDE.md`, `plugins`, `agents`, `commands`,
`skills`, `agent-memory`, `flow`, `providers`, `statusline-command.sh`, `report-profiles`), never overwriting an existing
entry; `settings.json` is built from the main one through a strict allow-list of checked top-level fields, each with
its type (`cleanupPeriodDays`, `crossSessionInbound`, `effortLevel`, `enabledPlugins`, `extraKnownMarketplaces`, `hooks`,
`idleCompaction`, `model`, `modelSettings`, `permissions`, `preferredNotifChannel`, `skipAutoPermissionPrompt`,
`skipDangerousModePermissionPrompt`, `skipWorkflowUsageWarning`, `statusLine`, `tui`) and a short allow-list of safe env
names (`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY`, `DISABLE_AUTOUPDATER`,
`DISABLE_ERROR_REPORTING`, `DISABLE_TELEMETRY`, `FORCE_HYPERLINK`, `PLAN_DB`, `PLAN_ENV_FILE`) — every other top-level
key or env name (tokens, keys, OAuth, headers, `ANTHROPIC_*`, proxies, TZ, unknown settings) is dropped and named in
`{state}/provider-dir.log` (names only). Writes are atomic with `fsync` (tmp + rename, mode 600); our copy follows the
main file while untouched (a `.aia-settings.sha256` sidecar) and an edited or own valid file is left alone; a corrupted
generated copy is backed up as `settings.json.corrupt-<ts>` and rebuilt; an old symlink to the main settings.json is
replaced by the copy; a missing or invalid main settings.json never breaks the launch (it is logged and not carried);
the main config dir itself is never prepared as a provider dir. `.claude.json` is seeded when none exists
(`hasCompletedOnboarding`, `lastOnboardingVersion`, and `projects` copied from the main `~/.claude.json` only for
directories with `hasTrustDialogAccepted`, plus `hasClaudeMdExternalIncludesApproved` when present) — no `userID`,
`machineID`, `oauthAccount`, caches or statistics, so Claude Code generates new ones for this dir. The launcher also
drops the caller's session/identity variables (`CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`,
`CLAUDE_CODE_CHILD_SESSION`, …), `ANTHROPIC_CUSTOM_HEADERS` and an inherited window before starting; without `claude/`
and no `claude_dir` `CLAUDE_CONFIG_DIR` is unset (the main `~/.claude`).
`Test: tests/test_claude_compat.py::ClaudeConfigDir`,
`tests/test_claude_compat.py::ProxyAndSettings::test_the_calling_sessions_identity_does_not_leak`,
`tests/test_providers_dirs.py::ProvidersInit`.

## Engine: every config dir is read

- `providers.claude_dirs(cfg)` — the main `~/.claude` first, then every existing `<providers root>/<provider>/claude`
  and every `claude_dir` from the config objects, without duplicates (`$AIA_CLAUDE_CONFIG_DIRS`, os.pathsep, replaces
  the list in tests); `providers.claude_dir_for(cfg, program)` — the dir of a `claude-<provider>` launcher, `""` for
  the main one.
- `claude.config_dirs()`, `claude.projects_dirs()` (each `<config dir>/projects`; `$AIA_PROJECTS` stays one dir),
  `claude.transcripts(sid)` → `[(path, config_dir)]`; `claude.transcript(sid)` picks the most recently modified copy
  when the same session id exists in several config dirs (an old copy left in the main dir stops growing after a move),
  `session_title` and `boundaries` find a transcript in any of them.
- `claude.agents()` runs `claude agents --json` once per config dir (with `CLAUDE_CONFIG_DIR`; the main dir drops it)
  and merges the rows, each carrying `_dir`; a fresh interactive session that the command does not list yet (no first
  turn) is added from the dir's own session registry (`<config dir>/sessions/<pid>.json`, `kind: interactive`, alive
  pid with the same `procStart`; row carries `_registry: true`; dead/reused pids and background spares are skipped);
  `live`, `by_name`, `by_sid` work on the merged list. `claude.stop(row)` runs `claude stop` in the row's config dir.
  `Test: tests/test_claude_dirs.py::Dirs::test_a_fresh_interactive_session_not_in_agents_json_comes_from_the_registry`.
- `tab.last_session(name, wd)` searches the project of `wd` in every config dir; `tab.cmd_bg` and
  `compact.relaunch_bg` add `CLAUDE_CONFIG_DIR` to the launcher's env for a provider with its own dir.
- `recipe.record` keeps the observed `claude_dir` (normalized `CLAUDE_CONFIG_DIR`, absent for the main one); it is not
  an editable recipe field.
## The provider by name — the config is the source of the program

A session keeps its provider by the alias of the config `providers` table, not by the launcher program:

- the recipe stores `provider: <alias>`: on every write the alias of the configured launcher is recorded next to
  `launcher` (`providers.alias_of`); a recipe written before that derives the alias on read. `recipe.read` resolves
  `launcher` from `provider` through the config, so re-pointing an alias in the config moves every session of it at the
  next read and return. An alias gone from the config leaves the recorded launcher and every launch refuses by the
  alias (`return_program`, `declared_program`, the recipe's `command` line, the readiness check) with the fix
  `aia session move <name> <provider>` / `aia provider disable <alias> --move-to <provider>`;
- a role file names no provider and no program: the role's own claude-harness flags (`--dangerously-skip-permissions`,
  a wrapper flag like `--wait`) come from the agent's config — `harnesses.claude.args` of its manifest
  (`<agent.dirs>/<role>/agent.json`, [`agent.md`](agent.md)); the default line `tab.launch` supplies the program and
  `--agent {role} -n {name}`. An older role file's `launch:` line is still read as the same flags (a leading program
  word and `--agent`/`-n` pairs are dropped, a `provider:` line is ignored — `launch_plan.role_launch`). The program of
  a start is the session's own config — the recipe's `launcher` (resolved from its `provider`); a session without a
  recipe takes `--provider <alias>` of the call (`aia up <name> --provider P`, `aia tab open --provider P`), else the
  default `tab.launch` (plain `claude`);
- `aia provider disable <alias> --move-to <target> [--dry] [--keep-config]` retires a provider by name: every
  session whose recipe names the alias is moved to the target (`providers.apply`: recipe = target; the files follow at
  each session's next start), a live session is listed and left alone while it runs, role files still naming the alias
  in their frontmatter (`provider:` or a launcher word in `launch:` — an older habit) are listed to be cleaned, and the
  alias is removed from the user config `providers` table — a backup `config.json.bak-<time>-disable-<alias>` is
  written first (`--keep-config` leaves the config). `--dry` writes nothing. Exit 1 when anything was left (live,
  failed, role file, config note), 2 usage or an unknown provider.
`Test: tests/test_provider_name.py::RecipeProvider::test_a_new_recipe_stores_the_provider_name_and_read_resolves_its_launcher`,
`tests/test_provider_name.py::RecipeProvider::test_repointing_the_alias_in_the_config_moves_the_session`,
`tests/test_provider_name.py::RecipeProvider::test_a_provider_gone_from_the_config_is_refused_by_name`,
`tests/test_provider_name.py::RecipeProvider::test_moving_to_another_provider_records_its_name`,
`tests/test_provider_name.py::RoleLaunch::test_the_role_launch_line_is_flags_only`,
`tests/test_provider_name.py::RoleLaunch::test_a_leading_program_word_of_an_older_line_is_dropped`,
`tests/test_provider_name.py::RoleLaunch::test_a_provider_line_of_an_older_file_gives_no_program`,
`tests/test_provider_name.py::RoleLaunch::test_no_launch_line_is_nothing`,
`tests/test_provider_name.py::RoleLaunch::test_the_recipe_command_takes_the_roles_flags_after_the_recipes_launcher`,
`tests/test_provider_name.py::Disable::test_disable_moves_sessions_lists_roles_and_drops_the_alias`,
`tests/test_provider_name.py::Disable::test_dry_changes_nothing`,
`tests/test_provider_name.py::Disable::test_a_live_session_is_left_on_the_old_provider`,
`tests/test_provider_name.py::Disable::test_unknown_provider_is_a_usage_error`.

## Moving a session to another provider

Choosing a provider — the panel, `aia session set provider=…`, `aia session move`, `aia restart run --provider P`,
`aia up --provider P` — writes only the DESIRED state: `providers.apply` records the new launcher (and its alias) in
the recipe; the files do not move then and a copy left in the target cannot refuse the choice. The files are
reconciled with the recipe at every start (`src/aia/session_move.py` `reconcile`; called by `restart._run`,
`tab.cmd_open`, `tab.cmd_bg` and `compact.relaunch_bg` — the return of a restart, `aia up`, `aia tab open`,
`aia tab bg`, the background relaunch, sleep and deliver): actual (where the transcript is) against the desired
provider.
- the transcript `<sid>.jsonl` and its sidecar dir `<sid>/` (subagents, tool-results) move from the config dir they
  actually live in (the provider dir the recipe recorded in `claude_dir`, else the newest copy, of `claude.config_dirs`)
  into the target provider's own config dir, keeping the project dir name; on one filesystem it is an `os.rename`,
  otherwise a copy with a size check and removal of the source; a failed move rolls back what was done;
- a copy of the session already in the target: older than the source → renamed to `<file>.stale-<UTC>` (its sidecar
  dir too) and the move goes on; newer or the same age → the start is refused (`MoveError`: `target already has <path>
  (newer or the same age as <source>)`) and nothing is moved or overwritten; a transcript already in the target (the
  actual dir is the target) is left alone; `$AIA_PROJECTS` pins one projects root for every provider — nothing to move;
- the session's `cwd` is marked trusted in the target `.claude.json` (the target provider dir is prepared first);
- `usage.db` follows the file in one transaction: the `files`/`events`/`toolcalls`/`compacts` rows of the old path (and
  of the sidecar subagent files under it) get the new path, so the next `aia usage update` continues from the same byte
  offset — no re-read, no lost or doubled numbers; events already counted keep their provider, new messages get the
  target provider from the recipe;
- a session `model` setting that belongs to another family (`usage.model_providers`) is reset to the target provider's
  default model (a MiniMax model left in a Go session is a 400); a model of the same family stays; a start with an
  explicit `--model` leaves the session's model setting alone;
- the target provider's window is checked against the session's when a move or a model reset is planned (`window:`
  warnings, nothing is rewritten): the profile env `CLAUDE_CODE_MAX_CONTEXT_TOKENS` against the ceiling of the model
  (`<provider>.aia.json` `max_context`) and the config object's `window`; a session `window` setting above the ceiling
  (the launch clamps it) or differing from the provider's window; a missing provider profile, or a model without a
  ceiling when a window is set, is said so too; an OAuth subscription takes its ceiling from the same rules as
  `claude.session_window` (`launch.rule_ceiling`);
- `--dry` of `providers.apply` (the provider choice) previews the planned move, the older-target rename, the model reset
  and the window warnings, and writes nothing; a newer/equal copy is reported there as `(dry) the next start will
  refuse: …`;
- `aia restart run --provider P` records P first and builds the return line for P; the start then reconciles before
  anything is stopped (a newer/equal target copy refuses there, the model of another family is reset before the return
  line is built) and moves the files once the old process is gone. A restart that refuses while the old process still
  runs puts the recipe file back and nothing has moved; once the old process is gone the change stays;
- `aia provider disable <alias> --move-to <target>` rewrites recipes only; the files follow at each session's next
  start; a live session is left on the old provider until it restarts.
`Test: tests/test_provider_move.py::Move::test_choosing_a_provider_only_records_the_recipe_and_moves_nothing`,
`tests/test_provider_move.py::Move::test_choosing_a_provider_never_refuses_a_copy_in_the_target`,
`tests/test_provider_move.py::Move::test_apply_dry_previews_the_start_work_and_writes_nothing`,
`tests/test_provider_move.py::Move::test_reconcile_moves_transcript_sidecar_trust_usage_and_resets_the_model`,
`tests/test_provider_move.py::Move::test_reconcile_dry_reports_the_move_and_changes_nothing`,
`tests/test_provider_move.py::Move::test_reconciling_twice_moves_once`,
`tests/test_provider_move.py::Move::test_a_same_family_model_stays`,
`tests/test_provider_move.py::Move::test_an_older_copy_in_the_target_is_renamed_stale_and_the_move_goes_on`,
`tests/test_provider_move.py::Move::test_a_newer_or_same_age_copy_in_the_target_refuses_the_start`,
`tests/test_provider_move.py::Move::test_dry_reports_the_refusal_and_raises_nothing`,
`tests/test_provider_move.py::Move::test_a_transcript_already_in_the_target_is_left_alone`,
`tests/test_provider_move.py::Move::test_the_recorded_claude_dir_is_the_source`,
`tests/test_provider_move.py::Move::test_a_stale_profile_window_is_reported_before_the_switch`,
`tests/test_provider_move.py::Move::test_a_session_window_differs_or_exceeds_the_target_ceiling`,
`tests/test_provider_move.py::Move::test_a_matching_window_is_quiet`,
`tests/test_provider_move.py::Move::test_an_oauth_target_takes_the_rule_ceiling_and_is_quiet_for_opus`,
`tests/test_provider_move.py::Move::test_an_oauth_target_clamps_a_big_window_for_a_small_model`,
`tests/test_provider_move.py::Move::test_a_key_provider_with_an_unknown_model_warns_only_when_a_window_is_set`,
`tests/test_restart_provider.py::ReconcileAtStart::test_a_restart_reconciles_before_the_launch`,
`tests/test_restart_provider.py::ReconcileAtStart::test_a_refused_reconcile_stops_the_restart_before_the_exit`,
`tests/test_tab.py::Open::test_open_reconciles_the_files_with_the_desired_provider`,
`tests/test_tab.py::Open::test_open_refuses_when_the_files_cannot_be_reconciled`,
`tests/test_tab.py::Background::test_bg_reconciles_the_files_before_the_launch`,
`tests/test_compact.py::Background::test_relaunch_bg_reconciles_the_files_before_the_resume`,
`tests/test_claude_dirs.py::Dirs::test_transcript_picks_the_most_recent_copy_across_config_dirs`.

`Test: tests/test_providers_dirs.py::ClaudeDirs`, `tests/test_claude_dirs.py::Dirs`,
`tests/test_tab.py::Background::test_bg_of_a_provider_with_own_claude_dir_passes_it`,
`tests/test_compact.py::Background::test_relaunch_bg_passes_the_provider_claude_dir`,
`tests/test_recipe.py::Record::test_claude_dir_is_observed_from_the_hooks_environment`,
`tests/test_recipe.py::Record::test_main_claude_dir_is_not_recorded`.

## Limits, usage and the panel per provider

- `aia limits`: the `go` adapter sends its request through the provider's proxy — options `proxy`, the profile env
  `HTTPS_PROXY` / `HTTP_PROXY`, or the provider folder's `proxy`; the key comes from the launcher's `apiKeyHelper` (the
  folder's `key` included). Two subscriptions are two rows with their own keys and proxies.
- `aia usage update` scans every `projects` dir; an event whose family equals the family of the model-map alias keeps
  the provider its launcher (recipe) gave it — a second subscription of the same family stays itself — while an event
  of another or no family named by `usage.model_providers` is attributed to the map's alias.
- The panel: `sess_index()` reads `sessions/*.json` of every config dir; `ctx_pct(sid)` and `log_model(sid)` look for
  the transcript in every `projects` dir; `collectors.agent.session_json` searches every config dir's `sessions/`.
`Test: tests/test_limits.py::Go::test_a_providers_own_proxy_goes_with_its_own_key`,
`tests/test_limits.py::Go::test_get_json_builds_an_opener_with_the_given_proxy`,
`tests/test_usage_provider.py::Attribution::test_a_second_subscription_of_the_same_family_stays_itself`,
`tests/test_usage_provider.py::Attribution::test_an_old_event_of_another_family_on_the_go_model_moves_to_go`,
`tests/test_usage_provider.py::Attribution::test_transcripts_of_every_provider_config_dir_are_scanned`,
`panel/tests/test_sess_index.py::T::test_a_provider_claude_dir_session_and_transcript_are_seen`.
