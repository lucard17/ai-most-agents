# Adding a harness — checklist

A practical checklist for bringing a new coding-agent harness (a CLI program such as Claude Code, Codex or MiniMax
Code) into the system, based on how Claude Code, mcode and Codex were connected. A harness touches two layers plus the
panel: the bridge (`ai-most`: inbox, wake, guards) and this engine (`aia`: roles, launch, home, compaction, limits,
skills). Do not start with code: first record what the harness can actually do.

## 0. Probe the harness first (write the facts down)

- [ ] Version and binary path; how a person launches it in a terminal and how it is launched non-interactively (`exec`
      / `resume`).
- [ ] Is there a session id and a name? How does a new conversation get a known id, how is it resumed by id, and does
      an open terminal/app hold a lock on a session?
- [ ] Where is the harness's own state written (transcript / rollout / journal / SQLite), and what does a turn look
      like in it (`task_started`, `task_complete`, token usage, context window, compaction events)?
- [ ] Config/account dirs: one home or several (provider/account folders)? Which variable selects the home, and does a
      turn write there? (the `CLAUDE_CONFIG_DIR` multi-root lesson, §7 #290)
- [ ] Context window: where the active window comes from, whether there is a config override, and what the model
      catalog's `context_window` / `max_context_window` / `effective_context_window_percent` mean.
- [ ] Hooks: which events exist (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`,
      compaction?), the exact JSON payload (does it name `session_id`, `turn_id`, `transcript_path`, `cwd`?), the
      output format for injecting context (`hookSpecificOutput.additionalContext`), and how hooks are installed and
      trusted. Is an untrusted hook skipped silently? Is trust tied to a handler's position or hash?
- [ ] Skills and slash commands: where skills live, how they are invoked (`/command`, `$mention`, skill picker), how
      arguments reach them, whether skill discovery refreshes mid-session or needs a restart.
- [ ] Lifecycle commands typed into the terminal: compaction (`/compact [focus]`?), wake-up skill, new/clear,
      resume; what the composer looks like on screen (prompt marker, placeholder, empty-input detection) and what key
      submits it (and whether the keymap is customizable).
- [ ] Permissions/sandbox flags (bypass-all? approval mode?) and environment variables that must survive a resume;
      proxy behavior (`HTTP(S)_PROXY`, `NO_PROXY`) — especially for local/LAN providers.
- [ ] How compaction works: manual command, automatic threshold, where the completion event lands in the state file,
      and whether the context window is recalculated afterwards.
- [ ] Anything unusual about how hooks are launched: does a shared daemon/app-server drop the window's environment
      (role variable, proxy) unless a `--no-daemon`-style flag is passed?

Record the answers in a probe note next to the design; a claim without a command/output is a guess.

## 1. Bridge layer (`ai-most`)

Contract details live in ai-most: `docs/adapters.md` ("The bundled adapters, exactly"), `docs/harnesses.md`,
`docs/<harness>.md`, the delivery spec (`openspec/specs/delivery/spec.md`); an extended working checklist with code
evidence is kept in ai-most's work home.

### 1a. Probe before code (facts with a version and a command)

- [ ] Version and binary; launch in a terminal and non-interactively (`exec`/`resume`); binary override `AIMOST_<HARNESS>_BIN`.
- [ ] Session: id, name (role), resume by id; rename; can two sessions share one name?
- [ ] Liveness: `idle` (the inbox may be written to now) / `busy` / `waiting` (waits for a person — never wake) / `none`
      (closed); a failed request is `None`, not `none`.
- [ ] Nudge a live idle session: mechanism and verdicts `ok`/`target`/`fault`.
- [ ] Wake a closed one: command + cwd + id; does a turn outlive the process (`WAKE_DETACHED`); is the session busy with
      another writer (`held`).
- [ ] Harness state: where the transcript/rollout/journal is and what a turn looks like; read by tail/offset, never whole.
- [ ] Hooks: events (`UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`), the exact JSON (`session_id`, `turn_id`,
      `transcript_path`, `cwd`, `tool_name`/`tool_input`, `prompt`, `stop_hook_active`, `last_assistant_message`), reply
      shapes (`additionalContext`, `block`, exit 2/`deny`), the question tool; how they are installed and trusted; whether
      env is cleaned; a shared daemon/app-server (`--no-daemon` equivalent).
- [ ] Config/account dirs: does the harness have one home; when providers give an account its own dir (the
      `CLAUDE_CONFIG_DIR` lesson, §7 #290) — read every root.

### 1b. Adapter (`src/aimost/adapters/<harness>.py`)

- [ ] Duck-typed module, functions optional: `wake` (argv, cwd; `None` = nobody), `live`, `nudge`, `find`, `hint`,
      `held`, `sessions`; constants `WAKE_DETACHED`, `HANDS_OFF`/`DAEMON_UNIT`, `PROVIDER_ENV`, `LIFECYCLE`,
      `UNREAD_HINT`, `NAME`/`MODEL_FLAG`, and the optional `DROP_ENV` — names/prefixes of environment variables the
      dispatcher does not pass to this adapter's role launches (wins over `AIMOST_LAUNCH_ENV` and the keep list; e.g.
      bundled `claude` drops `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`/`NO_PROXY` because the dispatcher unit's proxy is
      meant for `codex` and claude roles talk to their API directly).
- [ ] Without `live` — fire-and-forget; without `wake` a closed role = nobody; an exception/timeout is an `adapter` failure,
      not `none`.
- [ ] Role → id map in the bridge state (`adapters/<harness>-sessions.json`): the first hook with the role writes it, never
      overwrites; resume only by the id from the map and from the pinned `cwd` (`-C`/`--cwd`), never "the last" / `--last`.
- [ ] Role from a hook: `AIMOST_ROLE` or the harness's own rule; the name must pass `NAME_RE`; sub-agents are skipped; the
      hook is silent without the bridge.
- [ ] Guard facts (bundled; hooks read only them, ≤1 s): `WRITE_TOOLS`/`READ_TOOLS`, `role_of`, `turn_origin`, `refuse`;
      for the Codex family `note_session`/`record_usage`/`CODE_TOOLS`.
- [ ] `sessions()` rows: `name`, `status`, `waiting_for`, `cwd`, `background`, `role_session` (+ `session_id`,
      `started_at`, `last_active_at`); today they are read only from the default adapter — a new harness must decide
      (aggregate or default-only).

### 1c. Install and wiring

- [ ] `aimost setup --<harness>` (`--remove`, `--check`, `--fix`): a hook block into the harness's user hooks file,
      backup, atomic write, foreign groups and key order kept, invalid JSON / wrong shape refused; a stable shim +
      `code-root`, refreshed by `setup --fix`/`units_hook` and for a new harness too; the quiet gate `bin/aimost-hook`;
      `firstrun.check` wired.
- [ ] Trust: the trust step (or its absence) is printed by setup and described in `docs/<harness>.md`; the bridge never
      writes trust itself.
- [ ] Bridge skills (`inbox`/`remind`/`session-mode`) — where the harness supports them, an installer + docs.
- [ ] Wake registry: `aimost wake add <role> --adapter <harness> --args … --relaunch on|off|warn`; `relaunch` is the
      owner's policy (default `warn`).
- [ ] Bots/connections: role = name; the role's bot, access in SESSIONS; `aimost inbox known <role> --json` answers
      (`find`, `live`, `relaunch`, `wake_closed`).

### 1d. Docs and tests

- [ ] `docs/<harness>.md` (setup, trust, role/session map, wake/resume, nudge, limits, probe), a column in
      `docs/harnesses.md`, a column and rows in `docs/adapters.md` ("exactly": methods = code, constants and guard facts
      named), an OpenSpec change when behaviour changes.
- [ ] Tests: the adapter with fakes (`wake`/`live`/`nudge`/`find`/`hint`/`held`/guard facts), `setup` install/remove/check,
      `inbox known`; a probe script and a manual checklist under an env gate; a disposable live stand (not a working role).
- [ ] Locally: `AIMOST_IT=0 python3 -m unittest discover -s tests -t tests` + shape/glossary/prose/packaging tests; CI:
      unit 3.12 always, 3.13/3.8 and integration (Mattermost) when code changes.

### 1e. Traps already paid for

- [ ] Trust is tied to the handler/position — bridge groups after the owner's, an edited handler = new trust, an
      unconfirmed hook is skipped silently.
- [ ] A shared daemon/app-server loses `AIMOST_ROLE`/proxy — the `--no-daemon` equivalent.
- [ ] A shadow adapter overrides a bundled one for the dispatcher, but hooks read guard facts only from bundled ones; a
      shadow `claude` does not get `CLAUDE_CONFIG_DIR` of the Claude stores.
- [ ] Never wake `waiting`; a detached wake is proven by the inbox cursor, not by the exit code; an adapter must not hang
      the loop (timeouts).
- [ ] Provider config dirs (#290, 0.2.26): `claude_store.roots()` = own + `~/.config/providers/*/claude` + `~/.claude`,
      `AIMOST_CLAUDE_CONFIG_DIRS`; `claude agents --json` per root under one deadline; launch/nudge carry the session's
      `CLAUDE_CONFIG_DIR` (live — from the registry `sessions/*.json`); design a new harness with several homes for the
      same.

## 2. Engine layer (`aia`)

### 2.0 The table: one subclass and one registry row (`src/aia/harness.py`)

The engine knows a harness through `harness.py`, not through `if h == "codex"` chains. Adding one is:

- [ ] `src/aia/<harness>.py` — the adapter module: `roles(cfg)` from `wakelist.entries(cfg, "<harness>")` (filter
      `adapter == "<harness>"`; never open the wake-list file yourself), `session_id`, `role_of_session`,
      `calling_role`, `launch_argv` (resume the mapped id; harness flags such as `--no-daemon` added once), `status`.
      Tmux presence is `tmuxscan.windows(cfg, name, is_mine)` / `open_tab` / `wait_live` — the harness supplies only
      `is_mine(pane_command)`, an optional pane env and the timeout message. Its `wake_list_path(cfg)` is
      `wakelist.path(cfg, "<harness>")`.
- [ ] One `Harness` subclass in `harness.py` (`name`, `caps`, overriding what the harness can do; for the standard
      shape subclass `_Adapter` with `module_name`) and one row in `REGISTRY`. Everything the harness cannot do stays
      the base default: an `unsupported` `Result` (`supported=False`) or an empty value, never an AttributeError.
- [ ] `caps` — the matrix as data: `settings` (per-session settings store), `idle` (idle compaction rows), `hooks`
      (the engine installs hooks into the harness), `stats` (context/usage from its own state), `archive`
      (transcript archive), `then` (`restart --then`), `sleep` (night `/sleep`), `api-sleep` (sleep falls back to an
      HTTP API), `compact` (the engine types or sends the self-compaction; without it the manual lines are printed).
      Callers ask `h.supports("idle")`, not the harness name.
- [ ] Precedence is not yours to decide: `harness.of(cfg, name)` — the live process first (a live Claude row, then a
      live window of mcode, codex, opencode, then a live supervisor of a pi role), then the wake-list role, an unknown name is Claude's; Claude wins ties.
      A harness with no window — a supervisor process per role, like pi — goes into `harness.SUPERVISED`, not `ADAPTERS` (the panel's
      table and the window scan are for harnesses with a tmux window).
      Add the harness to `harness.ADAPTERS` (the order ties between non-Claude harnesses break).

The wake list is read only by `wakelist.py` (`entries(cfg, harness)` — the one file of that harness; `entries(cfg)` —
the whole registry; path rule: `$AIA_<H>_WAKE_LIST`, else config `<h>.wake_list`, else
`~/.config/aimost/wake.list`; the first entry of a name wins; a missing or broken file is empty).

Reaching a live session is on the table too (stage E3): `locates_by_window` / `window_addr` (pane address from the role's
window, not the process environment), `prompt` (an API of its own: `"api"`, `""`, or None = type into the pane),
`pane_free` / `pane_put` (the submit keys of its TUI; `deliver.type_one` is the one typing step of a line — "" typed,
"busy", "failed" — and `deliver.type_at` its loop; `compact`, `idle` and `deliver` type through them; restart's `/exit` and return command stay direct), `self_request`
(`aia restart self` from a role of that harness, cap `self_request`). The rule: **one subclass + one registry row**; the
gate `tests/test_harness_gate.py` fails when a module under `src/aia` calls `mcode.` / `codex.` / `opencode.` / `pi.`
functions or compares a harness name string outside `harness.py`, the adapter modules, `wakelist.py`, `tmuxscan.py`
and its short allowlist (each entry carries its reason; an entry with nothing left to allow also fails). A new need is a
new Harness method, not a new entry.

Test: `tests/test_harness_gate.py` (the gate, dead allowlist entries), `tests/test_harness.py` (registry, caps, `of()` precedence incl. a stale Claude recipe of an mcode role,
unsupported result), `tests/test_wakelist.py` (one parse, path rule, registry-wide read), `tests/test_tmuxscan.py`
(window scan, `wait_live`), `tests/test_session_domain.py` (`role_harness`, `live_harness`).

### 2.1 What is still done by hand (until the table owns it)

- [ ] Session resolution from a shell: `calling_role` / `calling_session_id` (environment marker, `AIMOST_ROLE` +
      the session map, or cwd-of-role); `aia home show|set` and `aia restart run <role>` must use it.
- [ ] `sessions.py` / `restart.py`: up, close, restart run for the harness role (same mapped id); never a provider
      alias or Claude-only flag; refuse non-idle turns unless `--force`; pass wake-list flags through unchanged.
- [ ] Status/usage from the harness's own file: find the newest session file, parse backwards (do not read a huge
      rollout whole; long turns put `task_started` far behind the 64 KB tail). Use the harness's real token fields —
      e.g. Codex `input_tokens` already include `cached_input_tokens`, so use `total_tokens` (fallback input + output)
      and `model_context_window`, never input + cached + output.
- [ ] Config section in `src/aia/config.py` (wake list path, session map, sessions root) with env overrides for tests
      (`AIA_<HARNESS>_WAKE_LIST`, `..._SESSIONS`, `..._ROOT`); document in `docs/usage-and-spend.md` if it feeds
      limits/usage.
- [ ] Limits and spend: add the source adapter if the harness has quota windows/rollouts; map its provider alias in
      the personal config (`limits.providers`, `usage.model_providers`). Never print keys.
- [ ] Hooks the engine owns (separate from the bridge's):
  - [ ] `Stop`: `aia hook stop` executes the pending self-compaction request; a harness payload with `turn_id` takes
        the harness branch: the quality checks first (ask-guard/reply-shape; a blocked stop does not fire the
        request), then the pending self-compaction / self-restart request.
  - [ ] `PostToolUse` budget: `aia hook budget` takes the context share from the harness's state and emits the
        tier advice/require message; thresholds from `context.tiers` matching the role, else env/default.
  - [ ] Quality hooks: `PreToolUse` bash-lint (`aia hook bash-lint` — the harness must pass the shell tool's command;
        Codex normalises its shell tool to `tool_name: "Bash"`, `tool_input.command`), the Stop-hook ask-guard and
        reply-shape checks (the harness payload needs `session_id`, `stop_hook_active`, `last_assistant_message`, and
        a transcript/rollout that names its question tool — Claude `AskUserQuestion`, Codex `request_user_input`), and
        `UserPromptSubmit` (`aia hook prompt`) for the reply-shape reminder; non-interactive runs (`codex exec`) have
        no person and are never judged.
  - [ ] Install all engine groups in the harness's hooks file after the owner's ones and tell the person to trust them
        (`aia codex-hooks install|remove|status|check` for Codex: appends after the bridge's groups, backs up, refuses
        invalid JSON or inline hooks, reports trust from `[hooks.state]`).
- [ ] Self-compaction: `aia compact request` resolves the role's session id, checks the home's `context.md`
      freshness, finds the pane unambiguously by role name and writes `{sid, focus, wake, harness, adapter, session,
      pane, ...}` (`exit 3` manual lines when no pane/trust; manual wake line uses the harness's real skill
      invocation, e.g. `$ai-most-agents:wake-up <focus>` on Codex, not `/wake-up`).
- [ ] Typing into the harness's composer: an input parser for its screen (e.g. Codex: the last `›` line, only the left
      column before the panel border `│` — the right sidebar's text follows on the same row; placeholder
      `Ask Codex to do anything` = empty; no Claude `────` rules), the submit key from the harness's config keymap
      (`enter`; `ctrl-enter` as `ESC[13;5u`), and a wait for the harness's compaction completion event before the
      wake-up skill mention. A bare slash command can be its own quirk: in Codex 0.174 `/compact` with focus is
      treated as an ordinary user message; type bare `/compact`, wait for the slash-command popup and send Ctrl+Enter
      as a key event through the multiplexer (`send-keys … C-Enter`; raw `\n` inserts a newline, raw CSI-u does
      nothing on the popup) — `terminal.type_codex_command`.
- [ ] Per-session settings: `/session-config` hook or a CLI (`aia session-config`) + skill; store a harness role's
      settings apart from Claude recipes (e.g. `{data}/codex-settings/<role>.json`) and apply them in the launch line
      (`model`/`window` at the next start), the budget hook (`tiers`) and idle (`ping`/`ping.mode`).
- [ ] Idle compaction: `aia idle ls/once/check` lists live harness roles, reads usage from its state, uses a trigger
      that exists for that harness (Codex has no cache kind in the rollout: share of window `pct` % plus growth);
      deliver via the bridge inbox; `force` types `/compact` and the wake-up skill after the compaction event.
- [ ] Sleep: either wire the night pass (a live idle role is nudged with the harness's sleep invocation, a closed one
      is raised with it when `relaunch = "on"` — e.g. Codex: inbox `$ai-most-agents:sleep`, closed
      `codex exec resume <id> $ai-most-agents:sleep`) or document why it is skipped yet.
- [ ] Stats / transcripts / archives: teach `aia stats` (context tokens/window, model, compactions from the
      harness's own event format — Codex `token_count`, top-level `compacted`, manual `/compact` inferred from a
      `task_started` without `turn_attribution`) and `aia transcript archive` the harness format if the system claims
      them; otherwise say so in docs (Codex rollouts are recognised but not trimmed: codex 0.174 keeps paginated
      history in `thread_history_*.sqlite` with byte offsets into the rollout).
- [ ] Docs: extend `docs/hooks-and-work-home.md`, `docs/idle-compaction.md`, `docs/usage-and-spend.md` (with `Test:`
      lines), and keep `AGENTS.md`'s map current.

## 3. Skills and instructions

- [ ] A skills source directory for the harness (e.g. `codex/skills/`, `mcode/skills/`) and an installer
      (`bin/aia-<harness>-skills install|remove|status`) that symlinks skills into the harness's user skill dir and
      never touches names that are not our links.
- [ ] Minimum set: `home`, `pre-compact`, `wake-up`, `self-compact`, `sleep`; add `self-restart`, `session-config`
      only where the harness can support them (otherwise say what replaces them); `ask` where the harness has no
      owner's question dialog — a card in chat through the bridge (`aimost post --ask`), not a text question.
- [ ] Write the skill texts for that harness's real invocation: Claude uses `/slash` skills; Codex invokes skills by
      `$mention` (its catalog names ours `ai-most-agents:<skill>`) or `/skills`, and has no `/wake-up` command — say
      so in the skill instead of copying Claude's `/wake-up`.
- [ ] Mention how state moves into files (`focus.md` → `context.md` → `log.md`) and that the next step is the compaction
      command, never a retelling of the conversation.
- [ ] Remember: a harness may cache its skill catalog at session start. New skills appear on the next start (or on
      the next turn if the harness rescans); document that and restart the role after installing.

## 4. Panel (`agents-web`)

- [ ] `panel/collectors/<harness>.py`: status, model, context % (`ctx = round(100 * tokens / window)`), tokens,
      idle time; short TTL cache; never raise on missing/unreadable state (return “no data”); `apply(item, data)`
      sets `launcher = "<harness>"` and fields.
- [ ] `server.build_tree`: live windows in the tree with their status/model/ctx; stopped roles shown as stand-ins
      with their launcher; do not register them as Claude sessions in `registry.agents`.
- [ ] `params`: a group with the harness's real fields (model, context %, tokens, program, window) — no Claude-only
      controls (configuration tab, identity, copy).
- [ ] `actions`: allow up / restart / close of a harness role (`aia up`, `aia restart run`, `aia close`), with the
      same dry → confirm flow; check that no provider/model selectors are sent where the harness refuses them.
- [ ] UI flags (`isExt`, `provOf`) and tests in `panel/tests/test_<harness>.py`; restart `agents-web` after collector
      edits.

## 5. Launch, config and the stand

- [ ] Wake-list entry: `name`, `adapter = "<harness>"`, `relaunch = "on"` for long-lived roles, `args` with the
      working directory, model and flags (`-C <dir>`, `--no-daemon`, bypass flag, `-c key=value` overrides).
- [ ] Role file (`~/…/agents/<role>.md` or equivalent) with `launch:` if the role is woken from the panel; the role's
      work home (`aia home set`) and context.md.
- [ ] Harness global config where it belongs: e.g. Codex `~/.codex/config.toml` `[tui] status_line = [...]`,
      context-window override per role in wake-list `args` (`-c model_context_window=...`), keymap submit key.
- [ ] Proxy/auth: the harness's own wrapper/profile must not fight the bridge's proxy env; for a LAN endpoint clear
      proxy variables in the provider profile and remember the last `--settings`/`-c` layer wins.
- [ ] Trust the hooks (both bridge's and engine's) in the harness; restart the role once so hooks, skills, config and
      window overrides are picked up.

## 6. Tests and live check

- [ ] Unit tests with fakes for every new module (engine: `tests/test_<harness>.py`, compact/idle/budget cases; bridge:
      `tests/test_<harness>*.py`; panel: `panel/tests/test_<harness>.py`) and no host dependency (temp paths, env
      overrides, stub binaries).
- [ ] `PYTHONPATH=src python3 -m unittest discover -s tests -t tests` and panel suite green; denylist grep clean;
      Conventional Commit, push straight to `main`.
- [ ] Live stand: a disposable session, not a working role: trust hooks, wake by inbox, check state and resume,
      run `/self-compact` end-to-end (request → `/compact` typed → `compacted` event → wake-up mention), check
      context % in `/api/agents`, check `aia limits` if the harness spends.
- [ ] Update the Mattermost status/thread and the ai-plan stage with what was done and what remains.

## 7. Traps already paid for

- Untrusted hooks are skipped silently outside the interactive CLI; trust is tied to the handler (command, timeout,
  `statusMessage`) and sometimes its position — never insert a group before the owner's; use a stable shim + code-root.
- A shared app-server daemon runs turns in its own environment (no role variable, wrong proxy): pass the harness's
  equivalent of `--no-daemon` once.
- Codex token usage: `input_tokens` includes cached tokens (`total_tokens` is the context size); the rollout window
  is `info.model_context_window` (already effective, e.g. 95 % of the model catalog window).
- Compaction events and status can sit megabytes before the end of a long rollout — scan backwards, do not trust the
  last 64 KB only. Codex's compaction event is a top-level `{"type":"compacted",…}` line; the word `context_compacted`
  appears only in text/tool output, so match the parsed event record, never a substring.
- A role moved from one harness to another keeps its old recipe file (`recipes/<name>.json` from its Claude life): code
  that resolves by name must let the wake-list `adapter` decide (Codex role settings live in
  `{data}/codex-settings/<role>.json`, sleep/session-config/idle/home-default treat it as Codex, not Claude).
- Codex skills are not slash commands: `$ai-most-agents:<skill>` or `/skills`; a role started before installing a
  skill does not see it until restarted.
- A custom Codex keymap can make `enter` a newline and `ctrl-enter` submit; send `ESC[13;5u` for `ctrl-enter` through
  tmux when the keymap asks for it.
- `~/.codex/config.toml` `/statusline` (or `[tui] status_line`) persists visually for new sessions; a resumed process
  may omit the context item until its next `token_count`.
- Never touch a live role's process without the owner's word; read `api/agents` first (idle vs busy).
- A running Codex process reads `hooks.json` at start: groups added while it runs are invisible to its `/hooks` until
  a restart. After the restart Codex shows `Hooks need review …` — pick `Trust all and continue` (or review in
  `/hooks`); then `aia codex-hooks check` exits 0 and the status line shows the new window.
- A command started through `systemd-run`: put `--` before the command (otherwise systemd-run parses `--wait`/`--then`
  as its own options) and double every `$` in command arguments (`$$`) — systemd expands `$VAR` in a unit's ExecStart,
  so `--then $ai-most-agents:wake-up` loses its value and the unit runs with a mangled argv (live 2026-12-20).
- A TUI slash command can have its own submission quirk: in Codex 0.174 `/compact` executes only from the slash popup
  (type bare `/compact`, pick with a Ctrl+Enter key event via `send-keys … C-Enter`); `/compact <focus>` is sent as an
  ordinary user message, raw `\n` inserts a newline and raw CSI-u does nothing on the popup. Carry the focus in the
  wake-up skill mention.
- Codex 0.174 stores paginated thread history in `$CODEX_HOME/thread_history_*.sqlite` (`thread_turns.rollout_byte_offset`
  / `rollout_end_byte_offset`) in addition to the rollout JSONL: never rewrite or trim a Codex rollout (resume and the
  history projection rely on its byte offsets) — `aia transcript archive` refuses and explains, `aia transcript ls`
  still lists archives.
- Codex hook payloads: `PreToolUse` gives `tool_name: "Bash"` / `tool_input.command` (its shell tool is normalised to
  Claude's name); `Stop` gives `last_assistant_message`, `stop_hook_active`, `transcript_path` (the rollout), and
  `decision: block` + `reason` is accepted; `UserPromptSubmit` gives the prompt; every payload carries `turn_id`;
  `session_id` is the rollout session. A `codex exec`/`codex review` ancestor means no person (skip interactive
  guards) — the question tool is `request_user_input` (a `function_call` named `request_user_input*` or a
  `RequestUserInput` item in the rollout), and in Default mode Codex's own prompt tells the model to ask a plain-text
  question when explicit input is needed, so the guard blocks once and the repeated stop passes (`stop_hook_active`).
- Codex rollout compaction records carry no trigger: a manual `/compact` appears as a `task_started` without
  `turn_attribution` immediately before `{"type":"compacted"}`, while automatic compaction happens inside a turn that
  has `turn_attribution` (observed 20.12 on the `infra` rollout; `aia stats` uses this to split auto/manual).
- Provider config dirs (#290, bridge, 0.2.26): a harness whose accounts get their own config dir must read every root —
  `claude_store.roots()` is the own dir + `~/.config/providers/*/claude` + `~/.claude` (`AIMOST_CLAUDE_CONFIG_DIRS`),
  `agents --json` runs per root under one deadline, and a wake/nudge carries the session's `CLAUDE_CONFIG_DIR` (taken
  for a live session from the registry `sessions/*.json`). Codex and MiniMax still have a single home each (`$CODEX_HOME`
  / `~/.minimax`): if provider wrappers ever give accounts separate homes there, the same failure returns (a live session
  looks closed, resume happens in the wrong home) — design roots from the start.
- The bridge reads `sessions()` only from its default adapter (`dispatch._session_list`): a non-default harness that can
  list sessions only through its adapter (an OpenCode server, say) misses bot status, waiting reminders, the chat-default
  background flag, the `cli` refusal and the two-sessions check until that is aggregated or the spec says default-only.
- `aimost firstrun --check` treats a third-party (shadow) adapter as guarded when it declares guard facts, but hooks read
  guard facts only from bundled adapters — a new harness must put its guard facts in the bundled adapter (or expect
  "unguarded").
- A stale `code-root` fails silently: the shim exits 0 and the hooks are dead. Only the Codex shim's `code-root` is
  refreshed by `firstrun.fix`/`units_hook`; the MiniMax one is not (`setup --check` catches it, `--fix` does not). A new
  harness needs its shim refreshed in those places and a loud check.
- `PROVIDER_ENV` is declared only for Claude: Codex/MiniMax wakes neither clear provider variables nor log the names at
  start. If a harness's runtime reads provider env (keys, base URLs), declare `PROVIDER_ENV`; otherwise write down that
  it does not.
- `HANDS_OFF`/`DAEMON_UNIT` are honoured only in the synchronous wake branch, and `held` is asked only for detached
  launches: a new adapter that sets `WAKE_DETACHED` together with them needs support in the detached branch (or the docs
  must say it is not supported).
- MiniMax (`mcode`, 0.2.26 audit): `live` has no `waiting` (an approval card in `smart` mode holds the ACP lock and looks
  `busy`), there is no guard-fact test and no probe test, owner `flags` are dropped silently while Codex logs the drop
  once — a new harness must decide `waiting` explicitly and ship a guard-fact test plus a probe.
- Packaging: a pip install without a checkout/plugin ships only `data/*/*` from the wheel — no `bin/aimost-hook`, no
  `mcode-skills`. Check the deployment path a new harness assumes before relying on `code-root`.

### Audit of the existing harnesses (bridge side, ai-most 0.2.26) and the OpenCode probe

The bridge checklist was walked over Codex and MiniMax (104 items each) on 0.2.26; the fixes below are the bridge's, the
engine/panel side (§2–4) was not walked (an engine pass is the ai-plan stage `codex-mcode-engine-audit`; on our side
`aia-mcode-skills status` links all 7 skills including `wake-up`/`self-compact`, and `aia codex-hooks check` reports the
hooks current and trusted 4 of 4 — so the bridge's mcode `LIFECYCLE` names are supplied by the engine).

- Codex — must-fix: `codex_setup.check` can say «current» when the shim or `code-root` is gone (hooks silently dead);
  a pip install without the Claude Code plugin cannot install Codex hooks (the wheel has no `bin/aimost-hook`,
  `firstrun` expects the plugin / `crossSessionInbound`); `codex` declares no `PROVIDER_ENV` although Codex reads
  provider keys from env (`LLM_API_KEY` on the stand), so provider variables pass into a wake without a log. Should:
  a single `$CODEX_HOME` is lost in `listed`; `settle` is not armed for `WAKE_DETACHED`; `request_user_input` is not
  served by ask-guard; no Codex live integration test; the `/bin/sh -c` wake wrapper on Windows; the live/nudge facts
  of 19.12 have no probe command. Docs: the Codex column in `docs/harnesses.md`, `README` without `--relaunch on`, the
  delivery spec contradicts the code (`711-712`, `741-744`, `963-966`), stale line refs in `docs/adapters.md`, the
  limits of `HANDS_OFF`/`DAEMON_UNIT`/`held` are not written.
- MiniMax — must-fix: `mcode.live` returns `"none"` on a tmux error instead of `None` (a live role looks closed and an
  ACP worker can start beside it); `mcode.live` / `inbox known` create `<state>/adapters/mcode-acp/<role>.lock` and the
  dir on a read; `hint`/README/`docs/adapters.md` give `wake add` without `--relaunch on`; `setup --check` fails on a
  mcode-only machine (demands the Claude plugin and `crossSessionInbound: accept`); the mcode `code-root` is not
  refreshed by `--fix`/`units_hook` (a stale shim exits 0, hooks/guards dead). Should: stale block positions and a
  backup suffix; `nudge` accepts `fallback` but ignores it; no `PROVIDER_ENV`; the detached branch does not write
  `.settle`; guard facts; the wheel has no `bin/aimost-hook`/skills; `held` only for detached; `sessions()` default
  only; `waiting`/approval card unverified; `turn_origin` duplicates Codex and ignores `since`; no probe/stand
  (`tasks.md` says [x] falsely); an empty `hooks.json` is treated as invalid. Docs: the canon has no mcode,
  `CODE_TOOLS` is not documented, stale line refs.
- OpenCode — live V2 probe of 2026-12-21 (`~/p/l17/ai-most/.work/ai-most/opencode-probe-live-v2.md`); the engine
  and panel side of V2 is in `docs/opencode.md`; the earlier notes below are from the 2026-12-20 probe (no live model run; the engine/panel stage is ai-plan `opencode-engine` and waits for
  the owner's choice of line): locally V1 1.14.31 is installed, the current line is V2 2.6.6 (Rust core,
  `@opencode/cli`, MIT); V1→V2 breaks the server API, plugin API and CLI config. V2 by default runs one shared
  background server per user (port 49374, `opencode serve` foreground). Liveness `idle|retry|busy` (V1
  `GET /session/status`; V2 `GET /api/session/active` + `session.status` events); «waits for a person» is a pending
  permission (`/permission`, `/api/permission/request`), not a status. Nudge: V2 `POST /api/session/{id}/prompt`
  (`text`, `metadata`, `delivery: steer|queue`); V1 `POST /session/{id}/prompt_async`. Wake a closed session: `opencode
  run --session <id>` or an ACP worker `opencode acp` (V2 ACP v1 over stdio: `session/new|load|resume|fork|list|close|
  delete`, `session/prompt`, `request_permission`, `usage_update`, `compaction_update`) — like `mcode-acp`. State: one
  global home, SQLite `~/.local/share/opencode/opencode.db` (`session`, `message` with tokens/cost, `part`); config in
  `~/.config/opencode` (`opencode.json(c)`, `agents/`, `commands/`, `skills/`, `plugins/`); V2 credentials in SQLite;
  `OPENCODE_DB`/`XDG_*` select paths. Hooks are a TS plugin inside the server — V1 `tool.execute.before` (throw),
  `permission.ask` (deny), `chat.message`; V2 `permission.hook("evaluate")`, `tool.hook("execute.before")`,
  `session.hook("prompt"/"context")`; there is no Stop hook and no `turn_id` on tool hooks, and in V2 the shared service
  does not get `AIMOST_ROLE` from the environment (the role comes from a map/title/metadata). Compaction: V1
  `POST /session/{id}/summarize`, V2 `POST /api/session/{id}/compact` (`auto`, `keep.tokens`, `buffer`), events
  `session.compacted` / `session.compaction.*`; usage is in the DB/API.
- pi (`@earendil-works/pi-coding-agent` 1.12.x, MIT, node >= 22.19) — probe of 26.12 in `docs/pi.md`: RPC (`pi --mode rpc`,
  JSONL on stdin/stdout: `prompt`, `follow_up`, `steer`, `abort`, `compact`, `get_state`, `get_session_stats`; events
  `agent_start`, `agent_settled` = idle, `compaction_*`, `auto_retry_*`, assistant `stopReason: error`); a pi that is
  running in a terminal cannot be reached from outside — headless means the engine holds the pipe (supervisor process, unit
  `aia-pi@<role>`); sessions are JSONL under `PI_CODING_AGENT_DIR` with per-message usage and `--session-id` pins the id;
  providers are `models.json` entries (`apiKey: "$VAR"` reads the environment, never a value); no permission model (an
  extension on `tool_call` can block — a soft guard); the only own network calls are the version check and the catalog
  (`PI_OFFLINE=1`).
