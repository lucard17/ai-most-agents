#!/usr/bin/env python3
"""Timers inside the role container: model-free duties at a time (the container has no cron and no systemd).

Reads $AIA_TIMERS_CONF (default /etc/aia-bot/timers.conf); line: `name  schedule  [timeout=N]  command...`
  schedule: `every <N>m|<N>h` | `at HH:MM[,HH:MM...] [TZ]` | `cron <min> <hour>`   (see README, "Timers")
Test knobs: AIA_TIMERS_NOW (epoch: the fake clock starts there), AIA_TIMERS_SPEED (fake seconds per real second),
AIA_TIMERS_JITTER (max first-run jitter of `every`, default 60), AIA_TIMERS_TICK (poll pause, default 1),
AIA_TIMERS_EXIT_AFTER (real seconds, then stop; default never).
"""
import datetime as dt
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
import zoneinfo

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
CATCHUP_WINDOW = 6 * 3600
DEFAULT_TIMEOUT = 30 * 60
LOG_MAX = 256 * 1024


class BadLine(Exception):
    pass


def _field(text, lo, hi):
    """`*`, `*/N`, `a`, `a-b`, `a-b/N`, comma lists -> a set of ints."""
    out = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            if not s.isdigit() or int(s) < 1:
                raise BadLine(f"bad step in '{text}'")
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif re.fullmatch(r"\d+-\d+", part):
            a, b = (int(x) for x in part.split("-"))
        elif part.isdigit():
            a = int(part)
            b = hi if step > 1 else a
        else:
            raise BadLine(f"bad field '{text}'")
        if not (lo <= a <= b <= hi):
            raise BadLine(f"'{text}' out of range {lo}-{hi}")
        out.update(range(a, b + 1, step))
    return out


def _tz(name):
    try:
        return zoneinfo.ZoneInfo(name)
    except Exception:
        return None


def _duration(text):
    m = re.fullmatch(r"(\d+)([smh]?)", text)
    if not m or int(m.group(1)) < 1:
        raise BadLine(f"bad duration '{text}'")
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2)]


def parse_line(line):
    """-> dict(name, kind, ..., timeout, cmd) or None for blank/comment; raises BadLine."""
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    name, _, rest = s.partition(" ")
    rest = rest.strip()
    if not NAME_RE.match(name):
        raise BadLine(f"bad name '{name[:40]}'")

    def take():
        nonlocal rest
        tok, _, rest = rest.partition(" ")
        rest = rest.strip()
        return tok

    kind = take()
    t = {"name": name, "kind": kind, "tz": None}
    if kind == "every":
        v = take()
        m = re.fullmatch(r"(\d+)([mh])", v)
        if not m or int(m.group(1)) < 1:
            raise BadLine("every needs <N>m or <N>h")
        t["period"] = _duration(v)
    elif kind == "at":
        times = []
        for hm in take().split(","):
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", hm)
            if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
                raise BadLine(f"bad time '{hm}'")
            times.append((int(m.group(1)), int(m.group(2))))
        if not times:
            raise BadLine("at needs HH:MM")
        t["times"] = sorted(set(times))
        first = rest.split(" ", 1)[0]
        if first and not first.startswith("/") and not first.startswith("timeout=") and _tz(first):
            t["tz"] = _tz(take())
    elif kind == "cron":
        t["minutes"] = _field(take(), 0, 59)
        t["hours"] = _field(take(), 0, 23)
    else:
        raise BadLine(f"unknown schedule '{kind[:20]}' (every | at | cron)")
    t["timeout"] = DEFAULT_TIMEOUT
    while rest.startswith("timeout="):
        t["timeout"] = _duration(take()[len("timeout="):])
    if not rest:
        raise BadLine("no command")
    t["cmd"] = rest
    return t


def parse_conf(text, log=lambda m: None):
    timers, seen = [], set()
    for i, line in enumerate(text.splitlines(), 1):
        try:
            t = parse_line(line)
        except BadLine as e:
            log(f"timers.conf line {i}: {e}; skipped")
            continue
        if t is None:
            continue
        if t["name"] in seen:
            log(f"timers.conf line {i}: duplicate name '{t['name']}'; skipped")
            continue
        seen.add(t["name"])
        timers.append(t)
    return timers


def _wall(ts, tz):
    d = dt.datetime.fromtimestamp(ts, tz)
    return d.replace(tzinfo=None)


def _epoch(naive, tz):
    return naive.replace(tzinfo=tz).timestamp() if tz else naive.timestamp()


def next_at(now, times, tz):
    base = _wall(now, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    best = None
    for day in range(0, 3):
        for h, m in times:
            e = _epoch(base + dt.timedelta(days=day, hours=h, minutes=m), tz)
            if e > now and (best is None or e < best):
                best = e
    return best


def next_cron(now, minutes, hours):
    w = _wall(now, None).replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
    for _ in range(8 * 1440):
        if w.minute in minutes and w.hour in hours:
            return _epoch(w, None)
        w += dt.timedelta(minutes=1)
    return None


def next_run(t, now):
    if t["kind"] == "at":
        return next_at(now, t["times"], t["tz"])
    if t["kind"] == "cron":
        return next_cron(now, t["minutes"], t["hours"])
    return now + t["period"]


def catchup_due(t, now, last_start):
    """`at` only: a scheduled time of today (in its zone) passed within 6 h and nothing ran since it -> that time."""
    if t["kind"] != "at":
        return None
    day = _wall(now, t["tz"]).replace(hour=0, minute=0, second=0, microsecond=0)
    for h, m in reversed(t["times"]):
        e = _epoch(day + dt.timedelta(hours=h, minutes=m), t["tz"])
        if e <= now and now - e <= CATCHUP_WINDOW and (last_start is None or last_start < e):
            return e
    return None


class Clock:
    def __init__(self):
        self.mono0 = time.monotonic()
        base = os.environ.get("AIA_TIMERS_NOW")
        self.base = float(base) if base else time.time()
        self.speed = float(os.environ.get("AIA_TIMERS_SPEED", "1"))

    def __call__(self):
        return self.base + (time.monotonic() - self.mono0) * self.speed


def log(msg):
    print(f"timers: {msg}", file=sys.stderr, flush=True)


class Runner:
    def __init__(self, timers, state_dir, clock):
        self.timers, self.dir, self.clock = timers, state_dir, clock
        os.makedirs(state_dir, exist_ok=True)
        for t in timers:
            t["proc"] = None
            t["due"] = None
            t["last"] = self._read(t).get("last_start")

    def _p(self, t, ext):
        return os.path.join(self.dir, f"{t['name']}.{ext}")

    def _read(self, t):
        try:
            with open(self._p(t, "json")) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _write(self, t, **kw):
        d = self._read(t)
        d.update(kw)
        tmp = self._p(t, "json") + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, self._p(t, "json"))

    def _note(self, t, msg):
        log(f"{t['name']}: {msg}")
        try:
            with open(self._p(t, "log"), "a") as f:
                f.write(f"--- timers: {msg}\n")
        except OSError:
            pass

    def start_all(self):
        now = self.clock()
        jitter = float(os.environ.get("AIA_TIMERS_JITTER", "60"))
        for t in self.timers:
            if t["kind"] == "every":
                t["due"] = now + random.uniform(0, jitter)
                continue
            t["due"] = next_run(t, now)
            c = catchup_due(t, now, t["last"])
            if c is not None:
                self._note(t, "catch-up run: the container was down at the scheduled time")
                self.launch(t, now)

    def launch(self, t, now):
        try:
            if os.path.getsize(self._p(t, "log")) > LOG_MAX:
                os.replace(self._p(t, "log"), self._p(t, "log") + ".1")
        except OSError:
            pass
        out = open(self._p(t, "log"), "a")
        out.write(f"--- start {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime())}\n")
        out.flush()
        t["proc"] = subprocess.Popen(["bash", "-c", t["cmd"]], stdout=out, stderr=out, stdin=subprocess.DEVNULL,
                                     start_new_session=True)
        out.close()
        t["real0"] = time.monotonic()
        t["timed_out"] = False
        t["last"] = now
        self._write(t, last_start=now, running=True)

    def finish(self, t, rc):
        t["proc"] = None
        self._write(t, last_end=self.clock(), exit=rc, timed_out=t["timed_out"], running=False)
        self._note(t, f"exit {rc}" + (" (timeout, killed)" if t["timed_out"] else ""))

    def tick(self):
        now = self.clock()
        for t in self.timers:
            p = t["proc"]
            if p is not None:
                rc = p.poll()
                if rc is None and time.monotonic() - t["real0"] > t["timeout"]:
                    t["timed_out"] = True
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    rc = p.wait()
                if rc is not None:
                    self.finish(t, rc)
            if t["due"] is not None and now >= t["due"]:
                if t["proc"] is not None:
                    self._note(t, "previous run still going; this one skipped")
                else:
                    self.launch(t, now)
                if t["kind"] == "every":
                    t["due"] = now + t["period"]
                else:
                    t["due"] = next_run(t, now)

    def stop(self):
        for t in self.timers:
            p = t["proc"]
            if p is not None and p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass


def main():
    conf = os.environ.get("AIA_TIMERS_CONF", "/etc/aia-bot/timers.conf")
    try:
        with open(conf) as f:
            text = f.read()
    except OSError:
        return 0
    timers = parse_conf(text, log)
    if not timers:
        log(f"no timers in {conf}")
        return 0
    state = os.environ.get("AIA_TIMERS_STATE") or os.path.join(os.path.expanduser("~"), ".local/state/aia-timers")
    r = Runner(timers, state, Clock())
    stop = []
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda n, _f: stop.append(n))
    r.start_all()
    log(f"{len(timers)} timers: " + ", ".join(t["name"] for t in timers))
    tick = float(os.environ.get("AIA_TIMERS_TICK", "1"))
    end = os.environ.get("AIA_TIMERS_EXIT_AFTER")
    end = time.monotonic() + float(end) if end else None
    while not stop and (end is None or time.monotonic() < end):
        r.tick()
        time.sleep(tick)
    r.stop()
    # Stopped by a signal: exit 128+N, not 0. The service line is `timers.sh && exec sleep infinity` (0 = "nothing to run,
    # just sleep"), so a clean 0 after a kill would park the service in that sleep and the supervisor would never restart it.
    return 128 + stop[0] if stop else 0


if __name__ == "__main__":
    sys.exit(main())
