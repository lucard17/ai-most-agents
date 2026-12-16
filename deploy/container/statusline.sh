#!/usr/bin/env bash
# Status line: model and context fill (a bar like the workstation's). No subscription limits here: the providers of the container roles report none.
j=$(cat)
model=$(printf '%s' "$j" | jq -r '.model.display_name // "Unknown"' 2>/dev/null) || model=Unknown
used=$(printf '%s' "$j" | jq -r '.context_window.used_percentage // empty | floor' 2>/dev/null)
if [ -n "$used" ]; then
  f=$((used / 5)); [ "$f" -gt 20 ] && f=20; bar=; i=0
  while [ "$i" -lt 20 ]; do if [ "$i" -lt "$f" ]; then bar="$bar█"; else bar="$bar░"; fi; i=$((i + 1)); done
  printf '\033[2m%s  [%s] %s%%\033[0m' "$model" "$bar" "$used"
else
  printf '\033[2m%s\033[0m' "$model"
fi
