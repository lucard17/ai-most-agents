# Run one agent role in a container

One Docker container per role (and project): Claude Code on the role's model provider — the DeepSeek API (the default), a
Claude subscription through `claude setup-token` and a proxy, or another `claude-compat` provider — with the role's own
token or key, an outbound firewall that lets only the role's allowlist through, secrets by owner, and a tmux session on a
socket in a volume, so the tools on the host (`aia`, the Workbench panel, a plain `tmux attach`) can see and drive it.
A role that edits repositories gets a writable clone of the workspace in its home volume (git over ssh with its own key),
the tools `glab`, `plan` (ai-plan) and the ai-most bridge; a role can be moved in and out with one command (`role-transfer.sh`).
Target: an ordinary Ubuntu server with Docker Engine and systemd. Nothing here needs a Mac, OrbStack or launchd.

This was ported from design ideas, not from code: the layout and the scripts here are written for this repository.

## What it protects, and what it does not

Protects:

- **Network.** Default DROP on outbound traffic (IPv4 and IPv6). Allowed: loopback, established connections, the DNS
  resolvers of the container (and, behind Docker's embedded resolver on a compose network, its upstream servers from the
  `ExtServers` comment of `resolv.conf`: dockerd asks them from inside the container), and the hosts of `allowlist.txt`, resolved to addresses at start and every 10 minutes.
  A missing or empty allowlist, or an allowlist where nothing resolves, makes the container exit (fail closed).
- **Privileges.** The entrypoint runs as root only to set up (firewall, secrets, settings); every service then runs through
  `run-as.sh` as an unprivileged user with an empty capability set and `no_new_privs`.
- **The tooling.** The Claude Code binary and the managed settings are root-owned and not writable by the agent; the engine
  (`/opt/aia`) and the scripts (`/opt/aia-bot`) too. The root filesystem can be read-only (see the compose example).
- **Secrets.** Mounted read-only, copied at start to `/run/aia-secrets` (a root-created directory nobody can list), each file
  mode 400 owned by the one user that needs it. A service that must stay apart from the agent (user `bridge` exists in the image
  for it) gets its own secret files the agent cannot read. The chat bridge (below) is not such a service: it runs as the agent.
- **No path around the proxy.** The model is reached only through the provider's proxy (`PROXY` in `provider.conf`; its
  address is the one allowed destination for it). Closed: a model-provider host (a built-in list: Anthropic, Claude, OpenCode,
  DeepSeek, MiniMax, OpenAI; more in the optional `conf/provider-hosts`, one host or domain per line) in `allowlist.txt` or as
  the workspace git host stops the container ("provider host X must go through PROXY, remove it from allowlist.txt");
  `install-provider.sh` refuses a `NO_PROXY` / `no_proxy` that names a provider host, a parent domain of one, or `*`
  (the launcher sets `HTTPS_PROXY`, `HTTP_PROXY` and `ALL_PROXY` together); `init-firewall.sh --selftest` proves that
  `api.anthropic.com:443` is not reachable directly as the agent and that the proxy `host:port` is. Not closed: DNS queries to
  the container's resolver, and the allowlisted hosts that are not providers (a git host, a package mirror): keep them to
  hosts that give no access to a model.
- **The host.** No Docker socket, no host home, no privileged mode; memory and process limits from compose.

Does not protect:

- **The token is readable by the agent process itself.** Claude Code needs it; whatever the agent runs from claude (its shell
  tool) inherits it. Give each role its own token, with its own spending limit, and revoke it when in doubt.
  The token is kept out of the tmux server, the supervisor and the other services, nothing more. The same holds for the
  other secret files of the role installed into its home (`ssh-key`, `glab-token`, `plan-env`, the provider key/token in
  `~/.config/providers/`): they belong to the one user the session and the bridge run as, and the model can read them.
- **A container escape** (a kernel or runtime bug) ends the protection. The container is a boundary, not a vault.
- **DNS is open** to the container's resolver, so data can leave through DNS queries; and everything on an allowlisted host
  (for example `github.com`) is a possible way out of data too. Keep the list short.
- **`bypass` mode.** The default `AIA_BOT_PERMISSIONS=bypass` starts Claude Code with `--dangerously-skip-permissions`: the
  agent does not ask before running a command. The roles of this repository are written for that mode, and the container
  with its firewall is the boundary that replaces the prompts. The stricter option is `dontAsk` (or `allowlist`, below): the managed settings deny
  `WebFetch` and `WebSearch`, and the launcher no longer adds the bypass flag. The allow list in `install-settings.sh`
  (`Read Glob Grep Edit Write Bash`) is a starting point: tune it to the role. Both modes leave the firewall as the only
  limit on where data can go.

## Quick start (Ubuntu)

```bash
# 1. Docker Engine and the compose plugin: https://docs.docker.com/engine/install/ubuntu/
# 2. host layout and the systemd unit (never writes secrets); --dry-run shows what it would do
sudo deploy/container/install-host.sh --dry-run alice
sudo deploy/container/install-host.sh alice
# 3. the image (the Claude installer needs the internet at build time only). Where the installer host answers
#    "unavailable in region", build through the provider proxy: HTTPS_PROXY=http://<proxy-host>:<port> deploy/container/bin/aia-bot build
deploy/container/bin/aia-bot build               # CLAUDE_CODE_VERSION=... and AIA_BOT_PERMISSIONS=... may be set;
                                                 # HTTPS_PROXY in the environment is passed to the build (host network)
#    a role that works on infrastructure (ansible, terraform, promtool ...): `aia-bot build devops` after it (Dockerfile.devops, the
#    versions are its build arguments) and `image: aia-bot-devops:latest` in the role's compose.yaml
# 4. the role's model key, typed hidden, written mode 600 (deepseek-key by default; a Claude subscription role:
#    conf/provider.conf PROVIDER=claude, then `aia-bot key alice claude-token`)
sudo deploy/container/bin/aia-bot key alice
# 5. the allowlist and the agent definition (claude --agent alice)
sudoedit /etc/aia-bot/alice/conf/allowlist.txt
sudo -u '#1000' install -D agent.md /var/lib/aia-bot/alice/home/.claude/agents/alice.md
# 6. start (the unit restarts it on failure) and look
sudo systemctl enable --now aia-bot@alice
deploy/container/bin/aia-bot status alice
deploy/container/bin/aia-bot attach alice
```

A role moved from a workstation: copy its state with `role-transfer.sh export` there and `role-transfer.sh import` here
(see "Moving a role in and out"); it writes the provider settings, the agent definition, the home, memory and the
ai-most state. For a role that works in a repository add `conf/provider.conf` (provider, proxy, model, window),
`conf/mp.conf` + `AIA_BOT_MP_SYNC=1` (writable workspace clone), `conf/ssh/` and the key files (see the sections below).

`aia-bot` subcommands: `build`, `up`, `down`, `logs`, `attach`, `status`, `mp <role>` (clone the missing parts of the
writable workspace inside the running container), `key <role> [secret-file]` (the file is `deepseek-key` by default;
`up`/`down` are for hand use without systemd).

## Layout

On the host, per role `<role>`:

| Path | What |
| ---- | ---- |
| `/etc/aia-bot/<role>/compose.yaml` | the compose file (from `compose.example.yaml`) |
| `/etc/aia-bot/<role>/conf/` | (755, files 644: no secrets here, the agent reads it; `install-host.sh` fixes the modes on re-run) mounted at `/etc/aia-bot` read-only: `allowlist.txt`, `secrets.conf`, `services.conf`, `timers.conf`, `pass-env`, `provider.conf`, `mp.conf`, `ssh/`, `gitconfig`, and for the chat bridge `connection.env` and `aimost/` (with `aimost/remote/`), for playbooks `aipb.conf` and `ai-playbooks/config.json`; `mp-workspace/hosts.conf` (the workspace tools' ssh map) and `bin/` (the role's own scripts for timers) |
| `/etc/aia-bot/_shared/` | mounted into every role at `/etc/aia-bot-shared` read-only, no secrets: `connection.env`, the host-wide override of the roles' chat connections, and `remote/<role>.json`, the address book of the roles' inboxes |
| `/etc/aia-bot/<role>/secrets/` | mounted at `/run/secrets` read-only: `deepseek-key` (or `claude-token` / `<provider>-key`), and for the tools `ssh-key`, `plan-env`, `glab-token`, and for the chat bridge `bot-token`, `edge-secret` (mode 600, root) |
| `/etc/aia-bot/<role>/env` | systemd `EnvironmentFile` of the unit (`AIA_BOT_*` values compose maps: workdir, home pin, provider overrides, mp sync, ...) |
| `/var/lib/aia-bot/<role>/home` | the agent's home: Claude transcripts and config, the writable workspace clone (`work/mp`), work home, memory |
| `/var/lib/aia-bot/<role>/run` | `tmux.sock`, the way in for the host |
| `/var/lib/aia-bot/<role>/state` | mounted at `/var/lib/aimost` (`AIMOST_STATE_DIR`): the chat bridge's state, see below |

Config files:

- `allowlist.txt`: one `host[:port]` per line, `#` comments, port 443 by default; a private IPv4 network (`192.168.150.0/24:22`, inside 10/8, 172.16/12, 192.168/16) for hosts reached over a private link — a public range is refused. Model providers never go here (see "No path around the proxy").
- `secrets.conf`: `<file> <owner> [optional]`; a missing required file stops the container.
- `provider.conf`: the model provider, its proxy, model and window — see "Model provider". For `deepseek`, `DEEPSEEK_MODEL` in the role's
  `env` file beats `MODEL` here; when both are set and differ, the start log has a `WARNING`. Set the model in one place.
- `mp.conf`: the writable workspace repository and its nested repositories — see "Writable workspace and tools".
- `services.conf`: `name[?secret-file] user command`. Default: `agent`, the tmux session `agents` with one window named after the
  role running `claude-deepseek --agent <role> -n <role>` (or `claude-claude`, `claude-<provider>` — the launcher of the
  provider), restarted by the supervisor when it exits (pause 1 s doubling to 60 s).
  The services `link` and `dispatch` of the chat bridge (ai-most is in the image) start only when `/run/aia-secrets/bot-token` exists;
  both run as the agent. See "Chat bridge in the container".
- `commands.allow` (allow-list mode) and `workspace.conf` (workspace from git): see the two sections below.
- `ssh/`: `config`, `known_hosts`, `config.d/*.conf` — rebuilt into `~/.ssh/` at every start; `gitconfig` becomes `~/.gitconfig`.
- `pass-env`: names of container environment variables that may reach the agent. Everything else is dropped:
  the agent's environment is `PATH`, `HOME`, `USER`, `TERM`, `LANG`, the provider variables (`DEEPSEEK_MODEL`,
  `DEEPSEEK_SUBAGENT_MODEL`, `DEEPSEEK_BASE_URL`), the three context variables (see "Skills and the context window") and those names.
- `DEEPSEEK_API_KEY` appears only in the environment of the `claude-deepseek` command, put there by `run-as.sh --secret`.

One-shot mode: `docker run ... aia-bot entrypoint.sh exec claude-deepseek -p "..."` runs one command as the agent, with the key,
behind the same firewall, and exits with its status. `entrypoint.sh selftest` proves the firewall (policy DROP, the allowed set,
documentation-range addresses refused).

## How the host sees the agent

The tmux socket is in a volume: `tmux -S /var/lib/aia-bot/<role>/run/tmux.sock attach -t agents` (this is `aia-bot attach`).
The socket is owned by uid 1000 (the agent in the image): attach as a host user with uid 1000, or adjust the socket
group and mode yourself. A host-side `aia` or the panel that can be pointed at a tmux socket uses the same path.

## Chat bridge in the container

The image carries the ai-most bridge: `aimost` and `aimost-hook` on `PATH`, from the public repository at a pinned commit
(build argument `AIMOST_REF`, default a full commit sha; a release tag also works, with `AIMOST_COMMIT` naming the commit it must point at, and the
build stops when it does not). `/opt/aimost/VERSION` says what was built. The code
is in `/opt/aimost`, root-owned, not writable by the agent. A role that runs the bridge needs three more things: a connection template,
two secret files and a state volume.

**Who reads what.** One user, `agent`, for everything of the bridge: ai-most keeps one unix user's inbox, marks, question registry and
tokens, and its courier needs the same user as the session. So `aimost link serve`, `aimost dispatch serve` and the Claude Code session
are three processes of one user; this gives up the separation between the session and the bridge that the older `bridge` service had.
What stays: no other user reads the files (mode 400 / 600, directories 700), the container's environment never holds a secret, and the
services get theirs from files, not variables.

**What this means for the agent (accepted for a pilot).** `link` and `dispatch` run under the same uid as the session, so the model
behind the session can read the bot token and `EDGE_SECRET`, change the bridge's config (`connection.env` as written in its home) and the
files of the guards (`OWNER`, `CONFIRMERS`, `confirm-patterns`, `private-patterns`, ...), and restart `link` and `dispatch`. What it cannot do
is remove the registration of the hooks: they sit in the root-owned managed settings. A guard whose own data the agent can edit is
therefore a guard against mistakes, not against an agent that sets out to get round it. Full separation needs the bridge under its own
user, which ai-most must support first (one unix user's inbox, marks and courier); until then keep the role's token narrow (its own bot,
its own channels) and treat it as readable by the model.

| What | Where | Who writes it | Who reads it |
| ---- | ----- | ------------- | ------------ |
| bot token | secret file `bot-token` -> `~/.config/aimost/bots/<connection>/<role>` (400) | you, once | `link`, `dispatch`, the session's `aimost post` |
| `EDGE_SECRET` | secret file `edge-secret` -> a line of `~/.config/aimost/connections/<connection>.env` (600) | you, once | the same |
| the connection | `conf/connection.env` (template, **no secrets**; start fails when a key has `SECRET`, `TOKEN` or `PASSWORD`) | you | `install-bridge.sh` at every start |
| guard and prefix files | `conf/aimost/*`: `props-prefix`, `private-patterns`, `confirm-patterns`, `confirm-deny`, `peer-writable`, `peer-bots` -> `~/.config/aimost/` | you | the bridge and its hooks |
| the wake registry | `~/.config/aimost/wake.list`: the role, adapter `claude`, `relaunch = "off"` (`AIA_BOT_WAKE_RELAUNCH`) | the start | `dispatch` |
| inbox, marks, cursors, questions | `/var/lib/aimost` = `/var/lib/aia-bot/<role>/state` on the host | the bridge | the bridge, the session's hooks |

`~/.config/aimost` is in the home volume and is rewritten at every start (`connections/` and `bots/` are wiped first and rebuilt from the secret files, so a secret you took away leaves no copy in the volume);
`install-bridge.sh` never touches the state volume, it only makes the `inbox`, `marks` and `link` directories there (a hook stays
silent where they are missing). The connection name (`AIA_BOT_CONNECTION`, default `main`) names the cursor file.
`connection.env.example` shows the keys; it carries neutral values, and writes comments on lines of their own (ai-most does not cut a
trailing comment off a value). The template must name this role in `SESSIONS` (the start fails otherwise); `SESSIONS_CWD`, `RELAY`,
`BOT_SHARED`, `THREAD_ROUTE` and `HOOK_URL` do not belong in it.

`peer-bots` (ai-most 0.2.42): a container's connection carries only this role's bot token, so another role's bot posting in the chat
is an ordinary "peer" post — and a peer post makes the turn it starts read-only (`aimost peer-guard`). The file names our other
bots (one login per line, lower case, no `@`; `#` comments) whose posts are still delivered but no longer make a turn read-only:
put the whole set of our mp role bots into every role's `conf/aimost/peer-bots`. Without the file every own bot's post trips the
guard in a container; on a workstation (one connection for all bots) they are trusted without it. A bot may have more than one
login: the pings of ai-playbooks are posted by the separate bot account `ai-playbooks`, not by `l17-ai-playbooks` — list both
(28 role bots + `ai-playbooks` = 29).

Setup for a role `<role>` on the host:

```bash
sudo install -m 644 connection.env /etc/aia-bot/<role>/conf/connection.env     # from deploy/container/connection.env.example, filled in
sudo install -d /etc/aia-bot/<role>/conf/aimost                               # optional plain files: props-prefix, private-patterns, peer-bots, ...
sudo deploy/container/bin/aia-bot key <role> bot-token                        # typed hidden, written 600
sudo deploy/container/bin/aia-bot key <role> edge-secret
# secrets.conf: the lines of secrets.example.conf (bot-token, edge-secret agent optional); services.conf: the default has link and dispatch
# compose: AIA_BOT_CONNECTION=<name of the connection on the machine the role comes from>, so the cursor file name matches
```

**Settings shared by all roles.** Each role has its own copy of the connection, so a setting that is the same for everybody
(`CHANNEL_OWNERS`: which role gets a channel's untagged posts) would drift. Put it once into the host's
`/etc/aia-bot/_shared/connection.env`: its keys replace the same keys of every role's `conf/connection.env`. `SESSIONS` and
secret-like keys are skipped with a warning. It is applied at container start; for running roles:

```bash
deploy/container/bin/aia-bot shared-sync          # all running roles, or: shared-sync <role>
```

**The address book.** `/etc/aia-bot/_shared/remote/<receiver>.json` (`role-transfer.sh remote <role> --gate --host <host> --shared`)
is given to every role except the receiver; a file in the role's own `conf/aimost/remote/` wins. Keep an address there for
**every** role anybody may write to, on this host and elsewhere: without one ai-most puts the event into a local inbox that
nobody reads and reports success. A new sender's public key also goes to the gates (`authorized_keys`) of this host and of
the other machines.

`shared-sync` rewrites the live connection and the addresses and restarts only the `link` service; the session and `dispatch` keep running. A role made
before this needs the `_shared` volume line of `compose.example.yaml` in its `compose.yaml` and one container restart.

**Hooks.** `install-settings.sh` writes the hooks of both plugins into the managed settings (root-owned, 644), each
`${CLAUDE_PLUGIN_ROOT}` replaced by the plugin's directory in the image: the aia engine's (`/opt/aia/bin/aia-hook`: stop, session start,
budget, prompt, `rm` inside the home, Bash lint) and the bridge's (`/opt/aimost/bin/aimost-hook`: inbox, ask-guard, confirm-guard,
quote-guard, peer-guard, session-mode, units, gitlab). Managed hooks run in every permission mode, also with `allowManagedHooksOnly`
(allow-list mode), and the agent cannot unregister them (it can still change the data they read, see "What this means for the agent").
In allow-list mode the `rm-home` hook is left out: it answers "allow" for a plain `rm` in the home, past the command list. The session also loads the bridge's commands and skill with
`--plugin-dir /opt/aimost-plugin` (`/ai-most:inbox`, `/inbox`, `/ai-most:session-mode`, `/ai-most:remind`; a copy of the plugin without its
hooks and code, so no hook runs twice). The managed settings also carry `crossSessionInbound: accept`.
`aimost setup --check` inside the container still prints the plugin-not-installed line: the bridge's checks look for a plugin installed
by Claude Code under `~/.claude/plugins`, and here the plugin comes from the image. Take the other lines as they are.

**Alarm.** `dispatch` wakes the idle session like on a workstation, with no systemd needed: `claude agents --json` (run as the agent, in
its home) lists the tmux session by name (`-n <role>`, window `agents:<role>`, kind `interactive`, status `idle`); the dispatcher's
loopback courier sends it the inter-session message "N new in inbox - /inbox", which lands in the pane. `relaunch = "off"`: a closed session is not
resumed by the bridge, the supervisor restarts it. The loopback rule of the firewall is what the courier needs.
`tests/test_bridge_wake.sh` runs this with the real Claude Code binary and no model.

**Allow-list mode and the bridge.** The bridge's `/inbox` command calls `aimost`, so
`commands.allow` must let it through. The obvious line `aimost` becomes `Bash(aimost:*)`, which also opens `aimost inbox put-json` (write
an event of any weight into the inbox), `aimost wake`, `aimost setup` and `aimost remind`: the model could then wake itself, set reminders and
forge events. Prefer narrow lines: an entry may hold spaces and becomes `Bash(<entry>:*)`, so
```
aimost inbox unread
```
allows only that subcommand (what `/inbox` runs: `aimost inbox unread <role> --ack`); add one more narrow line for each other command your role
needs, checking it in a real session as for any rule. Add a wider line only knowingly.

**Network.** Outbound only; the bridge opens no port. REST and the websocket (`wss://<host>/api/v4/websocket`) go to the host and port of the
connection's `URL`, so `<chat host>` (443) in `allowlist.txt` is enough; the model goes through the provider's `PROXY` (its host in `allowlist.txt` is refused). The edge address
`EDGE_PUBLIC` is what the chat server uses to reach its edge and is not needed from the container. 

**No plan client.** The bridge needs no `plan` command or plan token: the image has neither, and the template does not enable the `plan`
plugin (`PLUGINS=plan`). A role that does not use `plan` needs nothing here.

**Events forwarded from another machine.** A role that now lives in a container still gets the events other sessions write into
"its" inbox on their machine. The sender forwards them (`docs/forwarding.md` of ai-most): on the sending machine
`~/.config/aimost/remote/<role>.json` names a command that runs the far side, for example

```json
{"cmd": ["ssh", "host-a", "docker", "exec", "-i", "aia-bot-alice", "/opt/aia-bot/run-as.sh", "agent", "--", "aimost", "inbox", "put-json", "alice"]}
```

and the far side is `aimost inbox put-json <role>` (one event as JSON on stdin) inside the container, as the agent; the dispatcher in the
container wakes the session as for any event. `docker exec` does not go through `run-as.sh`, so use it (it gives the agent's environment and
`AIMOST_STATE_DIR`) or `docker exec -u agent -i <container> aimost inbox put-json <role>`. `put-json` takes the event as it comes, its
weight included: whoever may run it can write an event of any weight into the inbox, so keep the ssh key of the sender to that one command.
No port is opened in the container; the sender reaches it over the host's own ssh.

**The ssh destination must work as written.** `--host` is passed to `ssh` as is, so it must be an alias the sender's ssh config
knows. Where there is none (a key and a config file of their own, a user other than the local one), write the config with the
whole command: `role-transfer.sh remote <role> --ssh "ssh -F <config> -l <user> <host>" --container aia-bot-<role>`, which
gives `{"cmd": ["ssh", "-o", "BatchMode=yes", "-F", "<config>", "-l", "<user>", "<host>", "docker", "exec", "-i", ...]}`
(or write that JSON by hand into `conf/aimost/remote/`).

The same works the other way for roles that stay on the workstation (`infra-2` and the like): put the config into
`conf/aimost/remote/<local-role>.json` on the container host; `install-bridge.sh` copies every `*.json` of
`conf/aimost/remote/` into `~/.config/aimost/remote/` at every start. `role-transfer.sh remote <role> --host <ssh
destination> [--container <name>] [--out FILE]` writes such a config: with `--container` the command is `ssh HOST docker exec
-i NAME /opt/aia-bot/run-as.sh agent -- aimost inbox put-json <role>` (workstation -> container), without it `ssh HOST aimost
inbox put-json <role>` (container -> workstation, the role runs there directly). In the second direction the container's
`~/.ssh` (the secret `ssh-key` and `conf/ssh/config`, the alias of the workstation) is the sender's key, and the
workstation's `authorized_keys` entry for it is limited to the one command. The forwarded event lands in the inbox as any
other; the dispatcher there wakes the session.

**Moving a role's state in.** `role-transfer.sh import` (see "Moving a role in and out") does this table together with the
home, memory and agent definition. By hand: stop the container, then copy into `/var/lib/aia-bot/<role>/state/` (the entrypoint runs `chown -R` to uid 1000 on the whole state
volume at every start, so files copied in as root are fixed too; keep the modes 600/700):

| From the old `~/.local/state/aimost/` | Why |
| ---- | --- |
| `link/<connection>.<role>.json` | the cursor: the new bridge continues from its `since` and loses no post of the switch window; without it `since` is "now" |
| `link/<connection>.owner.json` | the owner's login and id (otherwise looked up again) |
| `link/<connection>.{commands,delivered,loop-guard,unrouted}.json` | the command-post registry, delivered posts, the loop guard and unrouted posts (without them a post may be handled twice or a loop guard starts empty) |
| `reminders/<role>.json` | the role's reminders (without it they are gone) |
| `inbox/<role>.{jsonl,cursor,mode,mute,follow}` | the unread events and the session's inbox settings |
| `asks/<role>.jsonl`, `marks/<role>*` | the question registry and the turn marks |

The role's home (`context.md`, memory, agent definition `~/.claude/agents/<role>.md`) goes into the home volume. Two bridges must never run with
one token (every post would be delivered twice): turn the old one off first (`EXCLUDE=<role>` in its connection, remove the token from its `bots/`,
`aimost wake rm <role>`, restart its `link` and `dispatch`), then start the container.

**Rollback.** Stop the container (`systemctl stop aia-bot@<role>`), copy `link/<connection>.<role>.json`, the inbox and the registry back to the old
machine's state directory, put the token back, remove `EXCLUDE`, `aimost wake add <role> --adapter claude`, restart its `link` and `dispatch`
(the full list — home, memory, agent definition — is the checklist "Back (container -> workstation)" under "Moving a role
in and out").
Anything the container's session did is in its home volume; nothing in the image changes.

## Roles on one host talk to each other

Two roles in two containers on the same host reach each other's inbox over the host's own ssh, without the workstation.
Giving a container `docker exec` would be a root-equivalent right, so the host runs a gate: `bin/aia-put-gate`
(`install-host.sh` installs it to `/usr/local/bin`; `--dry-run` shows it). It is a forced command: it reads
`SSH_ORIGINAL_COMMAND`, accepts only `put-json <role>` (the role is `a-z`, `0-9`, `-`; the container `aia-bot-<role>` must be
running), and runs `docker exec -i aia-bot-<role> /opt/aia-bot/run-as.sh agent -- aimost inbox put-json <role>` with the stdin
passed through. Anything else exits 2 with one line.

1. A key per sender role (`ssh-keygen -t ed25519`, the private part is that role's secret `ssh-key`). In `~/.ssh/authorized_keys`
   of a host user who may run docker, one line per key:
   `restrict,command="/usr/local/bin/aia-put-gate" ssh-ed25519 AAAA... alice`.
2. The host as the containers see it (for example the docker bridge gateway, `172.17.0.1`; a compose network has its own) must be
   allowed from the container: add `<gateway>:22` to each sender's `allowlist.txt`, and the host to `conf/ssh/known_hosts`.
3. The configs. For every role on the host: `role-transfer.sh peers <host> alice bob carol` writes, for each of them, the config
   toward every other one into its `conf/aimost/remote/<other>.json` (`ssh -o BatchMode=yes <host> put-json <other>`; for one
   file: `role-transfer.sh remote bob --gate --host <host> [--user U] --out <file>`). `install-bridge.sh` copies them into
   `~/.config/aimost/remote/` at every start; restart the container to pick them up.

## Model provider

The role's model comes from a `claude-compat` provider launcher. `/etc/aia-bot/provider.conf` (mounted in `conf/`, see
`provider.conf.example`) or the container's `AIA_BOT_*` environment (the compose file maps the names); the environment wins.
`install-provider.sh` runs as the agent at every start and prepares the provider in the home volume; a missing secret or
setting stops the container instead of starting it without a model.

| `provider.conf` | compose env | Meaning |
| ---- | ---- | ---- |
| `PROVIDER` | `AIA_BOT_PROVIDER` | `deepseek` (the default): `claude-deepseek` + the secret `deepseek-key` as `DEEPSEEK_API_KEY`, as before. `claude`: the Claude subscription (OAuth). Another name (`go`, `minimax`, ...): that `claude-compat` provider with an API key |
| `PROXY` | `AIA_BOT_PROXY` | `http://host[:port]` (or `https://`): `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` of the session; its `host:port` joins the firewall's allowed set by itself, no allowlist line |
| `TZ` | `AIA_BOT_TZ` | the time zone of the session and of every service of the role (the bridge's reminders included) |
| `MODEL`, `SUBAGENT_MODEL` | `AIA_BOT_MODEL`, `AIA_BOT_SUBAGENT_MODEL` | the default model (`ANTHROPIC_MODEL`), the subagent model |
| `WINDOW` | `AIA_BOT_WINDOW` | the context window in tokens (`CLAUDE_CODE_MAX_CONTEXT_TOKENS`, the ceiling for the hooks too) |
| `BASE_URL` | `AIA_BOT_BASE_URL` | the endpoint of a provider other than deepseek/claude; MODEL is required with it too |

`CLAUDE_CODE_MAX_CONTEXT_TOKENS` of the compose environment still works: `run-as.sh` hands it to the launcher as
`<PROVIDER>_WINDOW`, and the launcher exports it for the session. `WINDOW` also sets it in the config object for `aia`.

**Claude subscription (`PROVIDER=claude`).** The role's own long-lived OAuth token from `claude setup-token` goes into the
secret file `claude-token` (`aia-bot key <role> claude-token`; `secrets.conf`: `claude-token agent`; `deepseek-key` is left
out). At start the token is written to `~/.config/providers/claude/token` (600) and `~/.config/ai-most-agents/config.json`
gets the object `{"preset": "claude", "oauth": true, "model": ..., "window": ..., "proxy": ..., "tz": ...}` and
`providers.claude = "claude-claude"`. The session starts as `claude-claude --agent <role> -n <role>`: the launcher keeps the
account's own Claude config dir `~/.config/providers/claude/claude` (prepared by `provider_dir.py`; the agent definition
`~/.claude/agents/<role>.md` is symlinked there and the work dir is trusted in its `.claude.json`), so transcripts and
project memory of this role live under `~/.config/providers/claude/claude/projects/`. Anthropic is not reachable directly
from some networks: set `PROXY` to the proxy of the host (a proxy on the VM host itself: its docker bridge address, or
`host.docker.internal` with `extra_hosts: ["host.docker.internal:host-gateway"]` in the compose file). The subscription is
shared with the other sessions of the account; its usage is the account's.

**Another API provider (`PROVIDER=go`, `minimax`, ...).** Its key goes into the secret file `<PROVIDER>-key` (e.g. `go-key`,
`aia-bot key <role> go-key`; `secrets.conf`: `go-key agent`); `BASE_URL` and `MODEL` are required; the launcher is
`claude-<PROVIDER>`. A family object of the workstation's `config.json` (`"go": {"base_url", "model", "window"}`) is spread
into `provider.conf` by `role-transfer.sh import`.

Example — a role on the Claude subscription:

```ini
# /etc/aia-bot/<role>/conf/provider.conf
PROVIDER=claude
PROXY=http://172.17.0.1:1110
TZ=Europe/Amsterdam
MODEL=opus[1m]
WINDOW=1000000
```
```text
# /etc/aia-bot/<role>/conf/secrets.conf
claude-token   agent
```
```bash
sudo deploy/container/bin/aia-bot key <role> claude-token    # the token of `claude setup-token`, typed hidden
```

What is installed: `~/.config/providers/<provider>/{token|key, proxy, tz}` (600), the config object in
`~/.config/ai-most-agents/config.json` (other keys of the file stay), `~/.local/bin/claude-<provider>` ->
`/opt/aia/bin/claude-compat` (on the agent's PATH). `aia` inside the session reads the same config object
(`aia session show`, `/self-restart`). Subscription limits are queried by the host's `aia limits`, not by the container; the
status line shows the model and the context fill only.

## Writable workspace and tools

By default the session starts in `~/work` (or the read-only tree of "Workspace layer"). A role that edits repositories gets
its own **writable clone** inside the home volume (`/home/agent/work/mp`): an ordinary git checkout — worktrees, branches,
commits and `git push` over ssh, as in the workstation workspace.

- `conf/mp.conf` (see `mp.conf.example`): `MP_GIT_URL` (the workspace repository, ssh URL), `MP_GIT_BASE` (base for nested
  repositories: `<base>/<name>.git`), `MP_REPOS` (nested repositories to clone inside, separated by spaces or commas: `ai-tools`, ...), `MP_DIR` (default
  `$HOME/work/mp`).
- `mp-clone.sh sync` (also on `PATH`; from the host: `deploy/container/bin/aia-bot mp <role>`) clones what is missing with
  the role's own key: existing checkouts are left alone (never cleaned, reset or pulled — a dirty tree and role files stay);
  a non-empty directory without `.git` is initialised and checked out without touching untracked files; a repository
  without commits (a first sync that failed at fetch, e.g. no ssh key yet) is finished on the next run: fetch and check out
  origin's default branch (else `main`). A repository with commits is never reset or cleaned. List in `MP_REPOS` only
  repositories the role's GitLab account can read (an unreadable one stops the sync). `AIA_BOT_MP_SYNC=1`
  in the compose environment (or the env file) runs it at container start; a failure does not stop the container.
- `mp-clone.sh pull` keeps the checkouts up to date; nothing runs it by itself, so give the role a timer:
  `mp-pull  every 30m  timeout=10m  /opt/aia-bot/mp-clone.sh pull`. It touches only a clean checkout on the default branch and only
  fast-forwards; a role's branch or changed files are left alone and named in the log.
- `conf/ssh/` (`config`, `known_hosts`, `config.d/*.conf`) is rebuilt into `~/.ssh/` at every start (dir 700, files 600/644);
  the secret `ssh-key` becomes `~/.ssh/id_ed25519` (600; a removed secret leaves no file). Name the git host and
  `IdentityFile ~/.ssh/id_ed25519` there; git runs with `GIT_TERMINAL_PROMPT=0`, a missing key or an unknown host fails at
  once. Add the git host to `allowlist.txt` (ssh is often a port other than 443: `gitlab.example.com:2222`).
- `conf/mp-workspace/hosts.conf` -> `~/.config/mp-workspace/hosts.conf` (600), the ssh map the workspace tools read. On a
  workstation it goes through a jump host; an empty file `conf/mp-workspace/drop-proxyjump` next to it removes the `ProxyJump`
  lines, for a container that reaches the hosts directly. It is rebuilt at every start: a copy put into the home by hand is lost.
- `~/p/mp` is a symlink to `~/work/mp` (made at start when `~/p/mp` does not exist), for scripts that expect the workspace there.
- `AIA_BOT_WORKDIR=/home/agent/work/mp` (compose env / `/etc/aia-bot/<role>/env`) starts the session in the clone;
  `AIA_HOME_PIN=/home/agent/work/mp/temp/<role>` pins the role's work home (where `context.md` lives).
- **Tools in the image**: `git`, `openssh-client`, `node` v24 (the engine of `plan`), `glab` 1.53.0 (the workstation's
  version; build arguments `NODE_VERSION`, `GLAB_VERSION`), `ai-plan` in `/opt/ai-plan` (`AI_PLAN_HOME`; the engine behind
  `ai-tools/bin/plan` in the workspace clone — the wrapper finds it by that variable) and the ai-most bridge (`aimost`,
  main at build time, `AIMOST_REF`/`AIMOST_COMMIT`).
- **Credentials of the tools** — each is an optional secret file, installed at start (a removed secret leaves no copy):
  - `glab-token` -> `GITLAB_TOKEN` of the session (the role's own GitLab token; the host in `GITLAB_HOST`, e.g.
    `https://gitlab.example.com`, compose env / env file); with both set, `~/.config/glab-cli/config.yml` (600) is
    rebuilt at every start (the host and the token), so `glab` is authenticated and does not default to gitlab.com;
  - `plan-env` -> `~/.config/aiplan/env` (600): `PLAN_URL`, `PLAN_TOKEN`, `PLAN_AGENT` for `ai-tools/bin/plan`;
  - `ssh-key` -> `~/.ssh/id_ed25519` (above);
  - `conf/gitconfig` -> `~/.gitconfig` (name and email of the role's commits). Without it the role gets the default bot
    identity `l17-<role>` / `l17-<role>@<mail domain>`: the domain is the `GITLAB_HOST` host name with a leading `gitlab.`
    dropped (`https://gitlab.example.com` -> `example.com`; `agents.local` when `GITLAB_HOST` is unset). It is written only
    into the keys `~/.gitconfig` does not have yet, so a hand-made config keeps its own name and sections (url rewrites
    and the like) and only gets the missing email.

## Moving a role in and out

A role that lived on a workstation (its own `aia` session, home in the workspace `temp/<role>`, agent memory, ai-most inbox,
reminders) moves into a container and back with one archive. `role-transfer.sh` runs on the host, not in the image.

**There (workstation -> container).** On the workstation, with the role's session stopped or idle:

```bash
deploy/container/role-transfer.sh export <role> --out <role>.tar.gz
```

It collects the work home (the pin of the role's recipe session, else `<cwd>/temp/<role>`), the agent definition
(`<agents dir>/<role>.md`, symlinks followed), the agent memory (`~/.claude/agent-memory/<role>`), the project memory of the
workspace (`projects/<cwd>/memory` of the launcher's Claude config dir), the ai-most state of the role and of its connection
(inbox, reminders, asks, marks, link cursor and the shared link files), and writes `meta/provider.json` from the recipe and
the workstation's config (provider, base URL, model, window, tiers — no secrets, no proxy).

On the container host, with the role's container stopped (`systemctl stop aia-bot@<role>`):

```bash
sudo deploy/container/role-transfer.sh import <role> --in <role>.tar.gz
```

It lays the home under `work/mp/temp/<role>` (`--workdir`, default `/home/agent/work/mp`), the agent definition and memory
into the home volume, the ai-most state into the state volume, writes the provider settings into `conf/provider.conf`
(merged: `PROXY`, `TZ` and other keys of the host stay) and `/etc/aia-bot/<role>/env`: `AIA_BOT_WORKDIR`, `AIA_HOME_PIN`,
`AIA_BOT_MP_SYNC=1` and `AIA_CONTEXT_TIERS` (the tiers of the recipe). Then put the model key in (`aia-bot key <role>
claude-token` / `deepseek-key` / `<provider>-key`), fill `PROXY` for the target network, the allowlist, `mp.conf`,
`conf/ssh/`, `connection.env`, and start the container.

**Checklist of a move.** Each line was a real failure of a move:

1. The config: `install-host.sh <role>`, then `aia-bot like <role> <a role that works>` copies `conf/`, `compose.yaml` and `env`
   (its own `SESSIONS` and home pin; never secrets). Check `provider.conf` and `timers.conf`: they are the other role's.
2. The secrets are this role's own: model key, `bot-token`, `ssh-key`, `glab-token`, `plan-env`. Compare the model key with the
   source by hash, and make sure the endpoint behind it knows the model name.
3. `import --keep-config`, so the prepared `provider.conf` and `env` are not overwritten. Look for private keys in the imported home.
4. The role's public ssh key is on the GitLab account it uses, and that account can read **every** repository of `MP_REPOS`:
   one it cannot read stops the clone. The key is also on every host the role works with: try one of each network.
5. `conf/mp-workspace/hosts.conf`, when the role uses the workspace's host tools.
6. Timers: lines in `timers.conf`, scripts in `conf/bin/`, then run each once by hand; disable them at the source.
7. The chat bot is off at the source (`EXCLUDE`), the session there is closed.
8. The forward of the role's inbox (`role-transfer.sh remote`) is replaced on **every** machine that writes to it; an old one
   keeps sending to the old place.
9. Send the role a message and **see its answer arrive in your inbox**. The role saying "delivered" is not a proof: without an
   address for you the answer stays in its container. Do the same for the roles it works with.
10. Paths of the source machine inside moved state (`grep -rl /home/<old user>` in the home volume): playbook and other tool state
   keeps absolute paths.
11. Nothing the role watches still runs on the old machine (`systemctl --user list-units`, transient units too).

**Home directory.** A home inside the workspace goes to `temp/<role>`; a home that was its own cwd (the session ran in
`temp/<role>`) also goes to `temp/<role>`, the session starts in the workspace root and the home pin points at
`<workdir>/temp/<role>`. Run `aia-bot mp <role>` (or start with `AIA_BOT_MP_SYNC=1`) to have the workspace clone; the clone
never removes files, so the order does not matter.

**Bridge.** Two bridges must never run with one token: switch the old bridge of the role off before the container starts
(`EXCLUDE=<role>` in its connection, remove its token, `aimost wake rm <role>`, restart its `link` and `dispatch`).

**Timers.** The role's PC timers move too, and are then disabled on the PC: `role-transfer.sh timers <role>` lists them (see "Timers").

**Back (container -> workstation), checklist.** The other half of the move; what goes wrong there is the state and the
addresses. Stop and disable the container on the host (`systemctl disable --now aia-bot@<role>`), then:

1. **The addresses first.** Take the role out of the host's address book: remove `/etc/aia-bot/_shared/remote/<role>.json`
   and any `conf/aimost/remote/<role>.json` in a role's conf that overrides it; a sender that still has the old address
   writes to a dead container and ai-most reports success. `aia-bot shared-sync` rewrites the live copies in the running
   containers; a container that is not restarted keeps its `~/.config/aimost/remote/` until the next start. On the
   workstation write the reverse address for every machine that sends to the role:
   `role-transfer.sh remote <role> --host <ssh destination> [--out FILE]` (the role runs there directly, no `--container`).
2. **Home, definition, memory, transcript.** From `/var/lib/aia-bot/<role>/home/`: `work/mp/temp/<role>` ->
   `<workspace>/temp/<role>`; `.claude/agents/<role>.md` -> `<agents dir>/`; `.claude/agent-memory/<role>` ->
   `~/.claude/agent-memory/`; the project memory `.claude/projects/<escaped workdir>/memory` (or of the provider's claude
   dir, `.config/providers/<provider>/claude/projects/<escaped workdir>/memory`) -> the workstation's project memory of its
   cwd; the conversation transcript `.claude/projects/<escaped workdir>/<session_id>.jsonl` (or of the provider's claude
   dir) -> `projects/<escaped workstation cwd>/<session_id>.jsonl` of the launcher's claude dir — same file name, so the
   recipe's `session_id` goes on where it stopped.
3. **State, merged, not overwritten.** Copy the state volume to the workstation (e.g. `.../vm-state/`) and run
   `role-transfer.sh merge <role> --from <copy> --into ~/.local/state/aimost`: inbox events and reminder entries the
   workstation lacks are added, duplicates by id stay out, the cursor and the inbox settings here stay (the appended
   events come as unread). A role that never lived on the workstation gets the whole volume instead (the table under
   "Moving a role's state in"). The open asks and the marks of the old machine are not carried.
4. **The recipe.** `~/.local/state/ai-most-agents/recipes/<role>.json`: `session_id` is the one of the transcript above;
   `cwd` is the workstation's workspace; `launcher` and `claude_dir` are the workstation's (`claude-<provider>`,
   `~/.config/providers/<provider>/claude`), the provider is in the workstation's config. If the role was moved in from
   another machine, the recipe has no `user_set` for `launcher` and `aia up` takes the role definition's `launch:` line
   instead — set it: `aia recipe set <role> launcher claude-<provider>` (and `aia launch show <role>` shows what would run).
5. **The bridge.** Put the token back into `~/.config/aimost/bots/<connection>/<role>`, remove `<role>` from the
   connection's `EXCLUDE`, restart `link` and `dispatch` (and remove the remote config of the role on the workstation:
   `~/.config/aimost/remote/<role>.json`). A bridge must never run twice with one token.
6. **Wake list and start.** `aimost wake add <role> --adapter claude` (or the entry's adapter), `aia up <role>`, check
   `aia restart ls`.
7. **See it work.** Send the role a message and get its answer in your inbox; a role that says "delivered" without an
   address for you leaves the answer in its own inbox.

**After any move — what the archive does not hold.**
- **The panel.** Remote agents appear as `name@node` from the `nodes` of the workstation config
  (`~/.config/ai-most-agents/config.json`): remove the nodes of a host that is gone. Categories: the Sessions page, or
  `POST /api/groups` with `{"order": [...], "assign": {role: group}, "rank": [...]}`.
- **Boot snapshot.** Where the workstation restores its windows after a reboot from a snapshot (e.g.
  `~/.local/state/boot-windows/latest.txt`), save it after the move, or the next boot will not raise the role.
- **Absolute paths.** Files of moved state may name the old machine's paths (`grep -rl /home/<old user>` in the home
  volume), playbook and other tool state kept them.
- **Timers and watchers.** Nothing the role watched may still run on the old machine (`systemctl --user list-units`,
  transient units too).

**Changing the harness of a role (Claude Code <-> Codex).** A conversation does not move between harnesses: the Codex role
starts a new one from its home and memory, the Claude transcript stays on disk but is not continued. Home, agent
definition, agent memory and the ai-most state (merged, as above) move as usual. Then:
- the wake-list entry for the new harness: `adapter = claude` for Claude Code; for Codex `adapter = codex`, args `-C <cwd>
  --dangerously-bypass-approvals-and-sandbox`, relaunch on (`aimost wake show <role>`);
- for a Claude role of a non-default provider — the recipe's `launcher` (step 4 above);
- Codex roles: `aia codex-hooks check` (the hooks are trusted by the TUI); the composer's submit key is Ctrl+Enter when the
  keymap is customised (Enter adds a newline) — send `\x1b[13;5u` to the pane, e.g. `tmux send-keys -l`;
- a closed Codex role cannot be woken before its first turn: the dispatcher has no session id for it (the first hook writes
  `~/.local/state/aimost/adapters/codex-sessions.json`). Open it with `aia up <role>` and send the first prompt; after that
  the inbox wakes it;

## Timers

A role's duties at a time (check something, put an event into its inbox) were systemd user timers on the owner's PC; with the PC
off nobody runs them. The container has no cron and no systemd, so the `timers` service of the layer (`timers.sh`, run by
`supervise.sh` as the agent, in `services.default.conf`) runs them from `/etc/aia-bot/<role>/conf/timers.conf`
(`timers.example.conf`; `install-host.sh` lays out the file with comments only). No file, or no valid line: the service exits 0
and sleeps (nothing restarts in a loop). Stopped by a signal (TERM, INT) it exits 128+N, so the supervisor starts it again.

Line: `name  schedule  [timeout=N]  command...` (`#` comments; the command goes through `bash -c` as the agent):

| Schedule | Meaning |
| ---- | ---- |
| `every <N>m` / `every <N>h` | the first run after the start plus a jitter of up to 60 s, then N after each start (like `OnUnitActiveSec`) |
| `at HH:MM[,HH:MM...] [TZ]` | every day on the wall clock; `TZ` is an IANA name such as `Europe/Moscow` (default: the container's zone) |
| `cron <min> <hour>` | the two fields only: `*`, `*/N`, `a`, `a-b`, `a-b/N`, comma lists, in the container's zone. `*:00/15` is `cron */15 *`, `00/2:00:30` is `cron 0 */2` (seconds are dropped) |

- One run per name at a time: when the previous run is still going at the next time, that time is skipped and logged.
- `timeout=` (seconds, or `30s`/`10m`/`2h`; default 30 minutes): the run's process group is killed.
- A bad line (unknown schedule, bad field, no command, duplicate name) is logged and skipped; the others still run.
- Missed runs are not made up, except `at`: if the container was down at today's time and starts within 6 hours after it, and the
  timer has not run since, it runs once at the start (logged as a catch-up).
- Output: `~/.local/state/aia-timers/<name>.log` (a file over 256 KB is rotated to `<name>.log.1`), the last run and its exit
  in `<name>.json` (`last_start`, `last_end`, `exit`, `timed_out`, `running`). The scheduler's own lines go to the container log.

**A role's own scripts** go to `/etc/aia-bot/<role>/conf/bin/` on the host (root-owned; `install-host.sh` makes them executable)
and are called as `/etc/aia-bot/bin/<script>`; the agent cannot change them. Bring what a script calls next to itself too.

**Moving a PC timer.** Put its line in the role's `timers.conf`, restart the container, then **disable the PC timer**
(`systemctl --user disable --now <name>.timer`): the same job on two machines runs twice. To find the candidates, on the PC:
`deploy/container/role-transfer.sh timers <role>` lists the user timers whose `ExecStart` mentions the role (schedule and
command); it only reads, the person decides. `OnCalendar` -> `at`/`cron`, `OnUnitActiveSec` -> `every`.

## Playbooks (aipb)

The image carries `aipb`, the CLI of the agreed-playbook plugin on the chat server (public repository
`lucard17/ai-playbooks`, pinned like ai-most: build arguments `AIPB_REF` / `AIPB_COMMIT`, a full sha, the build stops when the ref
points elsewhere). The sha must match the plugin package installed on the chat server — the CLI and the server's routes are one
version; bump both together. `/opt/aipb` is root-owned and read-only (`/opt/aipb/VERSION` says what was built); `/opt/aipb-plugin` is
the same checkout reduced to the skill `/playbook` (no hooks: the hook is only for the person's own terminal).

A role **opts in** with a file `conf/aipb.conf` that has the line `AIPB=1` (any other lines are comments for people). A role without
it is unchanged. At every start `install-bridge.sh` then:

- appends `PLUGINS=<the template's PLUGINS>,playbooks` to the written connection (the last `PLUGINS=` line wins in ai-most);
- links `~/.config/aimost/plugins/playbooks.py` to `/opt/aipb/contrib/aimost/playbooks.py` (the grant that asks the plugin's mandate
  route whether the run's go covers a command) and makes `~/.config/aimost/api-plugins` hold the line `ai-playbooks` (the plugin the
  bridge may call with `aimost api`);
- copies `conf/ai-playbooks/config.json` to `~/.config/ai-playbooks/config.json` (600, as the agent): the `playbook` keys `bot`,
  `channel` / `channels`, `owner` / `people` that `aipb` reads. No secrets in it; the bot's token is the bridge's own (`bot-token`).

`agent-session.sh` also loads `/opt/aipb-plugin` with `--plugin-dir` for such a role. Without the chat bridge (`conf/connection.env`)
`install-bridge.sh` does nothing, so opting in needs the bridge. Taking `AIPB=1` away removes the link and the `api-plugins` file the
start had made (an `api-plugins` the operator put in `conf/aimost/` with other lines stays).

State: `~/.local/state/ai-playbooks` is in the home volume, so it survives restarts. It holds the share markers (which playbook was
shared to which post). A role moved from another machine brings that directory along, or re-runs `aipb playbook share <name>`
for each playbook.

**No `aipb playbook watch`.** The plugin's clock (waiting, pings, reminders) runs on the chat server; a container does not run a
watcher and must not start one in a timer or a session.

## Workspace layer

A role often works inside a repository (scripts, rules, notes). The layer gives it that tree **read-only and root-owned** in
`/opt/workspace`: the role reads it and runs its scripts, and writes only in its volumes (the home with memory and state, a
scratch directory). Two ways to fill it:

1. **Baked into a derived image** (the tree is in your private repository): copy `workspace/Dockerfile.example` next to the tree and build
   `docker build -f Dockerfile.workspace --build-arg BASE_IMAGE=aia-bot:latest --build-arg WORKSPACE_SRC=tree -t my-role .`.
   It copies the tree, drops its `.git` (the tree is a snapshot; add `.git` to the `.dockerignore` of your context too), fails when a
   symlink of the tree leads outside it (`workspace-sync.sh --check-links`: `find -type l` and `readlink -f`), `chown`s it to root,
   removes every write bit, fails the build when the marker file (`WORKSPACE_MARKER`,
   default `CLAUDE.md`) is not in the tree root, and sets `WORKSPACE_DIR`, `WORKSPACE_MARKER` and `AIA_BOT_WORKDIR` (the start
   directory of the agent session). With a marker set, the entrypoint refuses to start when the marker is missing.
2. **Synced from git at start**: set `AIA_BOT_WORKSPACE_SYNC=1`, mount `workspace.conf` (see `workspace.example.conf`: https URL,
   pinned branch, marker, optional CA file for a private host), list the token as `git-token root` in `secrets.conf`, and give
   `/opt/workspace` a tmpfs or a volume (the root filesystem is read-only). `workspace-sync.sh` runs as root after the firewall and
   the secrets: shallow fetch of the pinned branch (git runs without hooks and fsmonitor), checkout, the same symlink check,
   `chown` root, no write bits; a failure stops the container. `git` is told `safe.directory` for `/opt/workspace` only.
   The token goes to git through `GIT_ASKPASS` only (not in the URL, argv or `.git/config`; a URL with `user:password@` is refused; the user name is `[A-Za-z0-9._-]+`), and the file is root-only: the agent
   cannot read it. The host of `WORKSPACE_GIT_URL` is added to the firewall's allowed set from this config (and refreshed with the
   rest), so it is not written in `allowlist.txt` and not in a script. The tree is fetched at start only: restart the container
   to take a new commit. Only https is accepted.
   **Known limit:** the git host stays in the firewall's allowed set for the whole life of the container, so the agent can reach it
   (it has no token, but it is one more open host). `WORKSPACE_FIREWALL_CLOSE_AFTER_SYNC=1` removes it right after the first sync
   (and keeps it out of the periodic refresh); then a restart of the container is the only way to sync again.

Symlinks: a link that leads outside the tree would turn the read-only tree into a door to other files, so both ways refuse a tree
with such a link. The check is made when the tree is built or synced, not later.

Not covered: the agent can still write wherever its volumes and `/tmp` allow, and everything the workspace scripts do with the
agent's rights (a script that writes outside the tree is the script's business). The tree is trusted code: a branch someone else can push to
is a way to run their commands as the role.

## Allow-list mode

`AIA_BOT_PERMISSIONS=allowlist` is `dontAsk` with a generated allow list: the entrypoint writes the managed settings (to the tmpfs
`/etc/claude-code`, root-owned, 644) from the file `/etc/aia-bot/commands.allow` (see `commands.allow.example`). One entry per line:

- `Read`, `Glob`, `Grep` allow that tool. `Edit`, `Write`, `NotebookEdit`, `MultiEdit`, bare `Bash` and other whole tools are refused
  (the role writes only in its volumes);
- `aipb` becomes `Bash(aipb:*)` (the command and its arguments);
- a path rule with a trailing `*` is used as written: `/opt/workspace/scripts/*` becomes `Bash(/opt/workspace/scripts/*)`. It must be an
  absolute path of the form `/opt/<name>/<something>/*`, with no spaces, no `..` and the `*` only at the end; `*`, `**`, `/opt/*` and
  `/opt/<name>/*` are refused;
- shells and interpreters (`bash`, `sh`, `env`, `python3`, `find`, `xargs` and similar) are refused: they run anything, the list would mean nothing;
- parentheses and control characters are refused.

Everything not listed is refused without a prompt; `WebFetch`, `WebSearch` and `Bash(*../*)` (a path that climbs out of the
listed directory) are denied. The launcher does not add the bypass flag. A missing or empty list, or any refused entry, stops the container.

The generated file also sets `allowManagedPermissionRulesOnly`, `allowManagedHooksOnly` and `allowManagedMcpServersOnly` to `true`, and
`permissions.disableBypassPermissionsMode` to `"disable"`. So only the managed rules and hooks count: the user settings in the agent's home,
and the `.claude/settings*.json` of the project or of the workspace tree cannot add rules, hooks or servers, and bypass mode cannot be entered.
At start the entrypoint also deletes `~/.claude/settings.json` and `settings.local.json` in the home volume (leftovers of a bypass run).
The example list is the role that rolls out by scripts: it reads the workspace, runs the scripts of one directory and `aipb`, nothing else.

Limits: the rules are matched by Claude Code on the command text, so keep the directory of scripts root-owned (the workspace
layer does that) and free of symlinks that leave it (the layer checks that too) and the scripts themselves careful about their arguments. The tests check the generated settings and that the
launcher runs without bypass; they do not run Claude Code's own rule matcher against the rules, so check a new rule in a
real session before relying on it. The firewall stays the limit on where data can go.

## Skills and the context window

The image carries the aia skills (`/self-compact`, `/pre-compact`, `/wake-up`, `/home`, `/self-restart`, `/session-config`) as a
plugin without hooks in `/opt/aia-plugin` (root-owned, not writable by the agent); the agent session loads it with `--plugin-dir`
next to the bridge's `/opt/aimost-plugin`. The hooks come from the managed settings only, once.

Claude Code knows the window of its own models. For a role on another model (DeepSeek and the like) set three optional variables in
the `environment:` of the compose file (see `compose.example.yaml`; unset or empty means "not set"). `WINDOW` of
`provider.conf` sets the window variable too (`<PROVIDER>_WINDOW`; see "Model provider"):

| Variable | Meaning | Example |
| ---- | ---- | ---- |
| `CLAUDE_CODE_MAX_CONTEXT_TOKENS` | the model's window in tokens: the percentages below and the context shown by `aia` count against it | `200000` |
| `AIA_CONTEXT_TIERS` | three numbers, percent of the window: advice (the `aia-hook budget` hook suggests `/self-compact`), requirement (it demands it), automatic compaction | `"50 70 80"` |
| `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` | the percent at which Claude Code compacts by itself | `80` |

The skills work as on a workstation: `/self-compact` files a request, and after the turn the Stop hook types `/compact ...` and then the
wake-up into the role's own tmux pane (the socket in the run volume; `run-as.sh` passes `TMUX` and `TMUX_PANE` for that);
`/self-restart` stops and resumes the same conversation in the same pane. For that the pane runs `bash -c 'claude-deepseek ...; exec bash'`:
a shell stays after claude exits, and the return command is typed into it. A pane that has had no claude process for
`AIA_BOT_PANE_GRACE` seconds (default 90; also passed to the service) counts as exited and the supervisor starts the session again.
A restart of the container (or of the session) goes on with the role's last conversation in its start directory; a conversation
that does not come up is left and a new one starts; `AIA_BOT_RESUME=0` in the role's `env` - always a new one. `AIA_BOT_AGENT=<name>` there - the role runs on a definition with another name
(two workers of one definition). Pin the work home
in the home volume (`aia home set ~/homes/<role>`): the default `<repo>/.work/` needs a git tree the role can write to, which the read-only
workspace is not.

They reach the `claude` process and its hooks because `run-as.sh` starts the session in a clean environment and passes these
three names through (like the provider variables); other names need `pass-env`.

## Update Claude Code

Pin it in the image: `CLAUDE_CODE_VERSION=<x.y.z> deploy/container/bin/aia-bot build`, then `sudo systemctl restart aia-bot@<role>`.
Auto-update is off in the managed settings, so a container never changes its own binary.

## Tests

```bash
deploy/container/tests/run.sh      # builds the image once, runs every test_*.sh, removes the image
```

Needs Docker; skips with a message when it is missing. Needs no real token and no internet at run time (the image build needs
the internet once for the Claude installer). Containers, the test network and the image are removed at the end.
