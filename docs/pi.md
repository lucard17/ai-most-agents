# pi roles — the `pi` coding agent as a harness, headless

Decision (owner, 26.12): no harness of our own; **pi** (`@earendil-works/pi-coding-agent`, MIT) is the adapter for roles
on DeepSeek / OpenCode Go style providers, **version pinned to the 1.12 series**, headless first (RPC), terminal mode
later. Roles on a Claude subscription stay on Claude Code; no Anthropic key or token ever goes into pi. The pilot is a
test role `pi-probe` with no access and no work duties.

A pi role is not a tmux window and not a Claude session: nobody can type into it. One **supervisor** process per role
(`aia pi serve <role>`, systemd user unit `aia-pi@<role>.service`) owns pi's stdin/stdout RPC pipe, feeds it the role's
ai-most inbox and keeps a state file. The rest of the engine reads that file and pi's own session JSONL.

## Install (outside the repository)

```
systemd-run --user --scope -p MemoryMax=2G -p MemorySwapMax=0 \
  npm install --prefix ~/.local/share/ai-most-agents/pi --ignore-scripts @earendil-works/pi-coding-agent@1.12
```

The binary is `<prefix>/node_modules/.bin/pi` (config `pi.command`, env `AIA_PI_BIN`; prefix: `pi.prefix`). It is a
node program: a user unit has no version-manager node on its `PATH`, so the installed unit needs an `Environment=PATH=…`
line with node's directory (see the comment in `contrib/systemd/aia-pi@.service`). Upgrade by installing the next
`1.12.x`, running the tests and the probe below; a new minor series is a new decision — pi has breaking changes in
minor releases and the RPC protocol still grows.

Telemetry: pi sends none of its own. Its only automatic network calls go to its vendor's site (the latest-version check
and the model catalog refresh); the supervisor sets `PI_OFFLINE=1` and `PI_SKIP_VERSION_CHECK=1` for the child, so there
are none. `/share` and `/bug` upload only when a person runs them (not available headless).

## Config

`pi` in the config: `wake_list` (a file with `[[entry]]` tables, `adapter = "pi"`; the default is the shared ai-most wake
list — a pilot may use its own file, see "Dispatcher"), `command`, `prefix`, `home`, `poll` (seconds between looks at the
inbox, default 3). `home` is pi's own agent directory (`PI_CODING_AGENT_DIR`: `models.json`, `settings.json`,
`sessions/`), default `~/.local/share/ai-most-agents/pi-home`, never the user's `~/.pi`.

A wake-list entry reads these args itself; every other arg is passed to pi unchanged:

| arg | meaning |
| --- | --- |
| `--cwd <dir>` | the directory pi runs in (the session store is keyed by it) |
| `--provider <alias>` | one of OUR providers (`sub-a`, …): base URL, window, proxy, TZ and key come from `provider_spec` |
| `--model <id>` | the model id sent to the endpoint |
| `--home <dir>` | the role's work home (`context.md`) |
| `--prompt-file <file>` | the system prompt (passed as `--system-prompt`) |

Example: `args = ["--cwd", "<dir>", "--provider", "sub-a", "--model", "m-flash", "--prompt-file", "<dir>/system.md",
"--no-extensions", "--no-skills", "--no-context-files", "--tools", "bash"]`. The guard extension is always loaded with
`-e` (explicit `-e` works with `--no-extensions`).

## Providers and the key

`aia pi models [--write]` shows / writes `<pi home>/models.json`: one custom provider per alias of the pi roles, id = the
alias, `baseUrl` from `provider_spec`, `api: "anthropic-messages"`, the models listed in the provider object (`models`)
plus the role's, `contextWindow` from the provider `window`. **The file holds no key**: `apiKey` is `$AIA_PI_API_KEY`;
the supervisor puts the key (read by `provider_spec.key_of`: the provider folder's `key`, the env var, the key file) into
that variable of the child's environment only, together with the provider's proxy (`HTTPS_PROXY`, `NODE_USE_ENV_PROXY=1`)
and TZ. Every `ANTHROPIC_*`, `CLAUDE_*` variable of the supervisor's environment is dropped from the child's.

## Supervisor (`aia pi serve <role>`)

1. Spawns `pi --mode rpc --session-id <id> [--provider … --model … --system-prompt …] -e aia-guard.ts <args>` in `--cwd`.
   The id is derived from the role name (`pi.session_id`), so every start resumes the same conversation. pi's stderr
   goes to `{state}/adapters/pi/<role>.err` (cut past a megabyte).
2. Every `pi.poll` seconds: `aimost inbox count <role>`; when events wait, `aimost inbox unread <role>` (no ack) and
   **one** message for all of them: `N new in inbox:` and the event lines as the Claude hook shows them (text up to 8000
   characters per event; longer ones carry `aimost inbox show` as the pointer). `get_state` decides: pi idle → `prompt`;
   pi working or compacting → `follow_up`.
3. **Ack only after pi accepted** (`success: true`): `aimost inbox unread <role> --ack`. A refused or failed send, or pi
   dying meanwhile, leaves the events unread and they are sent again. An event that arrived between the read and the ack is
   returned by the ack; it is kept in memory and sent next (a crash in that instant loses it — the gap is one event wide).
4. Keeps `{state}/adapters/pi/<role>.json`: `pid` (supervisor), `child_pid`, `session_id`, `session_file`, `status`
   (`starting|idle|busy|compacting|restarting|stopped`), `last_event`, `context {tokens, window, percent}`, `model`,
   `provider`, `restarts`, `errors`, `updated`.
5. A provider error — an assistant message with `stopReason: "error"` or `auto_retry_end` with `success: false` — is
   classified by the same function as the Claude StopFailure hook (`hooks.classify_failure`) and appended to the fallback
   journal (`fallback.record_failure(role, "pi-<provider>", class, now)`); a class-less error (a rejected key) is only logged.
6. pi dying: restart with a pause 1, 2, 4 … 60 s (reset after a minute of life), same session. SIGTERM: `abort`, close
   pi's stdin, exit; the unit's `KillMode=control-group` and `MemoryMax` cover the child.
7. `aia pi compact <role> [focus]` writes `<role>.ctl`; the supervisor runs RPC `compact` (`customInstructions` = focus)
   when pi is idle and answers in `<role>.ctl.done`. `Harness.compact` is the same request.

Log: `{state}/pi.log`. `aia pi ls|show` read the state; `aia up|close <role>` start / stop the unit.

## What the adapter gives (caps) and what it does not

Given: `status` (`idle|busy|unknown` from the state file; `unknown` — never `idle` — without a live supervisor), `windows`
(the supervisor as the "live process"), `harness.of` / `find` / `role` precedence (after the tmux harnesses; **not** in
`harness.ADAPTERS`, so the panel's table is unchanged: `harness.SUPERVISED`), `stats` (`aia stats` rows from pi's session
JSONL and the state file; pi's compaction entries do not say who asked, all count as auto), `compact` (RPC), `up`/`close`.

Not given (gaps): idle compaction rows and the `ping.*` ladder (no `idle` cap), session settings and tiers (no
`settings`), sleep, engine hooks / budget advice (the guard is the only extension), `/self-compact` / `/self-restart` /
`/session-config` skills, terminal mode (a TUI pi cannot be reached from outside: an own extension with a socket or spool
directory is the plan), the panel row (a collector and a TABLE row), provider moves by the fallback step (it acts on
live Claude sessions; for a pi role it only sees the journal), usage events in `usage.db`, limits of `go-*` accounts for
pi spend (the account's own poll still counts them), Windows.

## Guard (`pi/extensions/aia-guard.ts`)

A pi extension on `tool_call`: refuses a `bash` command with a dollar-brace inside double quotes (a port of
`bash_lint.has_brace_in_double_quotes`), `rm` with a non-absolute path, `pkill -f`; refuses `write` / `edit` outside the
role's cwd (plus `AIA_PI_ALLOW`). **A soft guard, not a boundary**: it runs in pi's process with its rights and the shell
can do anything the user can; the cwd jail does not look into bash. Real isolation (bubblewrap, a container, a separate
user) is the next stage; until then a pi role gets only what the user can lose.

## Dispatcher of ai-most

The ai-most dispatcher does not know the `pi` adapter and must not: for a role that is not in the wake list it finds the
default (Claude) adapter, no live session, and in CLI mode leaves the events alone (`pi-probe: cli, 1 unread peer
message(s), no live session — leaving it alone`); it types nothing into anything. A wake-list entry with `adapter = "pi"`
in the SHARED wake list would be an adapter that does not load: the role counts as closed, each pass feeds the failure
streak and the owner is told after five. So a pi role lives in its own wake-list file (`pi.wake_list`) and is not
registered with ai-most; delivery is the supervisor's polling. An ai-most adapter `pi` (a `live` from the state file, no
`nudge`) would make the shared list safe; it is not written (the bridge is not touched from here).

## Probe (the pilot)

`pi-probe` (agent folder in `agent.dirs[0]`, `harness: pi`, no bot, no chat; a state dir of its own; system prompt: answer
each event with one `aimost inbox put <sender> "<reply>" --from pi-probe`). `aimost inbox put pi-probe "probe: reply
pong" --from <session>` is answered in the sender's inbox in a few seconds. Measured 26.12 (1.12.0, a Go provider,
`deepseek-v4.1-flash`): reply 3.7–4.3 s; pi child ≈ 120–130 MB RSS, supervisor ≈ 28 MB, unit 92–155 MB (peak 320 MB at
compaction); RPC compact of a 54k-token conversation to ≈ 21k in 15 s; two crashes of pi → restarts after 1 s and 2 s;
a `follow_up` while busy and a late event after the ack both exercised.

Test: tests/test_pi.py::Table, tests/test_pi.py::Roles, tests/test_pi.py::Models, tests/test_pi.py::Serve,
tests/test_pi.py::Transcript, tests/test_pi.py::Guard, tests/test_harness.py, tests/test_harness_gate.py.
