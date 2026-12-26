#!/usr/bin/env bash
# The timers service of the container (services.conf: `timers agent /opt/aia-bot/timers.sh`): runs the duties of
# /etc/aia-bot/timers.conf at their times (README, "Timers"). No timers.conf -> exit 0 quietly.
exec python3 "$(dirname "${BASH_SOURCE[0]}")/timers.py" "$@"
