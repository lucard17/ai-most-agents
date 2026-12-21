# OpenCode V2 roles (`opencode2`)

OpenCode V2 (2.6.6, the npm `@opencode/cli`, binary `opencode2`; `opencode` on `PATH` is V1 1.14.31 on this machine) is
the third non-Claude harness in `aia`, next to Codex and mcode. An `opencode` role is a wake-list entry
`~/.config/aimost/wake.list` (`adapter = "opencode"`; env `AIA_OPENCODE_WAKE_LIST`, config `opencode.wake_list`), not a
Claude session: no Claude transcript, no `claude agents --json` row, no Claude recipe.

## Role entry and session map

- `args`: `--cwd <dir>` (the role's working directory; the engine reads it out and opens the tmux window there, the
  bridge strips it before `opencode run --session <id>`), `-m/--model <provider/model>`, `--agent <id>`, and the rest
  passed to the TUI (`--auto`, `--standalone`, …). `relaunch` is the bridge's rule for waking a closed role.
- Session map `~/.local/state/aimost/adapters/opencode-sessions.json` — a plain JSON object `{role: "ses_..."}`, shared
  with the bridge (`AIMOST_STATE_DIR`, env `AIA_OPENCODE_SESSIONS`, config `opencode.sessions_map`). The engine reads
  it, and when `aia up` creates a session for a role with no mapping it writes `note_session` (first wins: an existing
  entry of the role or an id owned by another role is never overwritten).
- Paths: service discovery `<state>/opencode/service.json` (`{id, version, url, pid, password}`; env
  `AIA_OPENCODE_SERVICE`), database `<data>/opencode/opencode.db` (env `AIA_OPENCODE_DB`), binary `opencode2` (env
  `AIMOST_OPENCODE_BIN`, config `opencode.command`). V2 reads `CLAUDE.md`/`AGENTS.md` and `~/.claude/skills` too.

`Test: tests/test_opencode.py::Roles`.

## Service API and status

The V2 background service is reached at `url` from the discovery file with Basic auth `opencode:<password>`; a service
that does not answer is `unknown`/`None`, never `idle`. `opencode.status(cfg, name)`:

- `unknown` — the role has no mapped session id, the discovery file is absent, the service does not answer, or the
  session is not found (404);
- `waiting` — `GET /api/session/{id}/permission` is non-empty (a pending permission request: `/api/session/active`
  shows it as `running`, it does not distinguish waiting) or `GET /api/session/{id}/form` is non-empty;
- `busy` — the session is in `GET /api/session/active` (`{type: "running"}`);
- `idle` — the session exists and is none of the above.

The module also wraps `GET /api/session/{id}` (tokens, cost, time), `GET /api/experimental/session/{id}/context/usage`
(`window.measured`/`limit`, `compactionCount`, `compacted`), `POST /api/session`, `POST /api/session/{id}/agent|model`,
`POST /api/session/{id}/prompt`, `POST /api/session/{id}/compact` and `POST /api/session/{id}/permission/{requestID}/reply`.

`Test: tests/test_opencode.py::Service`.

## Up, close, restart run

- `aia up <role>` — `--provider` is refused (the model comes from the wake list, `--model` overrides). The window
  `opencode2 [--session <id>] <TUI flags>` opens in `--cwd`. With a mapped session and a model override (explicit
  `--model` or the role's session setting `model`, see below) the engine sets the model through
  `POST /api/session/{id}/model` first. A role without a mapped session: `ensure_service` (runs `opencode2 service
  start` when the discovery file is missing), then `POST /api/session` with `title = role`, `agent`, `model`,
  `location.directory` and `metadata {"role": role}` (the bridge reads the role from title/metadata), the id is written
  to the map, then the TUI resumes it with `--session <id>`. The main TUI takes no `--model`/`--agent` flags (only
  `mini` does): agent and model are properties of the session set at creation.
- `aia close <role>` — status must be `idle` (busy or waiting need `--force`); TERM the pane process, wait
  `close.exit_timeout`, remove the tmux window (`kill-window`).
- `aia restart run <role>` — close + open on the same mapped session; `--model` overrides, `--provider` and `--then`
  are refused (`--then` is not supported for an opencode role).

`Test: tests/test_opencode.py::Up`, `::Close`, `::Restart`.

## Self-compaction through the API

OpenCode V2 has no Stop hook. `aia compact request` from an opencode shell resolves the role by `--cwd` of the wake
list and the session id from the map, checks the home's `context.md` freshness and focus as usual, writes the request
`{sid, harness: "opencode", title, focus, wake}` and fires the detached `aia compact type` right away. `type`:

1. waits until the session is `idle` (`compact.opencode_wait_timeout`, default 120 s; `unknown` proceeds anyway);
2. reads the baseline `compactionCount` of the context usage, calls `POST /api/session/{id}/compact {"delivery":
   "queue"}` (HTTP 200 returns the queued inbox item; the service runs `compaction.started {reason: "manual"}` → deltas
   → `compaction.ended` → `execution.succeeded`);
3. waits until `compactionCount` grows or `compacted` turns true (`compact.opencode_compact_timeout`, default 600 s);
4. with `wake`: `POST /api/session/{id}/prompt` with `skills: [{"id": "wake-up"}]`, `text` = the focus brief,
   `metadata: {"source": "wake"}` (`--no-wake` skips it).

`/compact` is not a V2 command (`POST /api/session/{id}/command` has only `init`, `review`, `goal`, `automation`);
compaction goes only through `POST .../compact`. `action=clear` is not available for opencode roles.

`Test: tests/test_opencode.py::Compact`.

## Idle compaction

Live opencode roles are rows of `aia idle` (`harness = "opencode"`, status from the service). The harness has no cache
kind: like Codex, the trigger is the share of the window (`ping.pct` % of `window.limit`, default 70), the token
threshold and the growth rule. Usage: `tokens = window.measured`, `window = window.limit` of the context usage (or the
role's session setting `window`), model `providerID/id`, `ttl = 0`. `ping.mode`/`ping.*` come from the role's
settings file (below). `force` compacts through the API (baseline → `POST .../compact` → wait `compactionCount` → the
`wake-up` skill with the idle focus through the prompt API); `remind` goes through the ai-most inbox when the bridge
is installed, else through the prompt API (`deliver` returns `api`) — the reminder asks the session to run
`/self-compact`, the session files `aia compact request` and the flow above does the rest.

`Test: tests/test_opencode.py::Settings::test_idle_rows_and_usage_from_the_v2_api`,
`test_idle_force_compacts_through_the_api_and_wakes_up`, `test_deliver_uses_the_prompt_api_for_an_opencode_row`.

## Session settings

An opencode role's settings live in `{data}/opencode-settings/<role>.json` (not a Claude recipe; same keys and
validation as Codex: `tiers`, `window`, `model`, `ping.mode`, `ping.action`, `ping.pct|tokens|lead|growth|period`).
`aia session-config [args…]` resolves the role by the shell's `--cwd` (the `session-config` skill calls it);
`/session-config` handles the role by the session id from the map. `window` overrides the window used by the idle
trigger and shown by the config; `model` is applied by `aia up`/`aia restart run` through the API; `tiers` are stored
but OpenCode has no PostToolUse hook to deliver tier advice. `aia session show|set` belong to Claude recipes: for an
opencode role they refuse with a hint to `aia session-config` and the settings path.

`Test: tests/test_opencode.py::Settings::test_opencode_settings_file_and_validation`,
`test_session_config_for_an_opencode_role`, `test_session_show_refuses_an_opencode_role_with_a_hint`;
`tests/test_opencode.py::Up::test_session_model_setting_is_applied_at_up`.

## Usage and stats

The V2 database (`opencode.db`, read-only: `opencode.db_session`/`db_messages`) feeds `aia usage` and `aia stats`:
`aia usage` takes one event per assistant message with tokens (provider `usage.opencode_provider`, default
`opencode`, or the `usage.model_providers` alias of its model), and `aia stats` shows a row per live opencode role —
tokens of the last assistant message, window from the session setting or the service's `context/usage` limit,
completed compactions (manual/auto), `auto%` `-`. See [`usage-and-spend.md`](usage-and-spend.md) («The OpenCode V2
database», `aia stats`).

`Test: tests/test_usage_provider.py::OpenCodes`, `tests/test_stats.py::OpenCodeStats`.

## Skills

`bin/aia-opencode-skills [install [--force] | remove | status]` symlinks the skills into `~/.config/opencode/skills`
(env `AIA_OPENCODE_SKILLS_DIR`; `$XDG_CONFIG_HOME/opencode/skills`): the shared `mcode/skills` ones (`home`,
`pre-compact`, `sleep`) and the opencode own ones (`opencode/skills`: `wake-up`, `self-compact`, `session-config`).
It never touches a name that exists there and is not our link; OpenCode also reads `~/.claude/skills`. The skill
catalog is cached: run `opencode2 reload` (or restart the service) after installing. OpenCode attaches a skill to a
prompt by `skills: [{"id": …}]`; the engine's `wake-up`/`sleep` prompts use that.

`Test: tests/test_opencode_skills.py`.

## Sleep

A live idle opencode role is nudged through the ai-most inbox (else the V2 prompt API with the `sleep` skill attached);
a closed one with `relaunch = "on"` is woken through the service (`ensure_service` + prompt with the `sleep` skill).

`Test: tests/test_opencode.py::Settings::test_sleep_lists_and_nudges_an_opencode_role_through_the_api`.

## Panel

`panel/collectors/opencode.py` reads the service (read only): window command `opencode2`/`opencode.exe`, status
(`работает`/`ждёт вас`/`простой`), model `providerID/id`, context % (`window.measured` over `window.limit`), tokens,
idle seconds, launcher `opencode`. A stopped role from the wake list appears in the tree as «не запущен» with its
model; such a window is not registered as a Claude agent. `opencode` roles have only up / restart / close in the
panel (no provider, model, copy or Claude session config).

`Test: panel/tests/test_opencode.py`.

## Not done / limits

- No engine hooks in OpenCode (no Stop / PostToolUse hooks): Claude/Codex hook groups do not run; budget tiers are
  stored, not delivered; guards and the bridge's turn-origin/refuse logic belong to the ai-most TS plugin.
- `/self-restart` is not supported for opencode roles yet (no Stop hook); restart from outside:
  `aia restart run <role>`.
- `aia limits` has no OpenCode source adapter yet: subscription limits of an OpenCode provider (OpenCode Go) are not
  polled; the public free provider (`opencode`) has cost 0 and no subscription row.
- The proxy of the shared service is set with `opencode2 service set env HTTP_PROXY …` (the service restarts with the
  new environment); CLI processes use their own env.
