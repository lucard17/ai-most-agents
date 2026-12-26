#!/usr/bin/env bash
# The timers service (timers.sh / timers.py): schedule parsing, next-run times with a time zone, the catch-up rule, an absent
# timers.conf, then real runs on a fake fast clock (overlap skip, timeout kill, bad lines skipped). Needs no Docker.
. "$(dirname "$0")/lib.sh"
D=$ROOT/deploy/container
[ -f "$D/timers.py" ] || { fail "timers.py is missing"; exit 1; }
d=$(tmpdir)

# --- parsing and next-run times (python, pure functions) ---
out=$(cd "$D" && TZ=UTC python3 -I - <<'PY' 2>&1
import datetime as dt, sys
sys.path.insert(0, ".")
import timers as T
def ep(y, mo, d, h, mi, tz=dt.timezone.utc): return dt.datetime(y, mo, d, h, mi, tzinfo=tz).timestamp()
bad = []
def chk(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
msgs = []
conf = """# comment
a every 5m echo a
b every 2h timeout=10m echo b
c at 09:12 Europe/Moscow /bin/echo c
d at 08:40,14:00 echo d
e cron 0 */2 echo e
f cron */15 9-18 echo f
g every 0m echo bad
h at 25:00 echo bad
i cron 0 echo bad
j weekly echo bad
k every 5m
bad name every 5m echo x
a every 9m echo dup
l at 10:00 UTC timeout=5s echo l
"""
ts = {t["name"]: t for t in T.parse_conf(conf, msgs.append)}
chk("good lines parsed, bad lines skipped", sorted(ts) == list("abcdefl") and len(msgs) >= 6)
chk("bad lines are logged with their number", any("line 8" in m for m in msgs) and any("duplicate" in m for m in msgs))
chk("every: period and default timeout", ts["a"]["period"] == 300 and ts["a"]["timeout"] == 1800 and ts["b"]["period"] == 7200)
chk("timeout option", ts["b"]["timeout"] == 600 and ts["l"]["timeout"] == 5)
chk("at: times and zone, command with a path is not a zone", ts["c"]["times"] == [(9, 12)] and str(ts["c"]["tz"]) == "Europe/Moscow" and ts["c"]["cmd"] == "/bin/echo c")
chk("at: list without zone", ts["d"]["times"] == [(8, 40), (14, 0)] and ts["d"]["tz"] is None)
chk("cron: */N and lists and ranges", ts["e"]["hours"] == set(range(0, 24, 2)) and ts["e"]["minutes"] == {0} and ts["f"]["minutes"] == {0, 15, 30, 45} and ts["f"]["hours"] == set(range(9, 19)))
# 2026-12-26 05:00 UTC = 08:00 Moscow
chk("at with zone: later today", T.next_run(ts["c"], ep(2026, 12, 26, 5, 0)) == ep(2026, 12, 26, 6, 12))
chk("at with zone: tomorrow when passed", T.next_run(ts["c"], ep(2026, 12, 26, 7, 0)) == ep(2026, 12, 27, 6, 12))
chk("at list: the nearest", T.next_run(ts["d"], ep(2026, 12, 26, 9, 0)) == ep(2026, 12, 26, 14, 0))
chk("at: strictly after now", T.next_run(ts["l"], ep(2026, 12, 26, 10, 0)) == ep(2026, 12, 27, 10, 0))
chk("cron 0 */2 (seconds dropped)", T.next_run(ts["e"], ep(2026, 12, 26, 10, 30)) == ep(2026, 12, 26, 12, 0))
chk("cron */15 9-18 across midnight", T.next_run(ts["f"], ep(2026, 12, 26, 23, 50)) == ep(2026, 12, 27, 9, 0))
chk("every: now plus period", T.next_run(ts["a"], 1000.0) == 1300.0)
# catch-up: one run when the container was down at today's time and starts within 6 h
c = ts["c"]; M = dt.timezone(dt.timedelta(hours=3))
chk("catch-up: down at 09:12, started 11:00, never ran", T.catchup_due(c, ep(2026, 12, 26, 11, 0, M), None) == ep(2026, 12, 26, 9, 12, M))
chk("no catch-up: it ran after the time", T.catchup_due(c, ep(2026, 12, 26, 11, 0, M), ep(2026, 12, 26, 9, 13, M)) is None)
chk("catch-up: it only ran yesterday", T.catchup_due(c, ep(2026, 12, 26, 11, 0, M), ep(2026, 12, 25, 9, 13, M)) == ep(2026, 12, 26, 9, 12, M))
chk("no catch-up: more than 6 h late", T.catchup_due(c, ep(2026, 12, 26, 15, 13, M), None) is None)
chk("no catch-up: before today's time", T.catchup_due(c, ep(2026, 12, 26, 8, 0, M), None) is None)
chk("no catch-up for every/cron", T.catchup_due(ts["a"], 1e9, None) is None and T.catchup_due(ts["e"], 1e9, None) is None)
PY
)
printf '%s\n' "$out" | sed 's/^ok   /  ok   /; s/^FAIL /  FAIL /'
printf '%s\n' "$out" | grep -q '^FAIL\|Traceback' && FAILED=1
[ -n "$out" ] || fail "no output from the parser checks"

# --- the service: absent timers.conf exits 0 quietly ---
rc=0; o=$(AIA_TIMERS_CONF="$d/none.conf" AIA_TIMERS_STATE="$d/st0" bash "$D/timers.sh" 2>&1) || rc=$?
[ "$rc" = 0 ] && [ -z "$o" ] && ok "no timers.conf: exit 0, nothing printed" || fail "absent conf: rc=$rc out=$o"

# --- the service: a TERM exits 143, not 0 (0 would park it in `sleep infinity`, never restarted) ---
printf 'idle  every 60m  true\n' >"$d/term.conf"
AIA_TIMERS_CONF="$d/term.conf" AIA_TIMERS_STATE="$d/stT" AIA_TIMERS_TICK=0.1 bash "$D/timers.sh" >/dev/null 2>&1 &
tp=$!; sleep 1; kill -TERM "$tp"; rc=0; wait "$tp" || rc=$?
[ "$rc" = 143 ] && ok "stopped by TERM: exit 143 (the supervisor restarts it)" || fail "TERM: rc=$rc"

# --- real runs on a fast fake clock: 1 real second = 1 minute ---
NOW=$(python3 -c 'import datetime as d;print(int(d.datetime(2026,12,26,9,30,tzinfo=d.timezone.utc).timestamp()))')
run_timers() {   # <conf-file> <state-dir> <real seconds> [extra env...]
  local conf=$1 st=$2 secs=$3; shift 3
  env TZ=UTC AIA_TIMERS_CONF="$conf" AIA_TIMERS_STATE="$st" AIA_TIMERS_NOW="$NOW" AIA_TIMERS_SPEED=60 AIA_TIMERS_JITTER=0 \
      AIA_TIMERS_TICK=0.1 AIA_TIMERS_EXIT_AFTER="$secs" "$@" bash "$D/timers.sh" >"$st.out" 2>&1
}
cat > "$d/t1.conf" <<'CONF'
good     every 1m   echo hello-from-good; echo err-line >&2
bad line here
worse    every 0m   echo no
slow     every 1m   echo slow-start; sleep 3
hung     every 1h   timeout=1 sleep 30; echo never
late     at 09:12 UTC   echo catch-up-ran
early    at 20:00 UTC   echo too-early
CONF
run_timers "$d/t1.conf" "$d/st1" 4
st=$d/st1
grep -q hello-from-good "$st/good.log" && grep -q err-line "$st/good.log" && ok "a run's stdout and stderr go to <name>.log" || fail "good.log: $(cat "$st/good.log" 2>&1)"
[ "$(jq -r .exit "$st/good.json" 2>/dev/null)" = 0 ] && jq -e --argjson n "$NOW" '.last_start >= $n' "$st/good.json" >/dev/null && ok "<name>.json has last_start and exit" || fail "good.json: $(cat "$st/good.json" 2>&1)"
[ "$(grep -c '^--- start' "$st/good.log")" -ge 2 ] && ok "an every timer runs repeatedly" || fail "good ran once: $(cat "$st/good.log")"
grep -q 'line 2' "$st.out" && grep -q 'line 3' "$st.out" && ok "bad lines are logged and the others still run" || fail "bad lines not logged: $(cat "$st.out")"
[ "$(grep -c slow-start "$st/slow.log")" -le 2 ] && grep -q 'still going' "$st/slow.log" && ok "a previous run still going: the next is skipped and logged" || fail "overlap: $(cat "$st/slow.log")"
[ "$(jq -r .timed_out "$st/hung.json" 2>/dev/null)" = true ] && ! grep -q never "$st/hung.log" && ok "a run over its timeout is killed (timed_out in json)" || fail "timeout: $(cat "$st/hung.json" "$st/hung.log" 2>&1)"
[ "$(grep -c catch-up-ran "$st/late.log")" = 1 ] && grep -q 'catch-up run' "$st/late.log" && ok "at: one catch-up run at start, logged" || fail "catch-up: $(cat "$st/late.log" 2>&1)"
[ ! -e "$st/early.log" ] && ok "at: a time later today is not run early" || fail "early ran: $(cat "$st/early.log")"
# a restart does not repeat the catch-up (last_start is after the scheduled time)
before=$(grep -c catch-up-ran "$st/late.log")
run_timers "$d/t1.conf" "$d/st1" 1
after=$(grep -c catch-up-ran "$st/late.log")
[ "$before" = "$after" ] && ok "a restart after the catch-up does not run it again" || fail "catch-up repeated ($before -> $after)"

# --- the layer wiring ---
grep -q '^timers[[:space:]]' "$D/services.default.conf" && grep -q '^timers[[:space:]]' "$D/services.example.conf" && ok "services.conf defaults start the timers service" || fail "timers line missing in services defaults"
grep -q 'timers.sh' "$D/Dockerfile" && grep -q 'timers.py' "$D/Dockerfile" && ok "the image carries timers.sh and timers.py" || fail "Dockerfile does not copy the timers"
e=$(AIA_BOT_ETC="$d/etc" AIA_BOT_VAR="$d/var" bash "$D/install-host.sh" --dry-run tr 2>&1)
case "$e" in *"timers.example.conf"*"conf/timers.conf"*) ok "install-host.sh lays out conf/timers.conf" ;; *) fail "install-host: $e" ;; esac
# the example file parses without a single bad line (all its lines are comments, none may be bad)
n=$(cd "$D" && python3 -I -c 'import sys;sys.path.insert(0, ".");import timers;print(len(timers.parse_conf(sys.stdin.read(), print)))' < "$D/timers.example.conf")
[ "$n" = 0 ] && ok "timers.example.conf has only comments" || fail "example conf: $n timers"
n=$(cd "$D" && sed -n 's/^# \([a-z0-9-]\+ \+\(every\|at\|cron\) .*\)/\1/p' "$D/timers.example.conf" | python3 -I -c 'import sys;sys.path.insert(0, ".");import timers;print(len(timers.parse_conf(sys.stdin.read(), print)))')
[ "$n" = 6 ] && ok "the six example lines are valid when uncommented" || fail "uncommented examples parse to $n"

# --- role-transfer.sh timers: read-only listing of the PC's user timers that run the role's scripts ---
u=$d/units; mkdir "$u"
printf '[Timer]\nOnCalendar=*-*-* 09:12:00\n' > "$u/duty.timer"; printf '[Service]\nExecStart=/usr/bin/env /x/myrole-check.sh\n' > "$u/duty.service"
printf '[Timer]\nOnUnitActiveSec=5min\n' > "$u/other.timer"; printf '[Service]\nExecStart=/x/unrelated.sh\n' > "$u/other.service"
o=$(bash "$D/role-transfer.sh" timers myrole --units-dir "$u" 2>&1); rc=$?
case "$o" in *"duty.timer"*"OnCalendar=*-*-* 09:12:00"*"myrole-check.sh"*) ok "role-transfer timers lists the role's timer with its schedule and command" ;; *) fail "timers list: $o" ;; esac
case "$o" in *"other.timer"*) fail "an unrelated timer is listed: $o" ;; *"1 timer(s)"*) ok "an unrelated timer is not listed" ;; *) fail "count: $o" ;; esac
[ "$rc" = 0 ] && [ -e "$u/duty.timer" ] && ok "the listing is read-only (unit files untouched)" || fail "rc=$rc"
exit "$FAILED"
