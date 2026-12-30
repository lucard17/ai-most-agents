# ai-most-agents — everything about agents

The session engine `aia` for Claude Code, the "Workbench" browser panel and session management — one place, the natural
continuation of ai-most. Public repository: code, docs and commits in English; personal paths, names and secrets stay out
of git.

## Where things live

- `src/aia/` — the engine (`pi.py`, `pi_serve.py`, `cli_pi.py` — pi roles; `pi/extensions/` — the guard extension); `bin/aia` — the CLI; `bin/claude-compat` — the provider launcher `claude-<name>` (key, base
  URL, model, window from the provider object in the config); `bin/claude-deepseek`, `bin/claude-minimax` — its old
  symlinks; `bin/aia-mcode-skills` — skills for mcode roles (`mcode/skills/`); `bin/aia-codex-skills` — skills for
  Codex roles (`codex/skills/` plus the shared ones from `mcode/skills/`).
- `panel/` — the panel at `http://agents.localhost` (port 8767): Sessions, Attention, Spend; server, collectors, `web/`,
  its own tests and `panel/CLAUDE.md`; `panel/electron/` — the desktop app shell (Electron window, tray, global
  Ctrl+Alt+P; `deploy/install-panel-electron.sh`); `panel/extension/` — the "ai-most questions" Chrome extension
  (unpacked, MV3): polls `/api/asks`, marks the tab that holds an open question (❓ in the title, badge, notification).
- `deploy/` — panel systemd units, nginx, `install.sh`/`uninstall.sh`; `contrib/systemd/` — `aia-dispatch.timer`
  (`aia dispatch once`: limits + idle + sleep in one pass) plus the old `aia-idle.timer`, `aia-limits.timer`,
  `aia-sleep.timer` kept to roll back; `deploy/container/` — running a role in a container.
- `deploy/mem0/` + `bin/aia-mem0` — the Mem0 block (Qdrant, bge-m3 on CPU, REST + MCP server, DeepSeek extraction; local
  ports only; `docs/mem0.md`).
- `skills/`, `hooks/` — the Claude Code plugin: skills `home`, `launch`, `pre-compact`, `report`, `self-clear`, `self-compact`,
  `self-restart`, `session-config`, `sleep`, `wake-up`; hooks `aia-hook session-start|stop|budget|prompt|rm-home|bash-lint|ask-watch` (`ask-watch`: an answer given in chat is typed into
  the open AskUserQuestion dialog, `ask_answer.*`; `aia ask once` — one such pass, in `aia dispatch once`
  with `ask_answer.dispatch`).
- `docs/` — **the behaviour canon**: each part is ruled by a document with `Test:` lines; when code and document
  disagree, check the test; when behaviour changes, change the rule and its test together. Index — `docs/README.md`.

## Functionality (brief; details in docs/)

- **Home and compaction** (`docs/hooks-and-work-home.md`, `docs/idle-compaction.md`): a session has a home with
  `context.md` (pin `aia home set <dir>|show`, default `<repo>/.work/<name>/`); `/pre-compact` puts the state into
  files, `/self-compact` files a request (`aia compact request`) — the hooks type `/compact` and `/wake-up`; with
  `compact.action=clear` (or a session's `ping.action=clear`) the same pipeline types `/clear` (fresh conversation, new
  id: the recipe and the home pin follow it) then `/wake-up` — `/self-clear` files it (`aia clear request`); `/wake-up`
  checks the anchor against the world; `/self-restart` restarts the same session (`aia restart self [--no-wake] [--provider P] [--model M]`; `aia restart ask <name> [--provider P] [--model M]` — its `answer yes` restarts the asked session by itself);
  `/session-config` from a shell is `aia session-config [args…]` (Codex roles: skill + `{data}/codex-settings/<role>.json`,
  reply-shape included); `/session-config reply-shape` also applies to Codex.
- **Agent** (`docs/agent.md`): the layer above provider and session — `aia agent show <name> [--json]|ls|check <name>` (read-only: role, harness, recipe, settings with source, home, memory, plugins, desired state) and the optional manifest `<agent.dirs>/<name>/agent.json` (L1; no manifest = all defaults).
- **Session settings** (`docs/session-settings.md`): `aia session show|set <name> key=value…` (and `aia session move <name> <provider> [--model M]` — the same as `set provider=… model=…`; the session domain lives in `src/aia/session.py`, `docs/session-lifecycle.md`) — keys `provider
  identity model window tiers plugins.<name@marketplace> ping.mode ping.action ping.pct ping.tokens ping.lead ping.growth ping.period inbox_mode home
  reply_shape cwd args`; "restart" keys act at the next start, the rest immediately; `/session-config` — the same from
  inside a session; `tiers` = advice / require / autocompact in % of the window; the idle ping — `ping.tokens` (token
  threshold) and `ping.pct` (% of the window in the cache window).
- **Launch and return** (`docs/launch-builder.md`, `docs/session-lifecycle.md`, `docs/recipes-and-restart.md`,
  `docs/launch-quickstart.md`): one
  builder `launch.build` — layers provider profile → role tiers → session settings → explicit flags; one `--settings`;
  `aia launch show <name>`; `aia providers limits <provider>`; the return recipe `{data}/recipes/<name>.json`
  (`aia recipe show|set|off`); `aia restart ls|ask|answer|run <name> [--provider P] [--dry]`; `aia up <name>
  [--provider P] [--model M] [--dry] [--ephemeral] [--cwd DIR] [--home DIR] [--dangerously-skip-permissions]
  [--wake [--relaunch on|warn|off]] [--task TEXT | --task-file FILE]` (one-command start: tab, home pin, wake list, task
  in the inbox, wrapper check; skill `/launch`), `aia close <name> [--yes]`, `aia tab open|bg|attach|ls [--ephemeral]`,
  `aia forget <name>… | --match GLOB [--stopped]` (names out of the panel registry; one-shot `--ephemeral` sessions are
  forgotten by the panel once not live); `aia session copy <from> <to>`;
  `aia check` (a live session runs around its own wrapper); `aia identity ls|check|fix|undo` — the account wrapper
  contract (AIA_INNER / AIA_IDENTITY); external launcher wrappers are their own scripts that hand
  `claude --settings <profile>` or env.
- **Agent layer** (`docs/agent.md`): `aia agent show|ls|check` read an agent (manifest `<agent.dirs[0]>/<name>/agent.json` plus what
  exists today); `aia agent new|adopt|set|retire|restore` write it — atomic under a per-agent lock, one commit per save in the
  agent folder's git repo (only its own paths, no push; `agent <name>: <what> (cli)`), `new` is a wizard (questions on a
  terminal, every answer also a flag, `--yes` takes defaults), `retire` archives to `<dir>/archive/<name>/` (`restore` brings
  it back); `aia agent reconcile` — the scheduled pass; `aia agent report [<name>] [--path|--template|--write F]` and the skill `/report` —
  the agent's `report.md` (what it is for now and how it shows that; `Updated:` stale after `agent.report_stale_days`), copy in the home as `report-last.md`.
- **Providers**: `providers` (alias → launcher), `protected_launcher_prefixes`, `identities`, `agents.<name>.<provider>`,
  the provider by name — a recipe stores `provider: <alias>` and `recipe.read` resolves `launcher` from the config
  (re-point an alias and its sessions follow; an alias gone refuses by name), a role's frontmatter `provider: <alias>`
  computes the program of its `launch:` line, `aia provider <name>`, `aia provider disable <alias> --move-to <target>
  [--dry] [--keep-config]` (moves every session of the alias, lists role files naming it, drops the alias from the user
  config with a backup); a provider folder `~/.config/providers/<provider>/` (`key`, `proxy`, `tz`, `claude/` — its own
  `CLAUDE_CONFIG_DIR`, see `docs/multi-provider.md`; `aia providers init <provider>`), limits/usage/panel per provider;
  an OAuth subscription provider (`{"preset": "claude", "oauth": true}`) needs no key/base_url — its `claude-<name>`
  launcher only keeps that `claude/` dir, and `auth login`/`setup-token` pass plain with `CLAUDE_CONFIG_DIR`/proxy/TZ;
  mcode and codex roles — wake.list entries with `adapter = mcode|codex` (their `aia up|close`
  raise and close them in their own windows; `codex.launch_argv` adds `--no-daemon`); `aia codex-hooks
  install|remove|status|check` — the engine's Codex hooks (SessionStart role file as context, Stop self-compact/ask-guard/reply-shape/self-check, PostToolUse
  budget + self-check nudge, PreToolUse bash-lint, UserPromptSubmit reply-shape reminder) in `~/.codex/hooks.json` and whether Codex
  trusts them.
- **pi roles** (`docs/pi.md`): wake-list entries with `adapter = "pi"` (`--cwd`, `--provider`, `--model`, `--home`, `--prompt-file`;
  pi pinned 1.12.x under `~/.local/share/ai-most-agents/pi`, config `pi.*`); `aia pi serve <role>` (unit `aia-pi@<role>`, one
  supervisor per role) holds pi's RPC pipe, feeds it the ai-most inbox (one prompt / follow-up, ack after acceptance), keeps
  `{state}/adapters/pi/<role>.json`, writes provider errors into the fallback journal; `aia pi ls|show|compact|models`;
  guard extension `pi/extensions/aia-guard.ts` (soft); `models.json` is generated from our providers and holds no key; the
  pilot role is `pi-probe`.
- **OpenCode V2 roles** (`docs/opencode.md`): wake-list entries with `adapter = "opencode"` (`--cwd`, `-m
  provider/model`, `--agent`, flags; binary `opencode2`, config `opencode.*`); the session map
  `{state}/adapters/opencode-sessions.json` and the V2 background service (`service.json`, Basic auth) give status
  (idle|busy|waiting|unknown), context/usage (`window.measured`/`limit`, `compactionCount`), compaction (`POST
  /api/session/{id}/compact` + wake-up skill via the prompt API) and session creation (`aia up` creates a session
  with title = role, agent, model, `metadata {role}` when the role has none); `aia up|close|restart run`, idle rows
  and force, `aia session-config` (`{data}/opencode-settings/<role>.json`), sleep, panel collector, `aia usage`
  events and `aia stats` rows from `opencode.db`; OpenCode has no Stop/PostToolUse hooks: budget tiers are stored,
  not delivered; `/self-restart` unsupported there.
- **Session dispatcher pass** (`aia agent reconcile [--dry-run] [--json]`, synonym `aia dispatch once`, `aia-dispatch.timer` every 5 min): one pass
  runs limits sample + idle compaction + nightly sleep + the manifests' desired state (`agent.reconcile` report|apply) + the
  launch readiness of every Claude wake-list role (`readiness.pass_once` → `{data}/readiness.json`, shown in the panel's
  Attention) + `tasks.pass_once` (`docs/tasks.md`: a session switched on in `tasks.sessions` gets a digest of its open
  obligations — ai-plan stages of its agent, hanging rows, home control dates — when the signature changed and it is
  free; `aia tasks show [<name>] [--json]`, step 7 of `/wake-up`), same rules and thresholds as the three commands;
  a failing step is logged and never hides the others; one summary line per pass in `dispatch.log` (`docs/dispatch.md`).
- **Idle compaction** (`aia idle set|unset|ls|once|check`, run by `aia dispatch once`): triggers — the cache window
  (context ≥ `ping.pct` % of the window, 1h cache expires within `ping.lead` s) or the token threshold `ping.tokens`
  (default `idle.compact_pct` % of the session window — 50 %, so 500000 on 1M; `idle.compact_tokens` is an explicit
  absolute override); not again until the context grew by `ping.growth` (50000); modes
  off|remind|force (`idle-compact:` in the role); state — marks/done/base/last in the state dir, log `idle.log`.
- **Sleep** (`aia sleep once|ls [--dry-run]`, run by `aia dispatch once`): inside `sleep.window` (03:00–05:00) roles with a
  persistent home get `/sleep`: a live one is nudged, a closed Claude/mcode one is resumed in the background when
  `relaunch = "on"`; a Codex role is nudged in the inbox with `$ai-most-agents:sleep` while live idle, and a closed
  one runs `codex exec resume <id> $ai-most-agents:sleep` with `relaunch = "on"`; one run per role per night
  (`sleep/done.json`), log `sleep.log`.
- **Off-peak planning** (`docs/off-peak.md`): the schedule `usage.peak_utc` (the same rule as the priced money and the
  report split), `aia offpeak [--json] [--at EPOCH]` — peak / off-peak now, the next change, `next_offpeak.remind_at`
  for `aimost remind add`; skill `/offpeak`: autonomous, non-interactive and heavy work is queued for off-peak
  (`aimost remind add "…" …`), interactive and short work goes as it comes, night work is not stopped at dawn; the
  reports split answers and weighted tokens into peak / off-peak (`off%`, `offpeak_share_pct`).
- **Failover proxy** (`docs/proxy-failover.md`): `aia proxy serve|status` — a local Anthropic-compatible proxy in front of
  the go-* providers (`proxy_failover` config: `enabled`, `providers`, `listen`, `fallback`, `errors`/`window`/`cool`,
  `daily_usd`, `map`; `provider_spec` points a listed provider's `base_url` at `http://<listen>/<provider>`); after
  repeated failures (429/5xx/connection) requests go to the fallback (deepseek) on the fly without a restart, with the
  model mapped and the key from the provider folder; back after a cool-down and a probe; fallback usage ledger
  `{data}/proxy-failover.jsonl` with USD and a daily cap; `deploy/systemd/aia-proxy.service`.
- **Limits and spend** (`docs/usage-and-spend.md`): `aia limits [--json] [--refresh]` and `aia limits correlate` —
  subscriptions `limits.providers` (source adapters claude, minimax, go, deepseek, kodik, tesla, codex, local, jev;
  options url, launcher, provider, anchor, cost_usd_month…), history `limits-history.jsonl` — a transient poll
  failure is retried with a doubling pause, failure streaks carry `last_ok`/`error_count`/`error_since` and show in
  the panel Attention after `limits.alert_after`; `limits.notify_role` / `notify_pct` (90, 95, 100) / `notify_reset`
  send threshold and reset events to that role's ai-most inbox, and the `StopFailure` hook (`aia hook stop-failure`,
  `docs/hooks-and-work-home.md`) reports a session stopped by a limit error there; `aia usage
  update|rebuild|report|providers|provider|compare` — the event database (`provider`, `family`, `model`, tokens, money;
  maps `usage.model_providers` and `price_aliases`), `aia stats` — context and compactions per session (Claude
  transcripts, Codex rollouts, OpenCode V2 database), `aia dashboard`
  — the spend page; `aia transcript archive <name|sid> | ls` — archives the transcript prefix before the last
  `compact_boundary` (Codex rollouts are recognised but never trimmed: SQLite history keeps byte offsets into them);
  `aia transcript db archive|ls|verify|extract` (`archive-db`) — the cold SQLite archive of every projects-dir file
  (zstd blobs deduplicated by sha256 + file index, `{data}/transcript-archive.db`); `aia key set|rm|ls|path`,
  `aia pack <agent>`.
- **Panel** (`docs/node-and-panel.md`, `panel/CLAUDE.md`; agents' open questions to the owner — Attention row, card badge, answer without a chat card via `aimost ask answer --where panel`): services `agents-web` (127.0.0.1:8767, `agents.localhost` via
  nginx), `ttyd-agents` (7682, terminals), `aia-dashboard` (8765, spend), tmux session `agents`; sections Sessions
  (role/category tree, cards, session settings, document tabs `#/sessions?doc=<path>` with `GET /api/doc`,
  Providers/limits, inbox mode — the global switch and each session's effective cli/chat badge), Attention, Spend; API `/api/…`,
  collectors `panel/collectors/`; `aia node tree --json` — the remote-node contract, `aia node read <path>` — a document of the
  node for the panel's file viewer; in the terminal a path link opens the file as an overlay over the same session (`ov=` in
  the address; Esc returns to the terminal), markdown with Mermaid and a source view (`docs/node-and-panel.md`).

## Config (personal, outside git)

`~/.config/ai-most-agents/config.json` (project one — `<root>/.claude/ai-most-agents.json`, stronger): `providers`,
`identities`, `protected_launcher_prefixes`, `agents`, `context` (`tiers`, `default_tiers`, `windows`), `idle`, `sleep`,
`limits` (`providers`, `max_age`, `history_days`), `usage` (`model_providers`, `price_aliases`, `mcode_journal`,
`codex_*`, `opencode_provider`), `restart` (`fresh_env`, `wrapper_adds`, …), `mcode`/`codex` (`wake_list`, `sessions_map`, `sessions_root`),
`close`, `tab`, `terminal`, `link` (`open` — command that opens a link clicked in the panel), `compact`, `home`, `extra_steps`, `reply_shape`, `self_check`, `ask_guard`, `transcript`, `codex`,
`mcode`, `opencode` (`wake_list`, `sessions_map`, `service_json`, `db`, `command`), `pi` (`wake_list`, `command`, `prefix`, `home`, `poll`).
Data: `~/.local/state/ai-most-agents/` (recipes, pins, limits, `usage.db`, `idle/`, `sleep/`, boards); Claude limit
snapshots — `$XDG_RUNTIME_DIR/claude-usage*.json`.

## How we work

- Change → tests locally → commit → push straight to `main`. No branches, PRs, openspec or mutations. CI (Ubuntu,
  ~2 minutes) checks afterwards.
- Tests: `PYTHONPATH=src python3 -m unittest discover -s tests -t tests` and
  `cd panel && python3 -m unittest discover tests`. Requirements — `README.md`.
- Public: no names, logins, `/home/<user>` paths, personal hosts or secrets; before push — grep added lines against
  denylist patterns. Conventional Commits.
- tmux only (other multiplexers removed 14.12). Old history and heavy tooling — in `ai-most-agents-old` (archive).
- Do not: `/self-restart` without the owner's word; never print secrets.
