# Agent — the layer above provider and session

An **agent** is the package a role lives in: its role text, the harness it runs on, the provider and model, the
session settings it starts with, its home and memory, the plugins of its provider, and (optionally) where it should
live and in what state. Today these are scattered (role `.md`, return recipe, session settings, wake lists); `aia agent`
shows them as one view and adds an optional manifest; the viewing verbs (`show`, `ls`, `check`) write nothing, the writing verbs are below.

| Layer | What it is |
| --- | --- |
| provider | model, key or subscription, window, proxy (`~/.config/providers/<provider>/`) |
| **agent** | the package above, identified by a name |
| session | one running instance of an agent and its switches (recipe, session settings) |

## Manifest

Config key `agent.dirs` (list, default `["~/.config/ai-most-agents/agents"]`). An agent folder is `<dir>/<name>/`; the
manifest is `<dir>/<name>/agent.json`; the folder may also hold `agent.md` (the role text), `agents/`, `skills/`,
`memory/`. The first dir that has `<name>/agent.json` wins. **No manifest is a valid agent with every default**: a flat
role `.md` keeps working.

Schema v1 — all keys optional except `version`:

| Key | Meaning |
| --- | --- |
| `version` | `1` (required) |
| `name`, `description` | free text |
| `role` | path of the role `.md`, relative to the folder; default `agent.md` when it exists |
| `place` | `"local"` or a host name; default `"local"` |
| `state` | `"running"`, `"asleep"` or `"off"`; default none = not managed |
| `sleep` | bool: the nightly `/sleep` |
| `harness`, `provider`, `model` | the agent's own choice |
| `session` | session-setting keys used as the agent's default (`tiers`, `window`, `model`, `ping`/`ping.*`); the session overrides it. Layer "agent" of the effective settings (L2a); an invalid value is skipped with a warning |
| `plugins` | `name@marketplace` to bool: the agent's plugin switches over the provider's own `enabledPlugins`; the session's `plugins` override them (L2a) |
| `secrets` | list of NAMES only |
| `report` | relative path of the agent's report file inside its folder; default `report.md` (see "Report") |
| `fallback` | list of provider aliases: the chain the agent's session moves along on repeated API errors or a full subscription (`docs/fallback.md`); over `fallback.chain` of the config |
| `harnesses` | per-harness options of the agent, `{harness name: object}`; today `claude`: `{"args": [...]}` — the agent's own Claude-harness flags (`--dangerously-skip-permissions`, a wrapper flag like `--wait`), put right after the program and before the default line's `--agent {role} -n {name}`; `{role}` and `{name}` are replaced. An empty `args` means none. This is where the flags that used to sit in the role file's `launch:` line live (`launch_plan.role_launch`) |

An unknown key is a warning, not an error. A manifest value that looks like a secret (the same rules as `aia pack`)
is an error line in `check` naming the key and the rule, never the text.
`Test: tests/test_agent.py::Manifest::test_harness_args_must_be_a_list_of_strings_and_unknown_keys_warn`,
`tests/test_provider_name.py::RoleLaunch::test_the_manifest_harness_args_are_the_roles_flags`,
`tests/test_provider_name.py::RoleLaunch::test_the_manifest_harness_args_replace_an_old_launch_line`.

## Commands (read-only: show, ls, check)

- `aia agent show <name> [--json]` — one block: manifest, role (path, realpath, `description`, `model`, and a mismatch
  flag when the manifest's role and the launched role file differ), harness (and its wake-list entry), recipe, live,
  provider/model/window, session settings with their source (the rows `aia session show` computes), home and whether
  `context.md` exists, memory (`~/.claude/agent-memory/<name>/`, file count), plugins (`enabledPlugins` names of the
  provider's Claude config dir, `-` when unknown), desired state (manifest or default), problems. A name nothing knows
  (no role file, recipe, manifest or wake-list entry) exits 2.
- `aia agent ls [--json]` — the union of role files in `tab.agent_dirs`, recipes, agent folders and wake lists: name,
  harness (wake-list harness, else claude), provider, live/stopped, manifest yes/no, role yes/no.
- `aia agent check <name>` — the manifest's problems, the report's problems and the launch readiness (`readiness.problems`: the
  launcher's provider is in the config, the provider has a key, the model and window fit it); exit 1 when there is an
  error, 0 when clean or only warnings. `Test: tests/test_readiness.py`.

Code: `src/aia/agent.py` (`dirs`, `manifest_path`, `load_manifest`, `view`, `names`, `row`), `src/aia/cli_agent.py`.

Test: tests/test_agent.py::Manifest::test_no_manifest_is_a_valid_agent_with_defaults,
tests/test_agent.py::Manifest::test_manifest_overrides_place_state_and_sleep,
tests/test_agent.py::Manifest::test_unknown_key_is_a_warning_and_check_stays_clean,
tests/test_agent.py::Manifest::test_a_secret_looking_value_fails_check_without_printing_it,
tests/test_agent.py::Manifest::test_the_first_dir_wins,
tests/test_agent.py::Manifest::test_default_dir_is_the_user_config_folder,
tests/test_agent.py::Role::test_role_mismatch_is_flagged_and_a_symlink_to_the_same_file_is_not,
tests/test_agent.py::Listing::test_ls_is_the_union_of_roles_recipes_manifests_and_wake_lists,
tests/test_agent.py::Listing::test_show_unknown_exits_2,
tests/test_agent.py::Show::test_json_shape_is_stable,
tests/test_agent.py::Show::test_session_rows_home_and_memory_come_from_the_world,
tests/test_agent.py::Show::test_plugins_are_read_from_the_providers_claude_dir,
tests/test_agent.py::Show::test_the_manifest_session_dict_is_shown_and_is_the_effective_default.

## The layer (L2a)

The manifest is the default, the session overrides it: explicit flag > session > **agent** > role > provider/process >
config > built-in default (`docs/session-settings.md`). `aia agent show` and `aia session show` print the source `agent`;
`aia agent show` also lists the effective plugin differences with their source (provider/agent/session), `aia launch show`
the plugin layer lines. No manifest changes nothing.
Test: tests/test_agent_layer.py::Precedence, tests/test_agent_layer.py::Plugins,
tests/test_agent.py::Show::test_the_manifest_session_dict_is_shown_and_is_the_effective_default.

## Reconcile (L5a)

`aia agent reconcile [--dry-run] [--json]` is the scheduled pass (`docs/dispatch.md`; `aia dispatch once` is a synonym):
limits, idle, sleep, **desired**, then **ready**. For each agent with a manifest and a `state` it compares the manifest with the world:

| manifest | world | verdict |
| --- | --- | --- |
| `place` is not `local` | - | `not here`, nothing done |
| `running` | not live, has a recipe | `would raise` (apply mode: raised as `aia up <name>` does, under the session lock with wait 0; Busy: skipped this pass) |
| `running` | not live, no recipe | `no recipe`, never raised |
| `running` | raised and failed lately | `backoff until …` (`agent.reconcile_backoff`, state `{state}/agent/reconcile.json`) |
| `off` | live | `should be off` — only reported, never closed |
| `asleep` | any | nothing yet |

Config `agent.reconcile` = `report` (default: only lists) | `apply`; `agent.reconcile_max` (default 2 raises per pass);
`agent.reconcile_backoff` (default 1800 s). `--dry-run` never raises, even in apply mode. The manifest's `sleep: false`
takes the agent out of the nightly `/sleep` (`sleep.roles`); `true` or absent: the old rule. `aia agent ls` shows the
manifest `state` as `desired`; `aia agent show` prints `reconcile: <verdict>`.
Test: tests/test_agent_reconcile.py::Desired, tests/test_agent_reconcile.py::Sleep, tests/test_agent_reconcile.py::Entry.

## Writing verbs (stage W)

`aia agent new | adopt | set | retire | restore` (`src/aia/agent_write.py`) are the only writers of an agent folder
`<agent.dirs[0]>/<name>/` (the panel will call the same code). The name `archive` is reserved.

**One commit per save.** Every write is atomic (`locks.atomic_write_json`) under the lock `agent-<name>`, then ONE commit
in the git repo that holds the folder, subject `chore(agent): <name> <what> (<via>)` (Conventional Commits, ASCII; `via` is `cli`), e.g.
`chore(agent): devops plugins superpowers off (cli)`. Only the agent's own paths are added and committed
(`git add -A -- <paths>`, `git commit -- <paths>`): other uncommitted or staged files of the repo stay as they are. No push.
A folder outside any git repo is written and the commit is skipped with `not in a git repo: written, no commit`. A refusing
commit hook: its message is printed on stderr, the file stays written, exit 1.
Test: tests/test_agent_write.py::New::test_flags_write_the_manifest_and_commit_only_the_folder,
tests/test_agent_write.py::New::test_outside_git_the_file_is_written_and_no_commit_is_made,
tests/test_agent_write.py::New::test_a_refusing_commit_hook_keeps_the_file_and_exits_1,
tests/test_agent_write.py::Set::test_unrelated_dirty_files_are_not_committed.

Quick edits fold: a save whose previous commit is the same agent's own edit (not `new`, `adopt`, `retire`, `restore`),
younger than 5 minutes, not on any remote branch yet and touching only this agent's paths is amended into it — the
subject joins the parts (`chore(agent): devops state off; plugins p@x off (panel)`, over 100 characters → `N changes`),
the body lists them. A pushed commit is never rewritten.
`Test: tests/test_agent_write.py::Squash::test_quick_edits_of_one_agent_fold_into_one_commit`,
`tests/test_agent_write.py::Squash::test_an_old_edit_is_not_folded`,
`tests/test_agent_write.py::Squash::test_a_pushed_edit_is_not_rewritten`,
`tests/test_agent_write.py::Squash::test_another_agent_or_a_lifecycle_step_is_not_folded`.

- `aia agent new <name> [--description TEXT] [--role PATH] [--provider P] [--model M] [--place P] [--state S] [--sleep on|off]
  [--plugin NAME=on|off]... [--yes]` — the wizard. With stdin a terminal and no `--yes`, each value not given as a flag is
  asked (defaults shown in brackets, Enter takes them; a bad answer is asked again; the description is required). `--yes`
  takes the defaults for everything not given (no `state`: not managed). Not a terminal and no `--yes`: a missing required
  flag (`--description`) exits 2 listing it. Values are checked by the manifest rules (`agent.manifest_problems`) and
  `session_settings.check`; a secret-looking value is refused (key path and rule, never the text); an existing agent
  folder or manifest is refused (exit 1).
  Test: tests/test_agent_write.py::New::test_non_tty_without_yes_names_the_missing_flag_and_writes_nothing,
  tests/test_agent_write.py::New::test_yes_takes_the_defaults,
  tests/test_agent_write.py::New::test_an_existing_agent_is_refused,
  tests/test_agent_write.py::New::test_a_secret_looking_value_is_refused_without_echo,
  tests/test_agent_write.py::New::test_a_bad_flag_value_is_a_usage_error,
  tests/test_agent_write.py::New::test_a_scripted_tty_run_asks_what_was_not_given,
  tests/test_agent_write.py::New::test_tty_asks_again_on_a_bad_answer_and_skips_given_flags.
- `aia agent adopt <name>` — a manifest for an existing flat role from what `show` sees: version, name, `description` (role
  frontmatter), `provider` and `model` when a recipe exists, `place: local`; no `state`. Refused when a manifest exists
  (exit 1) or nothing knows the name (exit 2).
  Test: tests/test_agent_write.py::Adopt.
- `aia agent set <name> key=value...` — edits the manifest: top-level keys (`description role place state sleep harness
  provider model`, `secrets=a,b`, `fallback=sub-a,api`), `session.<key>=v` (the session layer; `ping.*` kept in a nested `ping`),
  `plugins.<name@marketplace>=on|off`; `-` removes a key. Checked like `check`: a value that adds an error is refused and
  NOTHING is written or committed. One commit per call naming the changed keys; no change, no commit.
  Test: tests/test_agent_write.py::Set.
- `aia agent retire <name> [--yes]` — without `--yes` prints the plan and changes nothing (exit 0). With `--yes`: closes the
  live session as `aia close <name> --yes` does (it must close, else nothing else changes), removes the recipe, forgets the
  name in the panel registry, and moves the folder to `<dir>/archive/<name>/` with `git mv` (one commit
  `chore(agent): <name> retire (cli)`). The role file, the bot, the inbox, the home and the memory are NOT touched; the plan lists
  their paths so a person can archive them.
  Test: tests/test_agent_write.py::Retire::test_without_yes_it_prints_the_plan_and_changes_nothing,
  tests/test_agent_write.py::Retire::test_yes_closes_forgets_removes_the_recipe_and_git_mvs_to_archive,
  tests/test_agent_write.py::Retire::test_a_session_that_does_not_close_stops_everything,
  tests/test_agent_write.py::Retire::test_outside_git_the_folder_moves_without_a_commit.
- `aia agent restore <name>` — moves `<dir>/archive/<name>/` back (`git mv`, one commit `chore(agent): <name> restore (cli)`) and
  prints `aia up <name>`; it does not raise the agent. Refused when nothing is archived or the folder exists.
  Test: tests/test_agent_write.py::Retire::test_restore_moves_it_back_in_one_commit_and_does_not_raise_it.

## The panel's agent card (L6a)

The panel is one more caller of the core, nothing is re-implemented (`panel/collectors/manifest.py`): `GET /api/agent/view?name=<n>`
is `agent.view` as JSON (the name by the core's `NAME_OK` rule and not `archive`, else 400; `/api/agent` stays the session card);
`POST /api/agent/set {name, items: {key: value|null}}` is `agent_write.apply_set(..., via="panel")` (`null` is `-`, a bool is
on/off), the answer is `{commit: sha|null, note, out, view}` (the new view). The core's refusal is a 400 with its own message
(nothing written), a held agent lock is a 409. One commit per save, as for the CLI (subject ends `(panel)`).
In the session card: every settings row shows its source (`own` — «своё», `agent` — «из агента»); an own value of a key the
manifest's session layer accepts (`tiers window model ping.*`) gets «сделать умолчанием агента» (`POST set session.<key>=<value>`;
the session keeps its own value), only when the agent has a manifest folder (a flat role gets «завести агента» in the section «Агент» instead, L6b). The collapsed
section «Агент» (`&ag=1` in the address) shows the desired state (place, state, sleep — state and sleep are editable), the pass
verdict («Проход агентов» = `aia agent reconcile`), the plugins with two switches — «в агенте» (`plugins.<name>` into the manifest) and
«в сессии» (the existing `POST /api/action {action:"config", changes:{"plugins.<name>": on|off|null}}` = `aia session set`) — and
the problems.
Test: panel/tests/test_agent_manifest.py, panel/tests/test_web_static.py::Static::test_the_agent_section_is_collapsed_by_default_and_its_open_state_is_in_the_address,
panel/tests/test_web_static.py::Static::test_the_settings_rows_say_own_or_from_the_agent_and_offer_make_default_only_with_a_manifest,
panel/tests/test_web_static.py::Static::test_the_panels_text_calls_the_five_minute_pass_the_agents_pass.

## The panel's «завести агента» and «Новый агент» (L6b)

The core exposes the verbs as functions, the CLI calls them too: `agent_write.new(cfg, name, values, via, need_description=True)` and
`agent_write.adopt(cfg, name, via)` return `{path, commit, note, status, text, wrote}` or raise `Refused(message, code)` (the core's words
without the CLI prefix: a taken name, a secret-looking value, a bad value); a held lock raises `locks.Busy`. `via` ends the commit
subject (`(panel)`); the commit takes only the agent's folder, stray files of the repo stay as they are.
`POST /api/agent/adopt {name}` and `POST /api/agent/create {name, description, place?, state?, sleep?, provider?, model?, role?,
plugins?: {name: bool}}` (the old `POST /api/agent/new` stays the session builder of «Конструктор») answer `{commit, note, path, view}`;
a refusal is a 400 with the core's message, a held lock a 409, a failed commit a 400 (the files stay written).
In the session card a flat role shows «завести агента» in the section «Агент» (adopt, then the section shows the manifest). The side
panel head has «+ Новый агент»: the form with the wizard's fields, open state `&nw=1` in the address (the form values are not).
Test: panel/tests/test_agent_manifest.py::New,
panel/tests/test_web_static.py::Static::test_a_flat_role_gets_the_adopt_button_and_the_new_agent_form_is_url_state,
tests/test_agent_write.py::Functions.

## Report (`report.md`, `/report`)

The role says who the agent is (rarely changes), the work home's `context.md` where it is now (every sitting); **`report.md`
says what the agent is for now and how it shows that the purpose is met** (days to weeks). It lives in the agent folder next
to `agent.json` (versioned with the agent, travels in a pack); the manifest key `report` (a relative path inside the folder,
absolute or `..` is an error) renames it, default `report.md`. Format:

- `## Goal now` — 1-3 lines; `## For whom` — who reads the report and what they decide by it; `## Sources` — a list of
  read-only commands and files the report gathers; `## Show` — the sections of the answer, each with its good and bad signs;
- a line `Updated: YYYY-MM-DD`; at most 60 lines.

`aia agent check <name>` adds to the manifest problems: a missing heading, a goal over 3 lines, a missing or invalid `Updated:`,
over 60 lines — warnings; a secret-looking value (the `aia pack` rules; the key path never, the text never printed) — an error.
`aia agent show <name> [--json]` prints `report: <path> (updated <date>, <N> days)` or `report: none`; older than
`agent.report_stale_days` (config, default 14; the `Updated:` date, not the file time) it is marked `[stale: over N days]`; JSON key
`report` = `{path, present, updated, days, stale, stale_days, last}` (`last` — the work home's `report-last.md`: path, mtime, head).
`aia agent report [<name>]` (no name: this session's agent) prints the file (exit 1 and a pointer when there is none), `--path`
its path, `--template` a draft with the headings, the role's description as the starting goal and the home path (writes nothing),
`--write FILE|-` saves a text as `report.md` — atomic, one commit `chore(agent): <name> report (cli)` of that file only, a
secret-looking text refused with nothing written. Only the person's word starts a write.

The skill `/report` (`skills/report/SKILL.md`): reads the agent's `report.md`, gathers exactly what `## Sources` lists with
read-only commands (a source that would change the world is skipped and listed), answers in the format of `## Show`, keeps a
copy as `report-last.md` in the work home (overwritten; date and the report's `Updated:` on top). No `report.md`: one line and a
draft from the template, the role and `context.md`, shown, written only on the person's word. It writes nowhere else and posts
to no chat. `/sleep` (step 6) adds `proposal: refresh report.md (<why>)` to its summary when the report is stale or its goal
contradicts `context.md`; it never edits the file. The panel's section «Агент» shows a read-only line «Отчёт: обновлён … / устарел /
нет файла» with a link to the document tab (`#/sessions?doc=<path>`) and the head of `report-last.md`; no new POST.
Test: tests/test_agent_report.py::Show::test_manifest_key_report_is_accepted_and_typed,
tests/test_agent_report.py::Show::test_no_report_is_none,
tests/test_agent_report.py::Show::test_fresh_report_shows_path_date_and_days,
tests/test_agent_report.py::Show::test_stale_after_the_configured_days,
tests/test_agent_report.py::Show::test_the_manifest_names_another_file,
tests/test_agent_report.py::Show::test_last_report_of_the_home_is_in_the_view,
tests/test_agent_report.py::Check,
tests/test_agent_report.py::Print,
tests/test_agent_report.py::Write,
tests/test_agent_report.py::Skills,
panel/tests/test_agent_report.py.

## Not yet

Later stages: a per-agent `agents/` subset (needs a decision), applying manifest `provider`/`cwd`/`args`; `pack`, `deploy`;
nothing from the panel list is left.
