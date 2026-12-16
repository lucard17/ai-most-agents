# Run one agent role in a container

One Docker container per role (and project): Claude Code on the DeepSeek provider with the role's own token, an outbound
firewall that lets only the role's allowlist through, secrets by owner, and a tmux session on a socket in a volume, so the
tools on the host (`aia`, the Workbench panel, a plain `tmux attach`) can see and drive it.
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

`aia-bot` subcommands: `build`, `up`, `down`, `logs`, `attach`, `status`, `key <role> [secret-file]` (the file is `deepseek-key` by default; `up`/`down` are for hand use without systemd).

## Layout

On the host, per role `<role>`:

| Path | What |
| ---- | ---- |
| `/etc/aia-bot/<role>/compose.yaml` | the compose file (from `compose.example.yaml`) |
| `/etc/aia-bot/<role>/conf/` | mounted at `/etc/aia-bot` read-only: `allowlist.txt`, `secrets.conf`, `services.conf`, `pass-env`, and for the chat bridge `connection.env` and `aimost/` |
| `/etc/aia-bot/<role>/secrets/` | mounted at `/run/secrets` read-only: `deepseek-key`, and for the chat bridge `bot-token`, `edge-secret` (mode 600, root) |
| `/var/lib/aia-bot/<role>/home` | the agent's home: Claude transcripts and config, work home, memory, `work/` |
| `/var/lib/aia-bot/<role>/run` | `tmux.sock`, the way in for the host |
| `/var/lib/aia-bot/<role>/state` | mounted at `/var/lib/aimost` (`AIMOST_STATE_DIR`): the chat bridge's state, see below |

Config files:

- `allowlist.txt`: one `host[:port]` per line, `#` comments, port 443 by default.
- `secrets.conf`: `<file> <owner> [optional]`; a missing required file stops the container.
- `services.conf`: `name[?secret-file] user command`. Default: `agent`, the tmux session `agents` with one window named after the
  role running `claude-deepseek --agent <role> -n <role>`, restarted by the supervisor when it exits (pause 1 s doubling to 60 s).
  The services `link` and `dispatch` of the chat bridge (ai-most is in the image) start only when `/run/aia-secrets/bot-token` exists;
  both run as the agent. See "Chat bridge in the container".
- `commands.allow` (allow-list mode) and `workspace.conf` (workspace from git): see the two sections below.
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
| guard and prefix files | `conf/aimost/*`: `props-prefix`, `private-patterns`, `confirm-patterns`, `confirm-deny`, `peer-writable` -> `~/.config/aimost/` | you | the bridge and its hooks |
| the wake registry | `~/.config/aimost/wake.list`: the role, adapter `claude`, `relaunch = "off"` (`AIA_BOT_WAKE_RELAUNCH`) | the start | `dispatch` |
| inbox, marks, cursors, questions | `/var/lib/aimost` = `/var/lib/aia-bot/<role>/state` on the host | the bridge | the bridge, the session's hooks |

`~/.config/aimost` is in the home volume and is rewritten at every start (`connections/` and `bots/` are wiped first and rebuilt from the secret files, so a secret you took away leaves no copy in the volume);
`install-bridge.sh` never touches the state volume, it only makes the `inbox`, `marks` and `link` directories there (a hook stays
silent where they are missing). The connection name (`AIA_BOT_CONNECTION`, default `main`) names the cursor file.
`connection.env.example` shows the keys; it carries neutral values, and writes comments on lines of their own (ai-most does not cut a
trailing comment off a value). The template must name this role in `SESSIONS` (the start fails otherwise); `SESSIONS_CWD`, `RELAY`,
`BOT_SHARED`, `THREAD_ROUTE` and `HOOK_URL` do not belong in it.

Setup for a role `<role>` on the host:

```bash
sudo install -m 644 connection.env /etc/aia-bot/<role>/conf/connection.env     # from deploy/container/connection.env.example, filled in
sudo install -d /etc/aia-bot/<role>/conf/aimost                               # optional plain files: props-prefix, private-patterns, ...
sudo deploy/container/bin/aia-bot key <role> bot-token                        # typed hidden, written 600
sudo deploy/container/bin/aia-bot key <role> edge-secret
# secrets.conf: the lines of secrets.example.conf (bot-token, edge-secret agent optional); services.conf: the default has link and dispatch
# compose: AIA_BOT_CONNECTION=<name of the connection on the machine the role comes from>, so the cursor file name matches
```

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
connection's `URL`, so `<chat host>` (443) in `allowlist.txt` is enough, plus the model's host (`api.deepseek.com`). The edge address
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

**Moving a role's state in.** Stop the container, then copy into `/var/lib/aia-bot/<role>/state/` (the entrypoint runs `chown -R` to uid 1000 on the whole state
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
machine's state directory, put the token back, remove `EXCLUDE`, `aimost wake add <role> --adapter claude`, restart its `link` and `dispatch`.
Anything the container's session did is in its home volume; nothing in the image changes.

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
the `environment:` of the compose file (see `compose.example.yaml`; unset or empty means "not set"):

| Variable | Meaning | Example |
| ---- | ---- | ---- |
| `CLAUDE_CODE_MAX_CONTEXT_TOKENS` | the model's window in tokens: the percentages below and the context shown by `aia` count against it | `200000` |
| `AIA_CONTEXT_TIERS` | three numbers, percent of the window: advice (the `aia-hook budget` hook suggests `/self-compact`), requirement (it demands it), automatic compaction | `"50 70 80"` |
| `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` | the percent at which Claude Code compacts by itself | `80` |

The skills work as on a workstation: `/self-compact` files a request, and after the turn the Stop hook types `/compact ...` and then the
wake-up into the role's own tmux pane (the socket in the run volume; `run-as.sh` passes `TMUX` and `TMUX_PANE` for that);
`/self-restart` stops and resumes the same conversation in the same pane. For that the pane runs `bash -c 'claude-deepseek ...; exec bash'`:
a shell stays after claude exits, and the return command is typed into it. A pane that has had no claude process for
`AIA_BOT_PANE_GRACE` seconds (default 90; also passed to the service) counts as exited and the supervisor starts a new session. Pin the work home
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
