# ai-most-agents

Long Claude Code sessions that survive compaction. A Claude Code plugin, MIT.

Compaction squashes the conversation, not files. Everything a session knows only from the conversation — "I already
checked X", "this server is busy with my test", "after Y do not forget Z" — disappears without a trace. This plugin makes
a session put that knowledge into files first, compact itself, and come back by reading those files and checking them
against the world.

| | |
| --- | --- |
| **work home** | one folder per task with `context.md`, pinned to the session id — found again after compaction, restart or hand-over; default `<repo>/.work/<session name>/` (`.work/` keeps itself out of git) |
| `/pre-compact` | checklist: uncommitted work, state outside git, memory, docs, promises to other sessions, background tasks → files |
| `/self-compact` | the session compacts itself: after its turn `/compact <pointers-only focus>` is typed into its own pane, then `/wake-up` |
| `/wake-up` | read `context.md` first, trust it over the summary, check each line against the world, continue |
| `/home` | pin or show the work home |
| `/session-config` | show this session's settings or change one (inbox mode, home pin, idle compaction, reply shape, context window) — applied by a hook, by session id |
| `/playbook` | the agreed playbook: the person agrees once (`/playbook agree <playbook>`), then the steps run without questions, each with a proof, and the tool hands the work over to the next actor (`aia playbook`); `/playbook free` ends the work-without-asking mode |
| `/self-restart` | the session restarts itself after its turn: same conversation, same pane, fresh environment and settings, then `/wake-up`; where it comes back is its return recipe (`aia recipe`) |
| *(Stop hook)* | a turn ending with a question to the person in text is sent back once: ask it with AskUserQuestion, so the tab shows a raised hand (`ask_guard.enabled`) |
| `aia tab` | start a named session or a role (`claude --agent`) in a zellij/tmux tab or in the background, one copy per name |
| `aia idle` | compact idle sessions a few minutes before their prompt cache expires (cheap while warm) |
| `aia restart` | restart sessions one by one with `--resume` — only idle, only after the session agreed |
| `aia stats`, `aia tiers` | context size and compactions per session; per-session context thresholds and a hook that tells the session when to compact |

No chat server needed. If the [ai-most](https://github.com/lucard17/ai-most) bridge is installed, `/wake-up` also
reads the session's inbox and reminders go through it.

## Install

Requires Python ≥ 3.8 (standard library only) and Claude Code.

```bash
git clone https://github.com/lucard17/ai-most-agents
claude --plugin-dir ./ai-most-agents          # try it in one session
```

Or install it from the repo itself (it is its own marketplace) and keep it for every session:

```bash
claude plugin marketplace add ./ai-most-agents
claude plugin install ai-most-agents@ai-most-agents --scope user
```

While the plugin is enabled its `bin/` is on the session's `PATH`, so the skills and you can call `aia` directly. Claude
Code installs a copy of the plugin per version (`~/.claude/plugins/cache/…/<version>`), even from a local folder: an edit
reaches the sessions after a version bump in `.claude-plugin/plugin.json` and `claude plugin update`, and a session picks
it up when it starts.

### `aia` outside Claude Code

- In your own terminal: `ln -s <clone>/bin/aia ~/.local/bin/aia` (the launcher follows the link to the clone).
- In CI, or anywhere without Claude Code: `pip install git+https://github.com/lucard17/ai-most-agents@<tag>` puts `aia` on
  the `PATH`. Playbooks need no session there: `aia playbook render --values <case>.env --format md` prints the
  expanded playbook of a concept + values pair (the values name their concept in a `# concept: <path from the repo
  root>` line) — a note for the merge request that reviews them; the exit code is 1 when it does not pass `check`.

### Which projects get it

| Scope | Written to | Who gets the plugin |
|---|---|---|
| `user` | `~/.claude/settings.json` | every session of yours, in any folder |
| `project` | `<repo>/.claude/settings.json` (committed) | everyone working in the repo |
| `local` | `<repo>/.claude/settings.local.json` (not committed) | you, in this repo only |

- On everywhere but off in one project: from that project, `claude plugin disable ai-most-agents@ai-most-agents --scope local`.
- Only in some projects: install with `--scope local` (or `project` for the team) from each of them instead of `user`.
- Settings that differ per project (the plugin's own: `.claude/ai-most-agents.json`; environment variables of other tools)
  go into that project's files; `env` in `.claude/settings.local.json` beats the environment a session was started with.
- A project with its own `/session-config` keeps the bare name; the plugin's is then `/ai-most-agents:session-config`.
- Check: `claude plugin list`, `claude plugin details ai-most-agents@ai-most-agents`, `/plugin` in a session. Effects
  start in new and restarted sessions.

## Where `/compact` can be typed automatically

Claude Code cannot run `/compact` on its own; something has to type it into the session's input.

| Where the session runs | `/self-compact` |
| --- | --- |
| zellij | automatic |
| tmux | automatic |
| background session (`claude --bg`) | automatic: stopped after its turn, resumed with `/compact <focus>`, then with `/wake-up` |
| plain terminal | the session prints a ready `/compact …` line; paste it yourself (no process may inject input into another terminal) |

Typing is careful: only into an empty input line (never glued onto what you are typing), only into the same Claude
process that filed the request, in short chunks (a long single write is taken as a paste), once per request, and not at
all if the request is older than 15 minutes. The session must have a name (`/rename` or `claude -n`) so its pane can be
told from others.

## Configuration

`.claude/ai-most-agents.json` in the project, `~/.config/ai-most-agents/config.json` for the user; the project wins.
All keys are optional; defaults in [`src/aia/config.py`](src/aia/config.py).

```json
{
  "home": {"pin": "{data}/pins/{session_id}"},
  "extra_steps": {"pre-compact": ".claude/sessions/pre-compact.md", "wake-up": ".claude/sessions/wake-up.md"},
  "tab": {"launch": ["claude", "--agent", "{role}", "-n", "{name}"], "sessions": [["ops-*", "infra"]]},
  "idle": {"pct": 70, "lead": 600, "compact_tokens": 100000},
  "context": {"tiers": [["review-*", 20, 35, 50]]}
}
```

## Fitting into a project's own harness

The plugin does the common part; a project adds to it, nothing is replaced:

- **Extra steps.** `/pre-compact` and `/wake-up` end with `aia steps <skill>`, which prints the project's file of
  additional steps (open merge requests, a task tracker, test stands — whatever your project needs).
- **Its own home pin.** If the project already pins work homes, point `home.pin` at its path template; there is never a
  second home.
- **Its own launcher.** `tab.launch` and a role's `launch:` run roles the project's way (a wrapper script, a different
  binary) for a *first start* only. A *return* (`/self-restart`, `aia restart run`, the recipe, a background resume) repeats
  the live process instead: the person's `aia recipe set <name> launcher <program>|claude`, else the program in the
  process's `AIA_LAUNCHER`, else plain `claude` when the process has no `ANTHROPIC_BASE_URL`. A wrapper that wants
  returns to come back through it exports `AIA_LAUNCHER=<its program>` before it execs claude. A process on a provider
  nothing names (`ANTHROPIC_BASE_URL` set, no `AIA_LAUNCHER`) is not restarted blindly: the refusal names the variables
  (never their values) and the command that fixes it. When a role's `launch:` program and the process disagree,
  SessionStart tells the session once.
- **Short names.** Skills run by their bare name (`/self-compact`) unless a project or user command already has that
  name; then the plugin's one is `/ai-most-agents:<name>`. To give the bare name to the plugin, turn your own command
  into the extra-steps file.

## Running idle compaction on a timer

`aia idle once` makes one pass: idle sessions close to losing their prompt cache are compacted first — and idle
sessions bigger than `idle.compact_tokens` (default 100000 tokens; `0` — off) regardless of their cache. Nothing
installs a timer for you; examples are in [`contrib/`](contrib):

- Linux: [`contrib/systemd`](contrib/systemd) — a user service and a 5-minute timer (`systemctl --user enable --now
  aia-idle.timer` after copying both files to `~/.config/systemd/user/`).
- macOS: [`contrib/launchd`](contrib/launchd) — a LaunchAgent with a 300-second interval (copy it to
  `~/Library/LaunchAgents/` and `launchctl load` it).

`contrib/systemd/aia-playbook-watch.*` is the same for playbooks: every 10 minutes `aia playbook watch` tells the
curator about steps running longer than their `Within`.

Check the path to `aia` in either file first: timers do not see the plugin's `bin/` on their `PATH`.

## Development

```bash
python3 -m unittest discover -s tests -t tests            # fakes for claude, zellij, tmux and /proc — no real sessions
python3 tools/mutate.py tools/mutations-compact.json       # each guard broken on purpose must fail a test
python3 tools/mutation_select.py --base origin/main        # which lists your change touches, and their test patterns
```

CI runs on a pull request only the mutation lists its diff touches, each against its own feature's tests
(`tools/mutation-tests.json` maps a list to its test pattern); a nightly workflow runs every list in full, one job per
list — a guard broken by a change outside the selected lists surfaces there by the list's name. Locally, reproduce one
list with the line CI runs: `python3 tools/mutate.py tools/mutations-idle.json -p 'test_idle*.py'`.

Behaviour is specified in [`openspec/specs`](openspec/specs); decisions in [`docs/decisions.md`](docs/decisions.md).

## License

MIT.
