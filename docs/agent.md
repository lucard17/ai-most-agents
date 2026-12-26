# Agent — the layer above provider and session

An **agent** is the package a role lives in: its role text, the harness it runs on, the provider and model, the
session settings it starts with, its home and memory, the plugins of its provider, and (optionally) where it should
live and in what state. Today these are scattered (role `.md`, return recipe, session settings, wake lists); `aia agent`
shows them as one read-only view and adds an optional manifest. Stage L1 writes nothing anywhere.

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

An unknown key is a warning, not an error. A manifest value that looks like a secret (the same rules as `aia pack`)
is an error line in `check` naming the key and the rule, never the text.

## Commands (read-only)

- `aia agent show <name> [--json]` — one block: manifest, role (path, realpath, `description`, `model`, and a mismatch
  flag when the manifest's role and the launched role file differ), harness (and its wake-list entry), recipe, live,
  provider/model/window, session settings with their source (the rows `aia session show` computes), home and whether
  `context.md` exists, memory (`~/.claude/agent-memory/<name>/`, file count), plugins (`enabledPlugins` names of the
  provider's Claude config dir, `-` when unknown), desired state (manifest or default), problems. A name nothing knows
  (no role file, recipe, manifest or wake-list entry) exits 2.
- `aia agent ls [--json]` — the union of role files in `tab.agent_dirs`, recipes, agent folders and wake lists: name,
  harness (wake-list harness, else claude), provider, live/stopped, manifest yes/no, role yes/no.
- `aia agent check <name>` — the manifest's problems only; exit 1 when there is an error, 0 when clean or only warnings.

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
limits, idle, sleep, then the step **desired**. For each agent with a manifest and a `state` it compares the manifest with the world:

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

## Not yet

Later stages: a per-agent `agents/` subset (needs a decision), applying manifest `provider`/`cwd`/`args`; `pack`, `deploy`,
`new`, `edit`, `retire`.
