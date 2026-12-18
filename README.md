# ai-most-agents

Long-running Claude Code sessions that survive context compaction, plus the **Workbench** panel: a local web page that shows
all your agent sessions (tmux windows) and gives you live terminals, categories and spend charts.

Two parts, one repository:

- **`aia`** — the engine (`src/aia`, `bin/aia`) and a Claude Code plugin (`skills/`, `hooks/`): a work home with `context.md`,
  `/self-compact`, `/wake-up`, `/self-restart`, return recipes, idle compaction, named sessions in tmux (`aia up`, `aia close`).
- **Workbench** (`panel/`) — the browser panel over the tmux session `agents`: sessions tree, slots with terminals, agent cards, spend.

Python standard library only. Linux, tmux only (no other multiplexer).

## Requirements

- `python3` 3.9+, `tmux`, the Claude Code CLI (`claude`)
- `ttyd` — live terminals in the panel (`sudo apt install ttyd`, or a release from https://github.com/tsl0922/ttyd/releases)
- `nginx` — **required for the panel's terminals and the "Расходы" (spend) section** (see "Why nginx" below); the page itself works without it
- systemd user services (the installer uses them)
- optional: the ai-most Mattermost bridge (`aimost`) — only for the panel's "compact" button and chat inbox; without it they say so

## Install

```bash
git clone https://github.com/lucard17/ai-most-agents && cd ai-most-agents

# 1. the plugin (hooks and /skills for your Claude Code sessions)
claude plugin marketplace add lucard17/ai-most-agents
claude plugin install ai-most-agents@ai-most-agents

# 2. the engine on PATH, and the panel as systemd user services
ln -sf "$PWD/bin/aia" ~/.local/bin/aia
deploy/install.sh --nginx ~/.config/ai-most-agents/nginx     # any directory you like
```

`deploy/install.sh` checks `python3`, `tmux`, `ttyd`; renders the units from `deploy/systemd/*.service` (the `@REPO@` placeholder
becomes this checkout) into `~/.config/systemd/user`; enables and starts `tmux-agents` (the tmux session `agents`),
`ttyd-agents` (terminals, 127.0.0.1:7682), `agents-web` (the panel, 127.0.0.1:8767) and `aia-dashboard` (spend, 127.0.0.1:8765).
It also adds one line to `~/.tmux.conf` that includes `deploy/tmux.conf`: Ctrl+Z is turned off in panes running `claude` (it would suspend the session with no way back; the key only shows a message). The line is marked, added once, and removed by `deploy/uninstall.sh`.
It is idempotent: run it again after `git pull`. Flags: `--nginx <dir>` (write the site files there), `--no-start`, `--no-tmux-conf`.
Remove everything with `deploy/uninstall.sh` (`--keep-tmux` keeps the tmux server, and so your running agents).

### Why nginx

The page asks for terminals at `/term/` and for spend at `http://usage.localhost/` on the same origin. Both are proxied by nginx
(`deploy/nginx/agents-web.conf`, `usage.conf`; sites `agents.localhost` and `usage.localhost`, loopback clients only). Without nginx,
http://127.0.0.1:8767 shows the tree, cards and categories, but terminal slots stay empty and the spend section is blank.
There is no built-in proxy. After `--nginx <dir>`: add `include <dir>/*.conf;` inside `http {}`, `sudo nginx -t && sudo nginx -s reload`,
and open http://agents.localhost (browsers resolve `*.localhost` to 127.0.0.1 by themselves).

## First steps

```bash
aia up my-agent          # start a named session in tmux (window "my-agent" in tmux session "agents")
aia check                # sessions started around their wrapper (exit 1 if any)
```

Open http://agents.localhost (or http://127.0.0.1:8767 without nginx) and use the **Сессии** (Sessions) section:

- the left list is categories with agents and their status; drag an agent onto a slot to open its terminal there;
- a slot holds several **tabs**; drag agents onto a slot or a tab, drag tabs between slots; the pin 📌 keeps a tab from being replaced;
- categories are free labels (`+ новая категория`, drag an agent onto a category title) — they do not touch the processes;
- ⓘ opens the agent card: context chart with compactions, spend by day, inbox; actions (start, restart, compact, close — in the card and the agent menu) show a dry run first;
- the page address is its state (layout, slots, tabs, card) — copy it, reload it, go back.

All engine commands: `aia --help`.

Per-session settings — context thresholds, context window, idle compaction ping (mode, thresholds, period) — live in the
session's recipe and are changed with `/session-config`; see [`docs/session-settings.md`](docs/session-settings.md).
How a launch is assembled from its layers: [`docs/launch-builder.md`](docs/launch-builder.md). Return recipes, restarts,
`self-restart`, `up/close`, `tab`: [`docs/recipes-and-restart.md`](docs/recipes-and-restart.md). Idle compaction and
self-compaction: [`docs/idle-compaction.md`](docs/idle-compaction.md). Work home and hooks:
[`docs/hooks-and-work-home.md`](docs/hooks-and-work-home.md). Usage and spend:
[`docs/usage-and-spend.md`](docs/usage-and-spend.md). Remote nodes and the panel:
[`docs/node-and-panel.md`](docs/node-and-panel.md). All behaviour-canon documents: [`docs/README.md`](docs/README.md).

## Remote agents (nodes)

The panel can list the agents of another machine (a server, a container) next to the local ones. By default it only **reads**: no
terminal, no restart/close/compact, no spend chart; a terminal and restart/close appear only if you configure them for that node (below). Nothing listens on the node: the panel runs a command you configure — usually
`ssh` — that prints the node's agents once and exits.

On the node, `aia node tree --json` prints one JSON object (`node`, `ts`, `items` with name, mark, status, model, context %, idle
seconds, unread count, cwd, tmux window id, launcher). It takes no other arguments, writes nothing, never prints message text, keys
or environment values, and is capped at 200 items / 256 KB. `AIA_NODE_NAME` sets the node's name (else the host name).

On the panel machine, add to `~/.config/ai-most-agents/config.json`:

```json
{
  "nodes": {
    "host-a": {
      "cmd": ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "host-a", "docker", "exec", "-u", "agent", "agents", "aia", "node", "tree", "--json"],
      "interval": 15
    }
  }
}
```

- `cmd` is an argument list, run without a shell with stdin closed; the panel appends nothing to it. `interval` — seconds between
  polls (5–3600, default 15); optional `timeout` — hard limit of one poll in seconds (2–30, default 10 or the interval if smaller).
- Polling runs in the background; `/api/tree` only reads the last answer, so a dead node never slows the page.
- Remote agents appear as ordinary cards in their categories with a `⬡ <node>` badge. A remote agent is always named `name@node` (in the
  list, the address `&a=`, categories, slots and saved layouts), so it never clashes with a local agent or another node's; local tmux
  windows with `@` in the name are ignored for that reason. A failed command, a timeout, output over 512 KB or an answer that is not the
  expected JSON marks the node "unavailable" (a line above the list, a badge on its cards) but the last good answer stays on screen;
  once that answer is older than 3 intervals the cards are marked "устарело". A node that never answered has no cards.
- **Terminal and control (optional, off unless you write them).** A node may also have `attach` — the command that opens the agent's tmux
  window on that node — and `actions` with `restart` and/or `close`. All are argument lists like `cmd`: no shell, and the panel invents no
  command of its own. The only substitution is `{agent}` (the agent's name on the node) and `{window}` (its tmux window id, from the
  node's own answer), replaced inside the arguments; a name or id that does not match its pattern, or an agent that is not in the
  node's current answer, is refused. A node without `attach` shows no terminal, without `actions` no buttons — exactly the read-only
  behaviour above. Restart and close ask first (the panel shows the command, you confirm) and are written to the action journal.
  The terminal is the same ttyd as for local agents; the command runs as the panel's user, so its ssh key must work without a prompt
  (an agent or an unencrypted key restricted on the node); keep passwords and keys out of the config.

```json
{
  "nodes": {
    "host-a": {
      "cmd": ["ssh", "-o", "BatchMode=yes", "host-a", "docker", "exec", "-u", "agent", "container-a", "aia", "node", "tree", "--json"],
      "attach": ["ssh", "-t", "-o", "BatchMode=yes", "host-a", "docker", "exec", "-it", "-u", "agent", "container-a", "tmux", "-S", "/var/lib/aia/tmux.sock", "attach", "-t", "agents:{window}"],
      "actions": {
        "restart": ["ssh", "-o", "BatchMode=yes", "host-a", "docker", "restart", "container-a"],
        "close": ["ssh", "-o", "BatchMode=yes", "host-a", "docker", "exec", "-u", "agent", "container-a", "tmux", "-S", "/var/lib/aia/tmux.sock", "kill-window", "-t", "{window}"]
      }
    }
  }
}
```

  (The commands are the operator's: the example restarts the whole container, which restarts every agent in it.)
- Security: use `ssh -o BatchMode=yes` with a key that may run only that command (`command="…"` in `authorized_keys`, or a user that can
  only `docker exec` it); the panel passes no arguments to `cmd`, so the node command cannot be steered from the page. The reply is validated field by field before it is shown.

## Run an agent in a container

One role in a Docker container on an ordinary Ubuntu server (Docker Engine + systemd): Claude Code on DeepSeek with its own
token, an outbound firewall with a per-role allowlist, secrets by owner, a tmux socket in a volume that the host tools can attach to.
See [`deploy/container/README.md`](deploy/container/README.md).

## Configuration

User file `~/.config/ai-most-agents/config.json` (or `$AIA_CONFIG_HOME/config.json`); a project file
`<project>/.claude/ai-most-agents.json` wins over it. Defaults are in `src/aia/config.py`.

```json
{
  "providers": {"go": "claude-go", "local": "claude-local"},
  "protected_launcher_prefixes": ["claude-bot-"],
  "close": {"wrapper_markers": ["my-wrapper"]}
}
```

- `providers` — aliases for `aia up <name> --provider <alias>` and `aia restart run <name> --provider <alias>` (and the provider
  choice in the panel): alias -> launcher program. Only `claude` -> `claude` is built in; your entries are added to it.
- Anthropic-compatible providers (DeepSeek, MiniMax, any other): `bin/claude-compat` is the engine, and the provider is the name
  the launcher is called under — `claude-deepseek` (DeepSeek, https://api.deepseek.com/anthropic) and `claude-minimax` (MiniMax
  Coding Plan, https://api.minimax.io/anthropic) are symlinks to it, and any `claude-<name>` works the same way (`ln -sf
  "$REPO/bin/claude-compat" ~/.local/bin/claude-minimax-b`, then `"providers": {"minimax-b": "claude-minimax-b"}`): one provider
  per subscription. Its settings are the config object of that name; `"preset": "<family>"` inherits the family's object, so a
  second subscription names only its key: `"minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"}` (built-in
  families: `deepseek`, `minimax`; a provider of no known family gives `base_url` and `model` itself). Harness (Claude Code) ->
  provider -> model, the model is optional (a default per family, overridden by `--model`, the session's model setting,
  `<PROVIDER>_MODEL` or the config). The key is never in the repo: `DEEPSEEK_API_KEY` (`MINIMAX_API_KEY`; upper case, `-` -> `_`:
  `MINIMAX_B_API_KEY`), or
  `"deepseek": {"key_file": "<a KEY=value file>", "key_var_template": "DEEPSEEK_KEY_{AGENT}", "model": "deepseek-flash"}` (one key per agent by its name: `DEEPSEEK_KEY_CHAT_STEWARD` for `chat-steward`; an agent without its own key gets none) or one shared `key_var`. Every agent may have its own:
  `"agents": {"<name>": {"deepseek": {"model": "deepseek-v4-pro", "key_var": "OTHER_KEY"}}}` overrides the default for that agent
  (keys: `key_file`, `key_var`, `key_env`, `model`, `subagent_model`, `base_url`, `window` — the context window exported as
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, `models` — the model list the panel offers). `aia key set <agent>` saves an agent's token into the key file (hidden prompt, never printed; `aia key ls` shows who has one, `aia key rm` removes it). `claude-deepseek --aia-show -n <name>` prints
  what would run, never the key.
- `aia pack <agent> [--out <dir>] [--tar] [--check] [--strict]` builds a clean move kit of one agent (role, pinned work home,
  memory, recipe and config with placeholders, launchers, `INSTALL.md`, `manifest.json` with sha256). A deterministic scan refuses
  files that look like secrets (skipped, only name and rule recorded; exit 3; `--strict` writes nothing then); `--check` prints the
  plan and writes nothing. The token is never in the kit: write it on the new machine with `aia key set <agent>`.
- `protected_launcher_prefixes` — executables on `PATH` whose name starts with one of these are **identities**: wrappers that carry
  an account (e.g. a git account) and run the provider program named by `AIA_INNER` (`claude-capped` when unset). A recipe
  `launcher` that starts with one is read as the session's `identity`. `identities` — more wrapper names, optional. Empty by default.
- `close.wrapper_markers` — substrings of command lines of wrapper processes that `aia close` stops together with `claude`.
- `AIA_PANEL_USER` (environment of `agents-web`) — the sender name the panel uses for "Сжать" (default `user`).

## Security notes

- Everything listens on 127.0.0.1 only: panel 8767, ttyd 7682, dashboard 8765. nginx sites allow loopback clients only.
- The panel answers only for Host `agents.localhost`, `localhost`, `127.0.0.1` and checks `Origin` on every POST (DNS rebinding, cross-site forms).
- Actions are an allow-list (`up`, `restart`, `compact`, `close`, `forget`), names must be known agents, providers must be config keys; every action is logged in the panel database; commands run without a shell.
- **ttyd runs writable (`-W`) and without a password: anyone who can reach 127.0.0.1:7682 types into your agent sessions with your rights.** Use the panel on a machine where only you have a login; do not forward these ports.
- Do not put secrets into `config.json`; the panel does not need any.

## Direction

Agents are local tmux windows; agents on other machines are visible read-only (see "Remote agents"). Controlling them from the
panel is a planned direction.

## Troubleshooting

- **"host not allowed" / 403** — you opened the panel by another name or an IP. Use `agents.localhost`, `localhost` or `127.0.0.1`.
- **A terminal slot is empty or "connection closed"** — no nginx site (see "Why nginx") or `ttyd-agents` is down:
  `systemctl --user status ttyd-agents`, `journalctl --user -u ttyd-agents -n 30`.
- **"Расходы" is blank** — `systemctl --user status aia-dashboard` and the `usage.localhost` site (`--nginx`).
- **`tmux-agents` fails with "duplicate session"** — a tmux session `agents` was started by hand; `install.sh` then enables the unit without starting it. Stop that tmux server or keep using it.
- **`aia up` says the provider is unknown** — add the alias to `providers` in the config.
- After changing the unit templates: run `deploy/install.sh` again.

## Where state lives

- `~/.local/state/agents-web/` — panel database `panel.db` (action log, layouts, order) and `groups.json` (categories)
- `~/.local/state/ai-most-agents/` (or `$AIA_DATA_DIR`) — recipes of named sessions, work-home pins
- `~/.config/ai-most-agents/config.json` — configuration
- `~/.config/systemd/user/{tmux-agents,ttyd-agents,agents-web,aia-dashboard}.service` — rendered units
- `~/.claude/sessions`, `~/.claude/projects` — Claude Code's own files, read only

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t tests
cd panel && python3 -m unittest discover tests
```

MIT, see `LICENSE`. Working notes for contributors: `CLAUDE.md`, `panel/CLAUDE.md`.
