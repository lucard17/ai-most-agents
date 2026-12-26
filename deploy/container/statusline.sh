#!/usr/bin/env bash
# Status line: model, context fill (a bar like the workstation's) and the subscription limits - 5h, 7d with the reset time in the
# session's zone; yellow from 75 % of the week, red from 90 %. Claude Code passes the limits only for a Claude subscription: the
# other providers of the container roles report none, and the line has none.
j=$(cat)
q() { printf '%s' "$j" | jq -r "$1" 2>/dev/null; }
model=$(q '.model.display_name // "Unknown"'); model=${model:-Unknown}
used=$(q '.context_window.used_percentage // empty | floor')
if [ -n "$used" ]; then
  f=$((used / 5)); [ "$f" -gt 20 ] && f=20; bar=; i=0
  while [ "$i" -lt 20 ]; do if [ "$i" -lt "$f" ]; then bar="$bar█"; else bar="$bar░"; fi; i=$((i + 1)); done
  printf '\033[2m%s  [%s] %s%%\033[0m' "$model" "$bar" "$used"
else
  printf '\033[2m%s\033[0m' "$model"
fi
h5=$(q '.rate_limits.five_hour.used_percentage // empty | round')
[ -z "$h5" ] || printf '\033[2m · 5h %s%%\033[0m' "$h5"
d7=$(q '.rate_limits.seven_day.used_percentage // empty | round')
if [ -n "$d7" ]; then
  at=$(q '.rate_limits.seven_day.resets_at // empty | floor'); when=
  [ -z "$at" ] || when=$(date -d "@$at" '+ (resets %a %H:%M)' 2>/dev/null) || when=
  c=2; [ "$d7" -lt 75 ] || c=33; [ "$d7" -lt 90 ] || c=31
  printf '\033[2m · \033[0m\033[%sm7d %s%%%s\033[0m' "$c" "$d7" "$when"
fi
