# ai-most-agents

Private. Long Claude Code sessions that survive compaction, plus the Workbench web panel over tmux. See `CLAUDE.md`.

## Requirements

- python3 (3.9+), no packages: the engine (`aia`) and the panel use the standard library only
- tmux — the only multiplexer; sessions live in the tmux session `agents`
- the Claude Code CLI (`claude`) and, for other providers, your own wrapper programs (named in the `providers` config key)
- ttyd — live terminals in the panel (`deploy/systemd/ttyd-agents.service`)
- nginx — optional: the panel listens on 127.0.0.1:8767 by itself, `deploy/nginx` has the site files for `*.localhost`
- aimost (the ai-most bridge) — optional: the panel's "compact" button and chat inbox features need it; without it they say so

## Commands for sessions

`aia up <name> [--provider P] [--dry]`, `aia close <name> [--yes]`, `aia restart run <name> [--provider P] [--dry]`,
`aia provider <name>`, `aia check`. Provider aliases and the protected launcher prefixes are config keys
(`providers`, `protected_launcher_prefixes` in `~/.config/ai-most-agents/config.json`).
