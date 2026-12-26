#!/usr/bin/env bash
# Move a role between a workstation and a container host (deploy/container), and set up the forwarding of its inbox.
#   role-transfer.sh export <role> --out <file.tar.gz> [options]     on the workstation, where the role lives now
#   role-transfer.sh import <role> --in <file.tar.gz> [options]      on the container host, as root, with the role's container stopped
#   role-transfer.sh remote <role> --host <host>|--ssh "<ssh command>" [--container <name>] [--out FILE]   on the machine that sends events for the role
#   role-transfer.sh remote <role> --gate --host <host> [--user U] [--out FILE]   roles on ONE host: the gate script does the docker exec
#   role-transfer.sh peers <host> <role> <role>...                    write the --gate configs between all these roles into their conf/aimost/remote/
#   role-transfer.sh timers <role> [--units-dir DIR]                 on the workstation: list its systemd user timers that run the role's scripts
#
# export collects into one tar.gz:
#   meta/role.json, meta/provider.json, meta/recipe.json   what was read: the work home, the cwd, the launcher, the provider settings
#   home/...           the work home (temp/<role>: context.md, notes)
#   agents/<role>.md   the role definition (claude --agent <role>; a symlink is followed)
#   memory/agent-memory/...   the role's agent memory (~/.claude/agent-memory/<role>)
#   memory/project/...        the Claude Code project memory of the workspace (projects/<cwd>/memory of the launcher's config dir)
#   aimost/...         the role's ai-most state: inbox, reminders, asks, marks, link cursor (and the connection's link files)
# export options:
#   --home DIR        the work home (default: the pin of the role's recipe session, else <cwd>/temp/<role>)
#   --claude-dir DIR  Claude config dir (default ~/.claude)
#   --agents-dir DIR  where <role>.md lives (default <claude-dir>/agents)
#   --state-dir DIR   ai-most state dir (default ~/.local/state/aimost)
#   --ai-dir DIR      aia state dir (default ~/.local/state/ai-most-agents): recipes, pins
#   --config FILE     aia config (default ~/.config/ai-most-agents/config.json): provider objects for meta/provider.json
#   --connection N    ai-most connection (default: ~/.config/aimost/default, else main)
#
# import writes into the role's container layout:
#   <home-root>/<role>/home/<workdir-under-home>/<home-rel>   the work home (e.g. home/work/mp/temp/<role>)
#   <home-root>/<role>/home/.claude/agents/<role>.md          the role definition
#   <home-root>/<role>/home/.claude/agent-memory/<role>/      agent memory
#   <home-root>/<role>/home/.claude/projects/<cwd>/memory/    project memory for the default claude dir, and the same under
#                                                             .config/providers/<provider>/claude/ for a Claude subscription provider
#   <home-root>/<role>/state/                                 ai-most state (inbox, reminders, asks, marks, link)
#   <etc-root>/<role>/conf/provider.conf                      PROVIDER, MODEL, SUBAGENT_MODEL, WINDOW, BASE_URL (PROXY/TZ kept)
#   <etc-root>/<role>/env                                     AIA_BOT_WORKDIR, AIA_HOME_PIN, AIA_BOT_MP_SYNC=1, AIA_CONTEXT_TIERS
# import options:
#   --home-root DIR   default /var/lib/aia-bot     (<DIR>/<role>/{home,state})
#   --etc-root DIR    default /etc/aia-bot         (<DIR>/<role>/{conf,env})
#   --workdir PATH    the container work directory (default /home/agent/work/mp; must be under /home/agent/)
#   --home-rel PATH   where the home goes under the work directory (default from meta/role.json: temp/<role>)
#   --keep-config     leave an existing conf/provider.conf and env as they are (the host's config is already prepared, e.g. by
#                     `aia-bot like`); a missing one is still written
# The model key itself is not in the tar: put it with `aia-bot key <role> <secret-file>` (claude-token, go-key, deepseek-key);
# the proxy of the target network (PROXY=) and the allowlist are the container host's own.
#
# remote writes the ai-most forwarding config of a role (the file ~/.config/aimost/remote/<role>.json of the sender's machine,
# docs/forwarding.md of ai-most): every write into the role's inbox on that machine is sent to the far side.
#   --host HOST       ssh destination that runs the role (an ~/.ssh/config alias works); BatchMode=yes, no password prompt
#   --ssh "CMD"       instead of --host: the whole ssh command prefix as it works from a shell, no alias needed, e.g.
#                     --ssh "ssh -F /path/ssh_config -l deploy 203.0.113.5"; the far side is appended to it
#   --gate            roles of ONE container host: the config is `ssh [-l U] HOST put-json <role>`; the host's authorized_keys line is
#                     restrict,command="/usr/local/bin/aia-put-gate" (bin/aia-put-gate, installed by install-host.sh), which accepts only that
#   --user U          with --gate: the ssh user on the host
#   --container NAME  the role's container on that host:
#                     ssh HOST docker exec -i NAME /opt/aia-bot/run-as.sh agent -- aimost inbox put-json <role>
#                     without --container: the role runs on HOST directly (ssh HOST aimost inbox put-json <role>)
#   --out FILE        default ${XDG_CONFIG_HOME:-~/.config}/aimost/remote/<role>.json (a container's file goes to
#                     <etc-root>/<role>/conf/aimost/remote/<local-role>.json on its host)
set -euo pipefail
die() { echo "role-transfer: $*" >&2; exit 1; }
usage() { sed -n '2,57p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }
py() { python3 -I "$@"; }

cmd=${1:-}; [ -n "$cmd" ] || usage; shift
case "$cmd" in export|import|remote|peers|timers) ;; -h|--help|help) usage ;; *) die "unknown command '$cmd' (export | import | remote | peers | timers)" ;; esac
role=${1:-}; [ -n "$role" ] || usage; shift
case "$role" in *[!A-Za-z0-9._-]*) die "bad role name '$role'" ;; esac

out= in= home= claude_dir= agents_dir= state_dir= ai_dir= config= connection=
home_root=/var/lib/aia-bot etc_root=/etc/aia-bot workdir=/home/agent/work/mp home_rel=
host= ssh_cmd= container= force=0 units_dir= keep_config=0 gate=0 ssh_user= peers=()
while [ $# -gt 0 ]; do
  case "$1" in
    --out) out=${2:-}; shift 2 ;;
    --in) in=${2:-}; shift 2 ;;
    --keep-config) keep_config=1; shift ;;
    --home) home=${2:-}; shift 2 ;;
    --claude-dir) claude_dir=${2:-}; shift 2 ;;
    --agents-dir) agents_dir=${2:-}; shift 2 ;;
    --state-dir) state_dir=${2:-}; shift 2 ;;
    --ai-dir) ai_dir=${2:-}; shift 2 ;;
    --config) config=${2:-}; shift 2 ;;
    --connection) connection=${2:-}; shift 2 ;;
    --home-root) home_root=${2:-}; shift 2 ;;
    --etc-root) etc_root=${2:-}; shift 2 ;;
    --workdir) workdir=${2:-}; shift 2 ;;
    --home-rel) home_rel=${2:-}; shift 2 ;;
    --host) host=${2:-}; shift 2 ;;
    --ssh) ssh_cmd=${2:-}; shift 2 ;;
    --gate) gate=1; shift ;;
    --user) ssh_user=${2:-}; shift 2 ;;
    --container) container=${2:-}; shift 2 ;;
    --units-dir) units_dir=${2:-}; shift 2 ;;
    --force) force=1; shift ;;
    -h|--help) usage ;;
    [!-]*) [ "$cmd" = peers ] || die "unexpected argument '$1'"; peers+=("$1"); shift ;;
    *) die "unknown option '$1'" ;;
  esac
done

# remote_json OUT ROLE: the forwarding config that puts events into ROLE's inbox on the far side
remote_json() {
  mkdir -p "$(dirname "$1")"
  py - "$1" "$host" "$2" "$container" "$ssh_cmd" "$gate" "$ssh_user" <<'PY'
import json, shlex, sys
out, host, role, container, ssh_cmd, gate, user = sys.argv[1:8]
if ssh_cmd:
    cmd = shlex.split(ssh_cmd)
    if len(cmd) < 2 or cmd[0] != "ssh":
        sys.exit("role-transfer: --ssh must be a command starting with ssh and naming a host")
    if "BatchMode=yes" not in ssh_cmd:
        cmd[1:1] = ["-o", "BatchMode=yes"]
else:
    cmd = ["ssh", "-o", "BatchMode=yes"] + (["-l", user] if user else []) + [host]
if gate == "1":
    cmd += ["put-json", role]   # the forced command on the host (bin/aia-put-gate) adds the docker exec itself
elif container:
    cmd += ["docker", "exec", "-i", container, "/opt/aia-bot/run-as.sh", "agent", "--", "aimost", "inbox", "put-json", role]
else:
    cmd += ["aimost", "inbox", "put-json", role]
with open(out, "w", encoding="utf-8") as f:
    json.dump({"cmd": cmd, "timeout_s": 25, "attempts": 2}, f, ensure_ascii=False)
    f.write("\n")
PY
  chmod 644 "$1" 2>/dev/null || true   # no secrets in it; a file in conf/ is read by the agent inside the container
}

# the file name Claude Code gives a cwd under projects/: every character that is not a letter or a digit becomes '-'
escpath() { printf '%s' "$1" | sed 's/[^A-Za-z0-9-]/-/g'; }

case "$cmd" in
export)
  [ -n "$out" ] || die "export needs --out <file.tar.gz>"
  claude_dir=${claude_dir:-$HOME/.claude}
  agents_dir=${agents_dir:-$claude_dir/agents}
  state_dir=${state_dir:-${XDG_STATE_HOME:-$HOME/.local/state}/aimost}
  ai_dir=${ai_dir:-${XDG_STATE_HOME:-$HOME/.local/state}/ai-most-agents}
  config=${config:-${XDG_CONFIG_HOME:-$HOME/.config}/ai-most-agents/config.json}
  if [ -z "$connection" ]; then
    connection=$(cat "${XDG_CONFIG_HOME:-$HOME/.config}/aimost/default" 2>/dev/null | tr -d '[:space:]') || true
    connection=${connection:-main}
  fi
  case "$connection" in *[!A-Za-z0-9_-]*) die "bad connection name '$connection'" ;; esac
  recipe="$ai_dir/recipes/$role.json"
  stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
  mkdir -p "$stage/meta" "$stage/home" "$stage/agents" "$stage/memory" "$stage/aimost"

  # the recipe: cwd, session id, launcher, claude dir, settings
  if [ -r "$recipe" ]; then
    mapfile -t R < <(py - "$recipe" <<'PY'
import json, sys
try:
    r = json.load(open(sys.argv[1], encoding="utf-8"))
except (OSError, ValueError):
    r = {}
s = r.get("settings") if isinstance(r.get("settings"), dict) else {}
print(r.get("cwd") or "")
print(r.get("session_id") or "")
print(r.get("launcher") or "")
print(r.get("claude_dir") or "")
print(json.dumps(s))
PY
    )
  else
    R=("" "" "" "" "{}")
  fi
  r_cwd=${R[0]:-}; r_sid=${R[1]:-}; r_launcher=${R[2]:-}; r_cdir=${R[3]:-}; r_settings=${R[4]:-}
  [ -n "$r_cwd" ] || r_cwd=$PWD
  cwd=$(cd "$r_cwd" 2>/dev/null && pwd || printf '%s' "$r_cwd")
  # the work home: the option, else the pin of the recipe's session, else <cwd>/temp/<role>
  if [ -z "$home" ] && [ -n "$r_sid" ] && [ -r "$ai_dir/pins/$r_sid" ]; then
    home=$(head -1 "$ai_dir/pins/$r_sid" | tr -d '\r')
  fi
  [ -n "$home" ] || home="$cwd/temp/$role"
  [ -d "$home" ] || die "work home $home does not exist (pass --home DIR)"
  home=$(cd "$home" && pwd)
  # is the home inside the workspace directory?  home_rel: the path relative to the workspace, or temp/<role>
  home_rel="temp/$role"; home_was_cwd=false; home_outside=false
  case "$home" in
    "$cwd") home_was_cwd=true ;;
    "$cwd"/*) rel=${home#"$cwd"/}; [ -n "$rel" ] && home_rel=$rel ;;
    *) home_outside=true ;;
  esac
  cp -a "$home/." "$stage/home/"

  # the role definition (a symlink is followed: the tar keeps a plain file)
  if [ -e "$agents_dir/$role.md" ]; then cp -L "$agents_dir/$role.md" "$stage/agents/$role.md"
  else echo "role-transfer: warning: no role definition $agents_dir/$role.md" >&2; fi

  # memory: the role's agent memory and the project memory of the workspace in the launcher's own claude config dir
  if [ -d "$claude_dir/agent-memory/$role" ]; then cp -a "$claude_dir/agent-memory/$role" "$stage/memory/agent-memory"; fi
  pcdir=$claude_dir
  if [ -n "$r_cdir" ] && [ -d "$r_cdir/projects" ]; then pcdir=$r_cdir; fi
  proj=$(escpath "$cwd")
  src=("$pcdir/projects/$proj/memory" "$claude_dir/projects/$proj/memory")
  for m in "${src[@]}"; do
    if [ -d "$m" ]; then cp -a "$m/." "$stage/memory/project/"; break; fi
  done
  mkdir -p "$stage/memory/project" "$stage/memory/agent-memory"

  # ai-most state of the role (and of its connection): inbox, reminders, asks, marks, link cursor + the shared link files
  A() { local rel=$1; [ -e "$state_dir/$rel" ] || return 0; mkdir -p "$stage/aimost/$(dirname "$rel")"; cp -a "$state_dir/$rel" "$stage/aimost/$rel"; }
  for f in "$state_dir"/inbox/"$role".*; do [ -e "$f" ] || continue; case "$f" in *.lock) continue ;; esac; A "inbox/$(basename "$f")"; done
  for f in "$state_dir"/reminders/"$role".*; do [ -e "$f" ] || continue; A "reminders/$(basename "$f")"; done
  for f in "$state_dir"/asks/"$role".*; do [ -e "$f" ] || continue; A "asks/$(basename "$f")"; done
  for f in "$state_dir"/marks/"$role" "$state_dir"/marks/"$role".*; do [ -e "$f" ] || continue; A "marks/$(basename "$f")"; done
  A "link/$connection.$role.json"
  A "link/$connection.owner.json"
  for f in commands delivered loop-guard unrouted; do A "link/$connection.$f.json"; done

  # the metadata: what was read, and the provider settings for the container's provider.conf
  py - "$stage" "$role" "$home" "$cwd" "$home_rel" "$home_was_cwd" "$home_outside" "$connection" "$r_launcher" "$r_cdir" "$r_settings" "$config" "$recipe" <<'PY'
import datetime, json, os, shutil, sys
(stage, role, home, cwd, home_rel, was_cwd, outside, conn, launcher, r_cdir, settings_raw,
 config_path, recipe) = sys.argv[1:14]
settings = {}
try:
    s = json.loads(settings_raw)
    if isinstance(s, dict):
        settings = s
except ValueError:
    pass
cfg = {}
try:
    with open(config_path, encoding="utf-8") as f:
        c = json.load(f)
    if isinstance(c, dict):
        cfg = c
except (OSError, ValueError):
    pass

def object_of(name):
    """The config object of a claude-compat provider, family preset merged (bin/claude-compat / providers.provider_object)."""
    raw = cfg.get(name) if isinstance(cfg.get(name), dict) else {}
    fam = raw.get("preset") if isinstance(raw.get("preset"), str) and raw.get("preset") else name
    out = {}
    if fam != name and isinstance(cfg.get(fam), dict):
        out.update(cfg[fam])
    out.update(raw)
    return out

l = os.path.basename(launcher or "")
prov = {"launcher": l}
if not l:
    o = {}          # no recipe: the provider is unknown; the target's provider.conf is left as it is
elif l == "claude-deepseek":
    o = object_of("deepseek")
    prov["provider"] = "deepseek"
elif l.startswith("claude-") and l != "claude":
    name = l[len("claude-"):]
    o = object_of(name)
    oauth = bool(o.get("oauth"))
    prov["provider"] = name if (not oauth or name.startswith("claude")) else "claude"   # an OAuth account keeps its name (claude-ams2): its folder, config dir and token
    if not oauth and isinstance(o.get("base_url"), str):
        prov["base_url"] = o["base_url"]
else:
    o = {}
    prov["provider"] = "claude"
for k_src, k_dst in (("model", "model"), ("subagent_model", "subagent_model"), ("window", "window")):
    v = settings.get(k_src)
    if v in (None, ""):
        v = o.get(k_src)
    if v not in (None, ""):
        prov[k_dst] = v
if settings.get("tiers"):
    prov["tiers"] = " ".join(str(x) for x in settings["tiers"]) if isinstance(settings["tiers"], (list, tuple)) else str(settings["tiers"])

meta = {
    "role": role, "created": datetime.datetime.now().isoformat(timespec="seconds"), "connection": conn,
    "home": home, "home_rel": home_rel, "home_was_cwd": was_cwd == "true", "home_outside_workspace": outside == "true",
    "cwd": cwd, "recipe": os.path.basename(recipe) if os.path.exists(recipe) else None,
}
with open(os.path.join(stage, "meta", "role.json"), "w", encoding="utf-8") as f:
    json.dump(meta, f, indent=2, ensure_ascii=False); f.write("\n")
with open(os.path.join(stage, "meta", "provider.json"), "w", encoding="utf-8") as f:
    json.dump(prov, f, indent=2, ensure_ascii=False); f.write("\n")
if os.path.exists(recipe):
    shutil.copyfile(recipe, os.path.join(stage, "meta", "recipe.json"))
PY

  mkdir -p "$(dirname "$out")"
  tar -czf "$out" -C "$stage" .
  echo "role-transfer: $role exported to $out (home $home_rel, provider $(py -c 'import json,sys; print(json.load(open(sys.argv[1]))["provider"])' "$stage/meta/provider.json"))" >&2
  ;;

import)
  [ -n "$in" ] || die "import needs --in <file.tar.gz>"
  [ -r "$in" ] || die "no such archive: $in"
  case "$workdir" in /home/agent/?*) ;; *) die "--workdir must be under /home/agent/ (the container's home), got '$workdir'" ;; esac
  workrel=${workdir#/home/agent/}
  stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
  bad=$(tar -tzf "$in" | grep -E '(^/|(^|/)\.\.(/|$))' | head -3 || true)
  [ -z "$bad" ] || die "unsafe paths in the archive: $bad"
  tar -xzf "$in" -C "$stage"
  [ -f "$stage/meta/role.json" ] || die "the archive has no meta/role.json (made by role-transfer.sh export?)"
  mapfile -t M < <(py - "$stage/meta/role.json" "$stage/meta/provider.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
try:
    p = json.load(open(sys.argv[2], encoding="utf-8"))
except (OSError, ValueError):
    p = {}
print(m.get("role") or "")
print(m.get("home_rel") or "")
print(json.dumps(p))
PY
  )
  m_role=${M[0]:-}; m_home_rel=${M[1]:-}; m_prov=${M[2]:-}
  [ "$m_role" = "$role" ] || die "the archive is of role '$m_role', not '$role'"
  [ -n "$home_rel" ] || home_rel=$m_home_rel
  [ -n "$home_rel" ] || home_rel="temp/$role"
  case "$home_rel" in /*|*..*) die "bad home path '$home_rel'" ;; esac

  hvol="$home_root/$role/home"; svol="$home_root/$role/state"; cdir="$etc_root/$role/conf"
  mkdir -p "$hvol/.claude/agents" "$hvol/.claude/projects" "$svol" "$cdir"
  # the work home under the work directory (the writable mp clone lives in the same home volume)
  dst="$hvol/$workrel/$home_rel"; mkdir -p "$dst"
  if [ -n "$(ls -A "$stage/home" 2>/dev/null)" ]; then cp -a "$stage/home/." "$dst/"; fi
  # the role definition
  [ ! -f "$stage/agents/$role.md" ] || cp "$stage/agents/$role.md" "$hvol/.claude/agents/$role.md"
  # memory: agent memory (one place; the provider's claude dir symlinks to it) and the project memory of the work directory
  if [ -d "$stage/memory/agent-memory" ]; then
    mkdir -p "$hvol/.claude/agent-memory/$role"; cp -a "$stage/memory/agent-memory/." "$hvol/.claude/agent-memory/$role/"
  fi
  proj=$(escpath "$workdir")
  if [ -d "$stage/memory/project" ] && [ -n "$(ls -A "$stage/memory/project" 2>/dev/null)" ]; then
    pname=$(printf '%s' "$m_prov" | jq -r '.provider // empty' 2>/dev/null); case "$pname" in claude|claude-*) ;; *) pname=claude ;; esac
    for cd in "$hvol/.claude" "$hvol/.config/providers/$pname/claude"; do
      mkdir -p "$cd/projects/$proj/memory"; cp -a "$stage/memory/project/." "$cd/projects/$proj/memory/"
    done
  fi
  # ai-most state
  if [ -d "$stage/aimost" ]; then cp -a "$stage/aimost/." "$svol/"; fi

  # provider.conf: the keys from the provider metadata; PROXY, TZ and other lines already there stay
  if [ "$keep_config" = 1 ] && [ -s "$cdir/provider.conf" ]; then echo "role-transfer: $cdir/provider.conf kept" >&2; else
  py - "$cdir/provider.conf" "$force" "$m_prov" <<'PY'
import json, os, sys
path, force, raw = sys.argv[1], sys.argv[2] == "1", sys.argv[3]
p = json.loads(raw or "{}")
want = {}
if p.get("provider"):
    want["PROVIDER"] = str(p["provider"])
for k in ("model", "subagent_model", "window", "base_url"):
    if p.get(k) not in (None, ""):
        want[k.upper()] = str(p[k])
lines = []
if os.path.exists(path) and not force:
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
done = set()
out = []
for line in lines:
    k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""
    if k in want and k not in done:
        out.append("%s=%s" % (k, want[k])); done.add(k)
    elif k in ("MODEL", "SUBAGENT_MODEL", "WINDOW", "BASE_URL") and k not in want:
        continue  # the old provider's setting: not carried over to the new one
    else:
        out.append(line)
for k, v in want.items():
    if k not in done:
        out.append("%s=%s" % (k, v))
if out or want:
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
PY
  fi
  chmod 644 "$cdir/provider.conf" 2>/dev/null || true

  # env file of the systemd unit (EnvironmentFile, compose maps the names): the working tree, the home pin, the clone
  envf="$etc_root/$role/env"
  if [ "$keep_config" = 1 ] && [ -s "$envf" ]; then echo "role-transfer: $envf kept" >&2; else
  py - "$envf" "$workdir" "$workdir/$home_rel" "${m_prov}" <<'PY'
import json, os, sys
path, workdir, pin, raw = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
p = json.loads(raw or "{}")
want = {"AIA_BOT_WORKDIR": workdir, "AIA_HOME_PIN": pin, "AIA_BOT_MP_SYNC": "1"}
if p.get("tiers"):
    want["AIA_CONTEXT_TIERS"] = str(p["tiers"])
lines = []
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
done = set(); out = []
for line in lines:
    k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else ""
    if k in want:
        if k not in done:
            out.append("%s=%s" % (k, want[k])); done.add(k)
    else:
        out.append(line)
for k, v in want.items():
    if k not in done:
        out.append("%s=%s" % (k, v))
with open(path, "w", encoding="utf-8") as f:
    f.write("\n".join(out) + "\n")
PY
  fi
  chmod 644 "$envf" 2>/dev/null || true

  # the container runs as uid 1000 (agent): files copied in as root must be the agent's (the entrypoint fixes them too)
  if [ "$(id -u)" = 0 ]; then chown -R 1000:1000 "$hvol" "$svol" 2>/dev/null || true; fi
  echo "role-transfer: $role imported into $hvol and $svol" >&2
  echo "role-transfer: work home $workdir/$home_rel; provider.conf and env written under $etc_root/$role" >&2
  echo "role-transfer: next: put the model key (aia-bot key $role <claude-token|deepseek-key|<provider>-key>), fill PROXY in $cdir/provider.conf and the allowlist, then start the container" >&2
  ;;

remote)
  [ -n "$host$ssh_cmd" ] || die "remote needs --host <ssh destination> or --ssh \"<ssh command>\""
  [ -z "$host" ] || [ -z "$ssh_cmd" ] || die "--host and --ssh are alternatives"
  case "$host" in *[[:space:]]*) die "bad host '$host'" ;; esac
  if [ -n "$container" ]; then
    case "$container" in *[!A-Za-z0-9_.-]*|'') die "bad container name '$container'" ;; esac
  fi
  [ "$gate" = 0 ] || { [ -n "$host" ] && [ -z "$container" ] || die "--gate needs --host and no --container (the gate on the host finds the container)"; }
  [ -z "$ssh_user" ] || [ "$gate" = 1 ] || die "--user belongs to --gate (otherwise put -l <user> into --ssh)"
  [ -n "$out" ] || out="${XDG_CONFIG_HOME:-$HOME/.config}/aimost/remote/$role.json"
  remote_json "$out" "$role"
  echo "role-transfer: $role remote -> $out" >&2
  ;;
peers)
  # role = the host the senders reach from inside their containers; the rest = the roles of one container host
  host=$role
  [ "${#peers[@]}" -ge 2 ] || die "peers <host> <role> <role>...: at least two roles"
  gate=1
  for r in "${peers[@]}"; do case "$r" in *[!a-z0-9-]*|'') die "bad role name '$r' (a-z, 0-9, '-')" ;; esac; done
  for r in "${peers[@]}"; do
    for t in "${peers[@]}"; do
      [ "$r" != "$t" ] || continue
      remote_json "$etc_root/$r/conf/aimost/remote/$t.json" "$t"
      echo "role-transfer: $r -> $t: $etc_root/$r/conf/aimost/remote/$t.json" >&2
    done
  done
  ;;
timers)
  # read-only: the human decides. A timer moved into the container's timers.conf must be DISABLED here, or the job runs twice.
  units_dir=${units_dir:-${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user}
  n=0
  for tf in "$units_dir"/*.timer; do
    [ -e "$tf" ] || continue
    unit=$(sed -n 's/^Unit=//p' "$tf" | head -1); unit=${unit:-$(basename "$tf" .timer).service}
    sf="$units_dir/$unit"; [ -e "$sf" ] || continue
    ex=$(sed -n 's/^ExecStart=//p' "$sf" | grep -F -- "$role" || true)
    [ -n "$ex" ] || continue
    n=$((n + 1))
    echo "$(basename "$tf"): $(grep -E '^(OnCalendar|OnUnitActiveSec|OnBootSec|OnUnitInactiveSec)=' "$tf" | tr '\n' ' ')"
    printf '%s\n' "$ex" | sed 's/^/    ExecStart=/'
  done
  echo "role-transfer: $n timer(s) of $role in $units_dir; put each in the container's timers.conf, then: systemctl --user disable --now <name>.timer" >&2
  ;;
esac
