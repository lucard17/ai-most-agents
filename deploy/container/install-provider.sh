#!/usr/bin/env bash
# Prepare the role's model provider in the agent's home, at every container start, before the agent service.
# Runs as the agent (run-as.sh agent). Settings: the environment AIA_BOT_* wins over /etc/aia-bot/provider.conf (KEY=VALUE):
#   PROVIDER / AIA_BOT_PROVIDER   deepseek (default) | claude or claude-<name> (OAuth subscription, e.g. claude-ams2: its own folder,
#                                 config dir and token) | any other claude-compat provider (API key)
#   PROXY / AIA_BOT_PROXY         http://host:port (or https://) — the provider's proxy; also allowed by the firewall
#   TZ / AIA_BOT_TZ               the session's time zone
#   MODEL / AIA_BOT_MODEL, SUBAGENT_MODEL / AIA_BOT_SUBAGENT_MODEL, WINDOW / AIA_BOT_WINDOW, BASE_URL / AIA_BOT_BASE_URL
# What is written:
#   ~/.config/providers/<provider>/proxy, tz         when set
#   ~/.config/ai-most-agents/config.json             the provider object {..., model, window, ...} and providers.<p> =
#                                                    claude-<p> (other keys of the file stay); nothing for a bare deepseek
#   ~/.config/providers/<claude*>/token  (600)       the OAuth token: from the secret file <provider>-token, else claude-token
#   ~/.config/providers/<provider>/key (600)         the API key of another provider: from the secret file <provider>-key
#   ~/.local/bin/claude-<provider> -> /opt/aia/bin/claude-compat  the launcher on PATH (a provider other than deepseek)
# The DeepSeek key stays the run-as secret DEEPSEEK_API_KEY=deepseek-key (the launcher gets it from the environment).
# A missing secret or setting is an error: the container stops instead of starting without a provider. A removed secret
# leaves no copy behind: the provider folder is rebuilt at every start.
set -euo pipefail
conf=${AIA_BOT_PROVIDER_CONF:-/etc/aia-bot/provider.conf}
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
cfgdir=${XDG_CONFIG_HOME:-$HOME/.config}
die() { echo "install-provider: $*" >&2; exit 1; }
. "$(dirname "${BASH_SOURCE[0]}")/provider-hosts.sh"

# conf file values fill what the environment left unset (only the known keys, never sourced)
if [ -r "$conf" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|'#'*) continue ;; esac
    key=${line%%=*}; val=${line#*=}
    case "$key" in
      PROVIDER|PROXY|TZ|MODEL|SUBAGENT_MODEL|WINDOW|BASE_URL)
        var="AIA_BOT_$key"; [ -n "${!var:-}" ] || export "$var=$val" ;;
    esac
  done < "$conf"
fi
provider=${AIA_BOT_PROVIDER:-deepseek}
proxy=${AIA_BOT_PROXY:-}
tz=${AIA_BOT_TZ:-}
model=${AIA_BOT_MODEL:-}
sub=${AIA_BOT_SUBAGENT_MODEL:-}
win=${AIA_BOT_WINDOW:-}
base=${AIA_BOT_BASE_URL:-}

oauth=; case "$provider" in claude|claude-*) oauth=1 ;; esac
case "$provider" in
  deepseek|claude) ;;
  *) case "$provider" in [a-z0-9]*) ;; *) die "bad provider name '$provider'" ;; esac ;;
esac
case "$provider" in *[!a-z0-9-]*) die "bad provider name '$provider' (lower-case letters, digits and '-')" ;; esac
if [ -n "$proxy" ]; then
  case "$proxy" in http://?*|https://?*) ;; *) die "PROXY must be http://host[:port] or https://host[:port], got '$proxy'" ;; esac
  rest=${proxy#*://}; rest=${rest%%/*}
  host=${rest%%:*}; port=""
  case "$rest" in *:*) port=${rest##*:} ;; esac
  case "$host" in ''|*[!A-Za-z0-9._-]*) die "bad host in PROXY '$proxy'" ;; esac
  [ -z "$port" ] || case "$port" in *[!0-9]*) die "bad port in PROXY '$proxy'" ;; esac
fi
# no way around the proxy: NO_PROXY must not let a provider host (or everything: `*`) skip it
if [ -n "$proxy" ]; then
  IFS=, read -ra npx <<<"${NO_PROXY:-},${no_proxy:-}"
  for item in "${npx[@]}"; do
    [ -n "${item//[[:space:]]/}" ] || continue
    ! provider_noproxy_match "$item" || die "NO_PROXY item '$item' lets a model provider skip the proxy: remove it (the session must reach the provider only through PROXY)"
  done
fi
case "$win" in ''|*[!0-9]*) [ -z "$win" ] || die "WINDOW must be a number of tokens, got '$win'" ;; esac
if [ -n "$base" ]; then
  case "$base" in http://?*|https://?*) ;; *) die "BASE_URL must be an http(s) URL, got '$base'" ;; esac
fi
[ -z "$tz" ] || case "$tz" in *[!A-Za-z0-9_+/-]*) die "bad TZ '$tz'" ;; esac

# DEEPSEEK_MODEL in the container environment (the role's env file -> compose) is read by the claude-deepseek launcher and beats
# MODEL of provider.conf: say so loudly when both are set and differ (the session would run a model the operator did not mean)
if [ "$provider" = deepseek ] && [ -n "${DEEPSEEK_MODEL:-}" ] && [ -n "$model" ] && [ "$DEEPSEEK_MODEL" != "$model" ]; then
  echo "install-provider: WARNING: DEEPSEEK_MODEL='$DEEPSEEK_MODEL' (the role's env file) and MODEL='$model' (provider.conf or AIA_BOT_MODEL) differ; the session runs DEEPSEEK_MODEL, the environment wins. Remove one of them." >&2
fi

secret_value() { [ -s "$sdir/$1" ] && tr -d '\r\n' < "$sdir/$1"; }   # a secret's value; fails when the file is missing or empty

umask 077
mkdir -p "$cfgdir/ai-most-agents" "$HOME/.local/bin"
pdir="$cfgdir/providers/$provider"

# the provider object for config.json: only the fields this run sets; {} — nothing to write
obj=$(python3 -I - "$provider" "$proxy" "$tz" "$model" "$sub" "$win" "$base" "$oauth" <<'PY'
import json, sys
provider, proxy, tz, model, sub, win, base, oauth = sys.argv[1:9]
o = {}
if oauth:
    o.update({"preset": "claude", "oauth": True})
for k, v in (("base_url", base), ("model", model), ("subagent_model", sub), ("proxy", proxy), ("tz", tz)):
    if v:
        o[k] = v
if win:
    o["window"] = int(win)
print(json.dumps(o))
PY
)

declare -A wrote=()
if [ "$provider" != "deepseek" ]; then
  case "$oauth" in
    1)
      tf=$provider-token; secret_value "$tf" >/dev/null 2>&1 || tf=claude-token
      tok=$(secret_value "$tf") || die "provider $provider needs the secret file $provider-token or claude-token in $sdir (claude setup-token; list it in secrets.conf as '<file> agent')"
      [ -n "$tok" ] || die "secret file $tf is empty"
      wrote[token]=$tok ;;
    *)
      key=$(secret_value "$provider-key") || die "provider $provider needs the secret file $provider-key in $sdir (list it in secrets.conf as '$provider-key agent')"
      [ -n "$key" ] || die "secret file $provider-key is empty"
      wrote[key]=$key
      [ -n "$base" ] || die "provider $provider needs BASE_URL in provider.conf (or AIA_BOT_BASE_URL)"
      [ -n "$model" ] || die "provider $provider needs MODEL in provider.conf (or AIA_BOT_MODEL)" ;;
  esac
fi
if [ -n "$oauth" ]; then
  # the account's own claude/ dir: provider_dir.py (run by the launcher) symlinks and seeds it; make sure it exists and is ours
  mkdir -p "$pdir/claude"; chmod 700 "$pdir/claude"
fi
mkdir -p "$pdir"; chmod 700 "$pdir"
rm -f "$pdir/proxy" "$pdir/tz" "$pdir/token" "$pdir/key" "$pdir/claude-settings.json"
for k in token key; do
  if [ -n "${wrote[$k]:-}" ]; then
    tmp="$pdir/.$k.tmp.$$"; ( umask 077; printf '%s' "${wrote[$k]}" > "$tmp" ); chmod 600 "$tmp"; mv -f "$tmp" "$pdir/$k"
  fi
done
unset tok key wrote
[ -z "$proxy" ] || { printf '%s\n' "$proxy" > "$pdir/proxy"; chmod 600 "$pdir/proxy"; }
[ -z "$tz" ] || { printf '%s\n' "$tz" > "$pdir/tz"; chmod 600 "$pdir/tz"; }

# config.json: the provider object and the providers map; bare deepseek (no settings) leaves the file alone
if [ "$provider" != "deepseek" ] || [ "$obj" != "{}" ]; then
  python3 -I - "$cfgdir/ai-most-agents/config.json" "$provider" "$obj" <<'PY'
import json, os, sys
path, name, raw = sys.argv[1], sys.argv[2], sys.argv[3]
obj = json.loads(raw)
try:
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
except FileNotFoundError:
    cfg = {}
except (OSError, ValueError) as e:
    sys.exit("install-provider: %s is unreadable or not valid JSON (%s)" % (path, type(e).__name__))
if not isinstance(cfg, dict):
    sys.exit("install-provider: %s is not a JSON object" % path)
cfg[name] = obj
prov = cfg.get("providers")
if not isinstance(prov, dict):
    prov = {}
prov[name] = "claude-" + name
cfg["providers"] = prov
tmp = "%s.tmp.%d" % (path, os.getpid())
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(cfg, f, indent=2, ensure_ascii=False)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, path)
PY
fi

if [ "$provider" != "deepseek" ]; then
  ln -sf /opt/aia/bin/claude-compat "$HOME/.local/bin/claude-$provider"
fi
echo "install-provider: provider $provider (proxy ${proxy:-none}, model ${model:-default}, window ${win:-default})" >&2
