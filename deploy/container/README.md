# Run one agent role in a container

One Docker container per role (and project): Claude Code on the DeepSeek provider with the role's own token, an outbound
firewall that lets only the role's allowlist through, secrets by owner, and a tmux session on a socket in a volume, so the
tools on the host (`aia`, the Workbench panel, a plain `tmux attach`) can see and drive it.
Target: an ordinary Ubuntu server with Docker Engine and systemd. Nothing here needs a Mac, OrbStack or launchd.

This was ported from design ideas, not from code: the layout and the scripts here are written for this repository.

## What it protects, and what it does not

Protects:

- **Network.** Default DROP on outbound traffic (IPv4 and IPv6). Allowed: loopback, established connections, the DNS
  resolvers of the container, and the hosts of `allowlist.txt`, resolved to addresses at start and every 10 minutes.
  A missing or empty allowlist, or an allowlist where nothing resolves, makes the container exit (fail closed).
- **Privileges.** The entrypoint runs as root only to set up (firewall, secrets, settings); every service then runs through
  `run-as.sh` as an unprivileged user with an empty capability set and `no_new_privs`.
- **The tooling.** The Claude Code binary and the managed settings are root-owned and not writable by the agent; the engine
  (`/opt/aia`) and the scripts (`/opt/aia-bot`) too. The root filesystem can be read-only (see the compose example).
- **Secrets.** Mounted read-only, copied at start to `/run/aia-secrets` (a root-created directory nobody can list), each file
  mode 400 owned by the one user that needs it. The chat bridge cannot read the agent's token, the agent cannot read the bridge's.
- **The host.** No Docker socket, no host home, no privileged mode; memory and process limits from compose.

Does not protect:

- **The token is readable by the agent process itself.** Claude Code needs it; whatever the agent runs from claude (its shell
  tool) inherits it. Give each role its own token, with its own spending limit, and revoke it when in doubt.
  The token is kept out of the tmux server, the supervisor and the other services, nothing more.
- **A container escape** (a kernel or runtime bug) ends the protection. The container is a boundary, not a vault.
- **DNS is open** to the container's resolver, so data can leave through DNS queries; and everything on an allowlisted host
  (for example `github.com`) is a possible way out of data too. Keep the list short.
- **`bypass` mode.** The default `AIA_BOT_PERMISSIONS=bypass` starts Claude Code with `--dangerously-skip-permissions`: the
  agent does not ask before running a command. The roles of this repository are written for that mode, and the container
  with its firewall is the boundary that replaces the prompts. The stricter option is `dontAsk`: the managed settings deny
  `WebFetch` and `WebSearch`, and the launcher no longer adds the bypass flag. The allow list in `install-settings.sh`
  (`Read Glob Grep Edit Write Bash`) is a starting point: tune it to the role. Both modes leave the firewall as the only
  limit on where data can go.

## Quick start (Ubuntu)

```bash
# 1. Docker Engine and the compose plugin: https://docs.docker.com/engine/install/ubuntu/
# 2. host layout and the systemd unit (never writes secrets); --dry-run shows what it would do
sudo deploy/container/install-host.sh --dry-run alice
sudo deploy/container/install-host.sh alice
# 3. the image (the Claude installer needs the internet at build time only)
deploy/container/bin/aia-bot build               # CLAUDE_CODE_VERSION=... and AIA_BOT_PERMISSIONS=... may be set;
                                                 # HTTPS_PROXY in the environment is passed to the build (host network)
# 4. the role's own token, typed hidden, written mode 600
sudo deploy/container/bin/aia-bot key alice
# 5. the allowlist and the agent definition (claude --agent alice)
sudoedit /etc/aia-bot/alice/conf/allowlist.txt
sudo -u '#1000' install -D agent.md /var/lib/aia-bot/alice/home/.claude/agents/alice.md
# 6. start (the unit restarts it on failure) and look
sudo systemctl enable --now aia-bot@alice
deploy/container/bin/aia-bot status alice
deploy/container/bin/aia-bot attach alice
```

`aia-bot` subcommands: `build`, `up`, `down`, `logs`, `attach`, `status`, `key <role>` (`up`/`down` are for hand use without systemd).

## Layout

On the host, per role `<role>`:

| Path | What |
| ---- | ---- |
| `/etc/aia-bot/<role>/compose.yaml` | the compose file (from `compose.example.yaml`) |
| `/etc/aia-bot/<role>/conf/` | mounted at `/etc/aia-bot` read-only: `allowlist.txt`, `secrets.conf`, `services.conf`, `pass-env` |
| `/etc/aia-bot/<role>/secrets/` | mounted at `/run/secrets` read-only: `deepseek-key`, `mm-token` (mode 600, root) |
| `/var/lib/aia-bot/<role>/home` | the agent's home: Claude transcripts and config, work home, memory, `work/` |
| `/var/lib/aia-bot/<role>/run` | `tmux.sock`, the way in for the host |
| `/var/lib/aia-bot/<role>/bridge` | state of the bridge user |

Config files:

- `allowlist.txt`: one `host[:port]` per line, `#` comments, port 443 by default.
- `secrets.conf`: `<file> <owner> [optional]`; a missing required file stops the container.
- `services.conf`: `name[?secret-file] user command`. Default: `agent`, the tmux session `agents` with one window named after the
  role running `claude-deepseek --agent <role> -n <role>`, restarted by the supervisor when it exits (pause 1 s doubling to 60 s).
  The optional `bridge` service starts only when `/run/aia-secrets/mm-token` exists. The ai-most bridge is not in the image:
  derive an image that adds `aimost`, and set the variable name your bridge reads.
- `pass-env`: names of container environment variables that may reach the agent. Everything else is dropped:
  the agent's environment is `PATH`, `HOME`, `USER`, `TERM`, `LANG`, the provider variables (`DEEPSEEK_MODEL`,
  `DEEPSEEK_SUBAGENT_MODEL`, `DEEPSEEK_BASE_URL`) and those names.
- `DEEPSEEK_API_KEY` appears only in the environment of the `claude-deepseek` command, put there by `run-as.sh --secret`.

One-shot mode: `docker run ... aia-bot entrypoint.sh exec claude-deepseek -p "..."` runs one command as the agent, with the key,
behind the same firewall, and exits with its status. `entrypoint.sh selftest` proves the firewall (policy DROP, the allowed set,
documentation-range addresses refused).

## How the host sees the agent

The tmux socket is in a volume: `tmux -S /var/lib/aia-bot/<role>/run/tmux.sock attach -t agents` (this is `aia-bot attach`).
The socket is owned by uid 1000 (the agent in the image): attach as a host user with uid 1000, or adjust the socket
group and mode yourself. A host-side `aia` or the panel that can be pointed at a tmux socket uses the same path.

## Update Claude Code

Pin it in the image: `CLAUDE_CODE_VERSION=<x.y.z> deploy/container/bin/aia-bot build`, then `sudo systemctl restart aia-bot@<role>`.
Auto-update is off in the managed settings, so a container never changes its own binary.

## Tests

```bash
deploy/container/tests/run.sh      # builds the image once, runs every test_*.sh, removes the image
```

Needs Docker; skips with a message when it is missing. Needs no real token and no internet at run time (the image build needs
the internet once for the Claude installer). Containers, the test network and the image are removed at the end.
