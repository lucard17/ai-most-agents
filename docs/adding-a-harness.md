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

- [ ] Adapter module under `aimost/adapters/<harness>.py` with the contract: `wake`, `live`, `nudge`,
      `find`, `note_session`, `held`, guards' facts (`WRITE_TOOLS`, `READ_TOOLS`, `role_of`, `turn_origin`,
      `refuse`), and `LIFECYCLE` (the session commands the harness's own tools print, which must not count as the
      owner typing).
- [ ] Session map: role → harness session id in the bridge state dir (`adapters/<harness>-sessions.json`), written
      when the session's first hook speaks with `AIMOST_ROLE`; resume always uses that id, never "the latest".
- [ ] Liveness: a reliable signal (process lock, `agents --json`, log tail); distinguish an open idle session from a
      running turn, and never wake a session that is waiting for a person.
- [ ] Nudge / wake: how an inbox event reaches a live idle session (queue command, typed window, API) and how a
      closed session is resumed; know whether a wake runs detached (a whole turn outlives the launch).
- [ ] Hook installation: `aimost setup --<harness>` writes the bridge's hook block into the harness's hooks file.
      Keep the owner's hooks before the bridge's groups (trust may be keyed by position); write a backup; refuse to
      rewrite invalid JSON; use a stable shim whose body never changes and a `code-root` pointer for updates.
- [ ] Trust: document the exact trust step (`/hooks` or a settings screen). An untrusted hook is skipped without an
      error in non-interactive modes — tests must trust it on the stand first.
- [ ] Guard facts: which tools write (and how a patch's paths are read), which only read, and how a turn's origin
      is labelled (owner / chat / peer / wake).
- [ ] Docs: the harness column in `docs/harnesses.md`, its row in `docs/adapters.md`, a `docs/<harness>.md` how-to
      (setup, trust, wake, resume, known limits) and a probe test (`tests/test_<harness>_probe.py`).

## 2. Engine layer (`aia`)

- [ ] `src/aia/<harness>.py`: read wake-list entries with `adapter = "<harness>"` (`args`: cwd, model, flags);
      `role(s)`, `role(name)`, `launch_argv` (resume the mapped id; keep harness-specific flags such as
      `--no-daemon` added once), `windows`, `open_tab`, status.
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
- [ ] Typing into the harness's composer: an input parser for its screen (e.g. Codex: the last `›` line, placeholder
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
      lines), and keep `CLAUDE.md`'s map current.

## 3. Skills and instructions

- [ ] A skills source directory for the harness (e.g. `codex/skills/`, `mcode/skills/`) and an installer
      (`bin/aia-<harness>-skills install|remove|status`) that symlinks skills into the harness's user skill dir and
      never touches names that are not our links.
- [ ] Minimum set: `home`, `pre-compact`, `wake-up`, `self-compact`, `sleep`; add `self-restart`, `session-config`
      only where the harness can support them (otherwise say what replaces them).
- [ ] Write the skill texts for that harness's real invocation: Claude uses `/slash` skills; Codex invokes skills by
      `$mention` (its catalog names ours `ai-most-agents:<skill>`) or `/skills`, and has no `/wake-up` command — say
      so in the skill instead of copying Claude's `/wake-up`.
- [ ] Mention how state moves into files (`context.md`, `focus.txt`) and that the next step is the compaction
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
