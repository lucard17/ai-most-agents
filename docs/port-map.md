# Port map

Upstream: the author's private harness repository (read-only). Every file of the session layer → where it goes.

| Upstream | Lines | Goes to | Generalization |
| --- | ---: | --- | --- |
| `bin/self-compact` | 220 | `aisess compact` (`request`, `fire`, `type`) | home pin from config (D5); terminal adapter (D4); `systemd-run` delay → detached child process |
| `hooks/self-compact-stop.sh` | 11 | `hooks/hooks.json` Stop → `bin/aisess-hook stop` | — |
| `bin/zellij-pane.sh` | 131 | `aisess/terminal/zellij.py` | pane identity check: drop the author's launcher pattern, keep `claude -n`, `--resume <id>`, title = session name |
| — (new) | — | `aisess/terminal/tmux.py` | `list-panes`, `capture-pane`, `send-keys -l` in chunks |
| `bin/session-rebind.sh` | 24 | `aisess/sessions.py` | pin path from config |
| `bin/agent-tab` | 320 | `aisess tab` (`open`, `bg`, `attach`, `ls`) | launcher from config (D5); mux session table from config; drop `setup` (bot creation — ai-most), drop memory-scope check |
| `bin/agents-compact` | 140 | `aisess idle` (`set`, `unset`, `ls`, `once`) | remind via pane / `--resume` / ai-most (D6); role default from agent frontmatter `idle-compact:`; timer → example systemd/launchd units |
| `bin/agents-restart` | 167 | `aisess restart` (`ls`, `ask`, `answer`, `run`) | answer stored locally (D6); browser-plugin detection → generic "child processes" column |
| `bin/context-stats` | 164 | `aisess stats` | inbox mode column only with ai-most |
| `bin/context-tiers` | 41 | `aisess tiers` | table from config |
| — (upstream lives in a workspace repo) | — | `hooks/hooks.json` PostToolUse → `aisess-hook budget` | context budget: advice / require `/self-compact` at the session's thresholds (D3) |
| `commands/self-compact.md` | — | `skills/self-compact/SKILL.md` | English; no workspace paths |
| `commands/wake-up.md` | — | `skills/wake-up/SKILL.md` | inbox step only with `aimost`; project extra steps (D5) |
| user `pre-compact.md` | — | `skills/pre-compact/SKILL.md` | common checklist only; machine-specific items dropped; project extra steps (D5) |
| — (new) | — | `skills/home/SKILL.md`, `aisess home` | pin / show the work home; SessionStart hook names the pinned home |
| `commands/inbox.md` | — | stays with ai-most | — |
| `config/context-tiers`, `config/agent-tab-sessions` | — | stay private | format documented, author's content not shipped |
| tests `self-compact`, `self-compact-stop`, `agent-tab`, `agents-compact`, `agents-restart`, `context-stats`, `context-tiers` | ≈1.2k | oracle for `tests/` | — |
| `bin/agents-mem*`, roles, flow, chat-* | — | stay private | out of scope |
