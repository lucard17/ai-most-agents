# Behaviour canon — index

These are the source-of-rules documents: each describes how a part of `aia` is supposed to behave, and a `Test:` line
names the test that keeps each rule. When code and a document disagree, check the test; when behaviour is meant to
change, change the rule and its test together.

| Document | What it rules |
| --- | --- |
| [`session-settings.md`](session-settings.md) | Per-session overrides kept in the session's recipe: context thresholds, context window, idle-compaction ping; `/session-config`; the panel's «Параметры сессии» |
| [`launch-builder.md`](launch-builder.md) | One launch builder: layers (provider profile → role tiers → session settings → explicit flags), model aliases and ceilings, one `--settings`, bypass flag, `aia launch show`, `aia providers limits` |
| [`multi-provider.md`](multi-provider.md) | Provider folders (`key`, `proxy`, `tz`, `claude/`): own `CLAUDE_CONFIG_DIR`, proxy/TZ through `--settings`, `aia providers init`, limits/usage/panel per provider |
| [`session-lifecycle.md`](session-lifecycle.md) | The map: where every part of a launch line comes from (declared state, never the old command line), create / configure / stop / start, invariants |
| [`recipes-and-restart.md`](recipes-and-restart.md) | The return recipe file; which program comes back; the return command; `aia restart`, `/self-restart`; `aia up`, `aia close`, `aia tab` |
| [`launch-quickstart.md`](launch-quickstart.md) | Starting an agent in one command (`aia up`: tab, home pin, wake list, task in the inbox, wrapper check) — the short regulation |
| [`idle-compaction.md`](idle-compaction.md) | Self-compaction requests (`aia compact`), idle compaction (`aia idle`): modes, triggers, delivery, exit codes, state |
| [`dispatch.md`](dispatch.md) | The session dispatcher pass (`aia dispatch once`): limits sample + idle compaction + nightly sleep + tasks in one timer; summary log, dry-run, failure isolation |
| [`tasks.md`](tasks.md) | Open obligations — `aia tasks show`, the dispatcher's `tasks` step: ai-plan stages of the agent, hanging rows, home control dates, the digest signature and its delivery |
| [`opencode.md`](opencode.md) | OpenCode V2 roles: wake-list entry, session map, service API and status, up/close/restart, self-compaction and idle compaction through the API, session settings, skills, sleep, panel |
| [`pi.md`](pi.md) | pi roles (pinned 1.12.x, headless over RPC): install, config, `models.json` without a key, the supervisor `aia pi serve` and its unit, the inbox feed (one prompt / follow-up, ack after acceptance), state file, fallback journal, compaction, guard extension, caps and gaps, the ai-most dispatcher, the `pi-probe` pilot |
| [`hooks-and-work-home.md`](hooks-and-work-home.md) | The work home (pin, default path, `context.md`, hygiene) and the plugin/Codex hooks: `SessionStart` (home pin; on Codex the role's agent file), `UserPromptSubmit`, `Stop` (ask-guard, reply-shape, self-check, self-compact, self-restart), `PostToolUse` budget and self-check nudge, `PreToolUse` guards (rm-home, bash-lint); skills and project extra steps |
| [`self-check.md`](self-check.md) | Self-check (`src/aia/self_check.py`): the `Цель:` line of `focus.md`, the PostToolUse nudge after N tool calls or M minutes, the Stop check on a turn that reports a wait on a rule, a window or a limit; modes off/remind/block |
| [`usage-and-spend.md`](usage-and-spend.md) | The usage database (`aia usage`), what is counted (weights, wake-ups, priced models), the dashboard (`aia dashboard`), `aia stats` (Claude, Codex and OpenCode), transcript archive, subscription limits (`aia limits`), panel spend collectors |
| [`fallback.md`](fallback.md) | Provider fallback: a session moves along its provider chain on repeated API errors or a nearly full subscription and back when healthy; the money ceiling of API providers; `aia fallback ls` |
| [`proxy-failover.md`](proxy-failover.md) | Failover proxy (`aia proxy serve|status`): a local Anthropic proxy in front of go-* — on repeated failures requests go to deepseek API on the fly without a restart, back after a cool-down; fallback usage ledger and daily USD cap |
| [`rebalance.md`](rebalance.md) | Subscription rebalance (`aia rebalance`): pools of interchangeable providers, hot/cold by limit windows and the projection to the reset, moving the biggest burner to the coldest fitting provider, its own timer, modes report/apply |
| [`off-peak.md`](off-peak.md) | Off-peak planning: the schedule (`usage.peak_utc`), `aia offpeak`, the rule for roles and sessions (autonomous work in off-peak, interactive as it comes), the peak / off-peak split in the reports |
| [`agent.md`](agent.md) | The agent layer above provider and session: the optional manifest `agent.json` (schema v1, `agent.dirs`), `aia agent show|ls|check` (read-only view and its sources), `report.md` and `/report` |
| [`mem0.md`](mem0.md) | The Mem0 block (`deploy/mem0/`, `bin/aia-mem0`): Qdrant + bge-m3 CPU embeddings + a mem0 REST/MCP server, DeepSeek extraction, local-only ports |
| [`node-and-panel.md`](node-and-panel.md) | The remote-node contract (`aia node tree --json`), polling and remote cards, optional attach/actions, the local panel (sections, actions, API, serving) |

Related: [`panel/docs/design.md`](../panel/docs/design.md) — the panel's own design notes;
[`deploy/container/README.md`](../deploy/container/README.md) — running a role in a Docker container;
[`adding-a-harness.md`](adding-a-harness.md) — checklist for bringing a new harness into the system.
