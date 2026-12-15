#!/usr/bin/env bash
# Write the managed settings (root-owned, 644: the agent cannot edit them) for the permission mode.
# Mode: $AIA_BOT_PERMISSIONS, else the build-time default. bypass | dontAsk | allowlist.
#   bypass     the settings file as it is (the container and its firewall replace the prompts)
#   dontAsk    ask nothing, a fixed allow list (Read Glob Grep Edit Write Bash), web tools denied
#   allowlist  dontAsk, and the allow rules are generated here from the command list $AIA_BOT_COMMANDS_ALLOW
#              (default /etc/aia-bot/commands.allow); everything not listed is refused. A missing or empty list is an error.
#              Only managed rules and hooks count (allowManagedPermissionRulesOnly, allowManagedHooksOnly), bypass mode is disabled,
#              and the agent's ~/.claude/settings*.json are removed at start.
# Hooks: the hooks.json of each plugin found under $AIA_BOT_HOOK_ROOTS (default: /opt/aia /opt/aimost, the aia engine and the ai-most
#   bridge) are put into the managed settings as they are, ${CLAUDE_PLUGIN_ROOT} replaced by the plugin's directory. Managed hooks
#   run in every mode (also with allowManagedHooksOnly) and the agent cannot remove them. In allowlist mode the rm-home hook is left out:
#   it answers "allow" for a plain rm in the home, past the list.
# Command list: one entry per line, '#' comments. Read, Glob, Grep allow that tool (Edit, Write and the like are refused);
# any other line is a Bash rule: `aipb` becomes Bash(aipb:*); a path rule with a trailing '*' (`/opt/workspace/scripts/*`)
# must be an absolute path under /opt/<name>/ and is used as it is. Shells and interpreters are refused.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mode=${AIA_BOT_PERMISSIONS:-$(cat "$here/default-permissions" 2>/dev/null || echo bypass)}
dest=${AIA_BOT_SETTINGS_DIR:-/etc/claude-code}
list=${AIA_BOT_COMMANDS_ALLOW:-/etc/aia-bot/commands.allow}
die() { echo "install-settings: $*" >&2; exit 2; }

# the allow rules of the command list, one per line
rules_from_list() {
  [ -f "$list" ] || die "allowlist mode needs the command list $list"
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line#"${line%%[![:space:]]*}"}; line=${line%"${line##*[![:space:]]}"}
    case "$line" in ''|'#'*) continue ;; esac
    case "$line" in *'('*|*')'*|*[[:cntrl:]]*) die "bad entry (parentheses and control characters are not allowed): $line" ;; esac
    case "$line" in
      Read|Glob|Grep) echo "$line"; continue ;;
      Edit|Write|NotebookEdit|MultiEdit) die "'$line' is refused: the role writes only in its volumes, not through a managed rule" ;;
      Bash|WebFetch|WebSearch|Task|Agent|mcp__*) die "'$line' is refused: allow commands, not whole tools" ;;
      sh|bash|dash|zsh|env|eval|exec|xargs|python|python3|perl|ruby|node|find|awk|sed|ssh|sudo|su|nohup|timeout)
        die "'$line' is refused: a shell or an interpreter runs anything, the list would mean nothing" ;;
    esac
    case "$line" in
      *'*'*)   # a path rule: an absolute path under /opt/<name>/, no spaces, no '..', the only '*' at the end
        case "$line" in /opt/[A-Za-z0-9._-]*/?*) ;; *) die "a rule with '*' must be a path under /opt/<name>/: $line" ;; esac
        case "$line" in *[[:space:]]*|*..*|*'*'?*) die "bad path rule (spaces, '..' or a '*' not at the end): $line" ;; esac
        local rest=${line#/opt/}; rest=${rest#*/}
        case "$rest" in '*'|'**'|'') die "a path rule must name a directory or a file inside the tree: $line" ;; esac
        echo "Bash($line)" ;;
      /*) case "$line" in *..*) die "'..' is not allowed: $line" ;; esac; echo "Bash($line:*)" ;;
      *[A-Z]*) case "$line" in [A-Z][A-Za-z]*) die "'$line' looks like a tool name, not a command" ;; esac; echo "Bash($line:*)" ;;
      *) echo "Bash($line:*)" ;;
    esac
  done < "$list"
}

# the hooks of the plugins in the image, merged per event (a root without hooks/hooks.json adds nothing)
hooks='{}'
for root in ${AIA_BOT_HOOK_ROOTS:-/opt/aia /opt/aimost}; do
  [ -f "$root/hooks/hooks.json" ] || continue
  one=$(sed "s#\${CLAUDE_PLUGIN_ROOT}#$root#g" "$root/hooks/hooks.json" | jq -c '.hooks // {}') || die "$root/hooks/hooks.json is not valid"
  hooks=$(jq -nc --argjson a "$hooks" --argjson b "$one" 'reduce ($b | to_entries[]) as $e ($a; .[$e.key] += $e.value)')
done

rules='[]'
case "$mode" in
  bypass)  filter='.' ;;
  dontAsk) filter='.permissions = {defaultMode: "dontAsk", allow: ["Read", "Glob", "Grep", "Edit", "Write", "Bash"], deny: ["WebFetch", "WebSearch"]}' ;;
  allowlist)
    text=$(rules_from_list)   # a failure here stops the script (set -e)
    [ -n "$text" ] || die "the command list $list has no entries"
    rules=$(jq -R . <<<"$text" | jq -s .)
    # the rm-home hook answers "allow" for a plain rm inside the home, past the allow list: in this mode the list is the only judge
    hooks=$(jq -c 'map_values(map(.hooks |= map(select((.command // "") | test("aia-hook rm-home") | not))) | map(select(.hooks | length > 0)))' <<<"$hooks")
    # managed rules and hooks only (nothing from the home, the project or the tree adds to them); bypass cannot be entered
    filter='.permissions = {defaultMode: "dontAsk", allow: $rules, deny: ["WebFetch", "WebSearch", "Bash(*../*)"], disableBypassPermissionsMode: "disable"}
            | .allowManagedPermissionRulesOnly = true | .allowManagedHooksOnly = true | .allowManagedMcpServersOnly = true'
    # leftovers of an earlier mode (bypass prompts, allow rules) in the home volume of the agent
    for f in settings.json settings.local.json; do rm -f "${AIA_BOT_AGENT_HOME:-/home/agent}/.claude/$f"; done ;;
  *) die "AIA_BOT_PERMISSIONS must be bypass, dontAsk or allowlist, got '$mode'" ;;
esac
mkdir -p "$dest"
tmp=$(mktemp "$dest/.managed.XXXXXX")
jq --argjson rules "$rules" --argjson hooks "$hooks" "$filter | if \$hooks == {} then . else .hooks = \$hooks end" "$here/managed-settings.json" > "$tmp"
chown root:root "$tmp"; chmod 644 "$tmp"
mv -f "$tmp" "$dest/managed-settings.json"
chmod 755 "$dest"
echo "install-settings: permission mode $mode" >&2
