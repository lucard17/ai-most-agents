"""aia pi serve <role> — the supervisor of one pi role: owns pi's RPC pipe, feeds it the role's ai-most inbox.

One process per role (systemd user unit `aia-pi@<role>.service`). It spawns `pi --mode rpc --session-id <stable id>` in the
role's directory and loops:

  - `aimost inbox count <role>`; when events wait, `aimost inbox unread <role>` (no ack) is sent as ONE `prompt` while pi
    is idle, as ONE `follow_up` while it works (`get_state` decides); the events are acknowledged (`unread --ack`) only
    after pi accepted the command, never after a failed send. An event that arrived between the read and the ack is
    sent too (as a `follow_up`), kept in memory until pi accepts it.
  - pi's events keep `{state}/adapters/pi/<role>.json` current (pid, session id, status, last event, context use).
  - a provider error (assistant `stopReason: error`, or `auto_retry_end` with `success: false`) is classified like the
    Claude StopFailure hook does and appended to the fallback journal (`fallback.record_failure`).
  - a request file `<role>.ctl` (`aia pi compact <role>`) runs an RPC `compact` when pi is idle.
  - pi dying is restarted with a doubling pause (1 s … 60 s, reset after a minute of life); SIGTERM aborts the run,
    closes pi and exits.
Rules and tests: docs/pi.md.
"""
from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Callable, List, Optional

from . import config, deliver, fallback, hooks, pi, state

C = "pi"
HEADER = "%d new in inbox:"
EVENT = re.compile(r"^· #(\d+) ")
BACKOFF = (1, 2, 4, 8, 16, 32, 60)
STABLE = 60.0           # seconds of life after which the restart pause is forgotten
RPC_TIMEOUT = 60.0
MAX_EVENT = "8000"


def log(msg: str) -> None:
    state.log(C, msg)


class ChildDead(Exception):
    pass


class Child:
    """pi on pipes: `send(dict)`, `records()` (a queue of parsed stdout records), `alive()`, `stop()`."""

    def __init__(self, argv: List[str], cwd: str, env: dict, err_path: str = ""):
        err = subprocess.DEVNULL
        if err_path:      # pi's diagnostics (stderr) — a file next to the state, cut when it grows past a megabyte
            try:
                if os.path.getsize(err_path) > 1024 * 1024:
                    os.unlink(err_path)
            except OSError:
                pass
            err = os.open(err_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            self.proc = subprocess.Popen(argv, cwd=cwd or None, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=err, bufsize=0, start_new_session=True)
        finally:
            if isinstance(err, int):
                os.close(err)
        self.q: "queue.Queue" = queue.Queue()
        self.pid = self.proc.pid
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        buf = b""
        out = self.proc.stdout
        while True:
            chunk = out.read1(65536) if hasattr(out, "read1") else out.read(65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    rec = json.loads(line.rstrip(b"\r").decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    self.q.put(rec)
        self.q.put(None)

    def send(self, cmd: dict) -> None:
        try:
            self.proc.stdin.write((json.dumps(cmd, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise ChildDead("pi's stdin is closed")

    def alive(self) -> bool:
        return self.proc.poll() is None

    def stop(self, wait: float = 5.0) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(wait)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass


class Inbox:
    """The role's ai-most inbox through the `aimost` CLI. `count()` is None when the bridge does not answer."""

    def __init__(self, role: str):
        self.role = role
        self.env = dict(os.environ, AIMOST_EVENT_MAX=MAX_EVENT)

    def _run(self, *args: str) -> Optional[str]:
        bridge = deliver.aimost()
        if not bridge:
            return None
        try:
            r = subprocess.run([bridge, "inbox", *args, self.role], stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=30, env=self.env)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout if r.returncode == 0 else None

    def count(self) -> Optional[int]:
        out = self._run("count")
        try:
            return int((out or "").strip())
        except ValueError:
            return None

    def read(self, ack: bool = False) -> Optional[List[str]]:
        """The unread events as text blocks, one per event (an event's text may run over lines)."""
        out = self._run("unread", *(["--ack"] if ack else []))
        if out is None:
            return None
        blocks: List[str] = []
        for line in out.splitlines():
            if EVENT.match(line) or not blocks:
                blocks.append(line)
            else:
                blocks[-1] += "\n" + line
        return blocks


def number(block: str) -> int:
    m = EVENT.match(block)
    return int(m.group(1)) if m else 0


class Supervisor:
    def __init__(self, cfg: dict, role: str, spawn: Optional[Callable] = None, inbox: Optional[Inbox] = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep):
        self.cfg, self.role, self.clock, self.sleep = cfg, role, clock, sleep
        self.entry = pi.role(cfg, role) or {}
        self.inbox = inbox or Inbox(role)
        self.spawn = spawn or self._spawn
        self.child = None
        self.stop = False
        self.status = "starting"
        self.last_event: dict = {}
        self.context: dict = {}
        self.model = ""
        self.session_file = ""
        self.restarts = 0
        self.started = self.clock()
        self.child_started = 0.0
        self.pause = 0
        self.next_poll = 0.0
        self.late: List[str] = []       # events read and acknowledged but not yet accepted by pi
        self.pending: dict = {}         # RPC id -> response record
        self.n = 0
        self.errors = 0
        self._refresh_stats = False

    # --- child ---------------------------------------------------------------------------------------------------
    def _spawn(self) -> Child:
        cwd = os.path.expanduser(self.entry.get("cwd") or "") or self.cfg.get("_root") or os.getcwd()
        os.makedirs(cwd, exist_ok=True)
        pi.write_models(self.cfg)
        env = pi.child_env(self.cfg, self.entry.get("provider") or "", self.role)
        return Child(pi.launch_argv(self.cfg, self.role, self.entry), cwd, env,
                     os.path.join(state.state_dir("adapters", "pi"), self.role + ".err"))

    def _publish(self) -> None:
        try:
            pi.write_state(self.role, {
                "role": self.role, "pid": os.getpid(), "child_pid": getattr(self.child, "pid", None),
                "session_id": pi.session_id(self.role), "session_file": self.session_file, "status": self.status,
                "last_event": self.last_event, "context": self.context, "model": self.model,
                "provider": self.entry.get("provider") or "", "restarts": self.restarts, "started_at": int(self.started),
                "updated": int(self.clock()), "errors": self.errors})
        except OSError as e:
            log("%s: state file not written: %s" % (self.role, e))

    def _set(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self._publish()

    # --- records -------------------------------------------------------------------------------------------------
    def handle(self, rec: dict) -> None:
        t = rec.get("type")
        if t == "response":
            if rec.get("id") is not None:
                self.pending[rec["id"]] = rec
            return
        self.last_event = {"type": t, "at": int(self.clock())}
        if t == "agent_start":
            self._set("busy")
        elif t == "agent_settled":
            self._set("idle")
            self._refresh_stats = True
        elif t == "compaction_start":
            self._set("compacting")
        elif t == "compaction_end":
            self._set("idle" if self.status == "compacting" else self.status)
        elif t == "message_end":
            m = rec.get("message") if isinstance(rec.get("message"), dict) else {}
            if m.get("role") == "assistant" and m.get("stopReason") == "error":
                self._failure(str(m.get("errorMessage") or "error"))
        elif t == "auto_retry_end" and rec.get("success") is False:
            self._failure(str(rec.get("finalError") or rec.get("errorMessage") or "retries exhausted"))

    def _failure(self, text: str) -> None:
        self.errors += 1
        cls = hooks.classify_failure("", text)
        log("%s: provider error (%s): %s" % (self.role, cls or "not a provider class", " ".join(text.split())[:160]))
        if cls:
            try:
                fallback.record_failure(self.role, "pi-" + (self.entry.get("provider") or "pi"), cls, self.clock())
            except OSError as e:
                log("%s: fallback journal not written: %s" % (self.role, e))
        self._publish()

    def pump(self, wait: float = 0.0) -> None:
        """Handle every record that is ready (waiting at most `wait` s for the first); a closed pipe is ChildDead."""
        block = wait
        while True:
            try:
                rec = self.child.q.get(timeout=block) if block else self.child.q.get_nowait()
            except queue.Empty:
                return
            block = 0.0
            if rec is None:
                raise ChildDead("pi closed its output")
            self.handle(rec)

    def call(self, cmd: dict, timeout: float = RPC_TIMEOUT) -> dict:
        """One RPC command and its response (events keep being handled meanwhile)."""
        self.n += 1
        cid = "aia-%d" % self.n
        self.child.send(dict(cmd, id=cid))
        end = time.monotonic() + timeout
        while cid not in self.pending:
            if time.monotonic() >= end:
                raise ChildDead("no response to %s in %d s" % (cmd.get("type"), timeout))
            self.pump(0.2)
            if cid not in self.pending and not self.child.alive() and self.child.q.empty():
                raise ChildDead("pi exited")
        return self.pending.pop(cid)

    def refresh(self) -> None:
        """get_state + get_session_stats into the state file."""
        r = self.call({"type": "get_state"})
        d = r.get("data") if isinstance(r.get("data"), dict) else {}
        m = d.get("model") if isinstance(d.get("model"), dict) else {}
        self.model = str(m.get("id") or self.model)
        self.session_file = str(d.get("sessionFile") or self.session_file)
        s = self.call({"type": "get_session_stats"})
        sd = s.get("data") if isinstance(s.get("data"), dict) else {}
        cu = sd.get("contextUsage")
        if isinstance(cu, dict):
            self.context = {k: cu.get(k) for k in ("tokens", "contextWindow", "percent")}
            self.context["window"] = self.context.pop("contextWindow")
        if d and not d.get("isStreaming") and not d.get("isCompacting"):
            self._set("idle")
        self._publish()

    def is_idle(self) -> bool:
        d = self.call({"type": "get_state"}).get("data") or {}
        return not d.get("isStreaming") and not d.get("isCompacting")

    # --- inbox ---------------------------------------------------------------------------------------------------
    def deliver(self) -> None:
        """Send what waits: ONE prompt (idle) or ONE follow_up (busy); acknowledge only after pi accepted it."""
        if self.late:
            self._send(self.late, ack=False)
            return
        n = self.inbox.count()
        if not n:
            return
        blocks = self.inbox.read(ack=False)
        if not blocks:
            return
        self._send(blocks, ack=True)

    def _send(self, blocks: List[str], ack: bool) -> None:
        text = "\n".join([HEADER % len(blocks)] + blocks)
        kind = "prompt" if self.is_idle() else "follow_up"
        r = self.call({"type": kind, "message": text})
        if not r.get("success"):
            log("%s: pi refused the %s (%s) — the events stay unread" % (self.role, kind, r.get("error")))
            return
        sent = max([number(b) for b in blocks] or [0])
        self.late = []
        if ack:
            got = self.inbox.read(ack=True)
            if got is None:
                log("%s: acknowledging failed after pi accepted — the events may be sent again" % self.role)
            else:
                self.late = [b for b in got if number(b) > sent]
        if kind == "prompt" and (r.get("data") or {}).get("disposition") != "handled":
            self._set("busy")
        log("%s: %d event(s) sent as %s%s" % (self.role, len(blocks), kind, ", +%d late" % len(self.late) if self.late else ""))

    def control(self) -> None:
        """`aia pi compact <role>`: a request file; runs the RPC compact when pi is idle."""
        p = pi.ctl_path(self.role)
        try:
            with open(p, encoding="utf-8") as f:
                req = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(req, dict) or req.get("cmd") != "compact":
            self._drop(p)
            return
        if not self.is_idle():
            return
        self._drop(p)
        self._set("compacting")
        cmd = {"type": "compact"}
        if req.get("focus"):
            cmd["customInstructions"] = str(req["focus"])
        r = self.call(cmd, timeout=600)
        self._set("idle")
        res = {"ok": bool(r.get("success")), "at": int(self.clock()), "data": r.get("data") if r.get("success") else None,
               "error": r.get("error")}
        try:
            with open(p + ".done", "w", encoding="utf-8") as f:
                json.dump(res, f)
        except OSError:
            pass
        log("%s: compact %s" % (self.role, "ok" if res["ok"] else "failed: %s" % r.get("error")))
        self.refresh()

    @staticmethod
    def _drop(p: str) -> None:
        try:
            os.unlink(p)
        except OSError:
            pass

    # --- the loop ------------------------------------------------------------------------------------------------
    def start_child(self) -> None:
        self.child = self.spawn()
        self.child_started = self.clock()
        self.status = "starting"
        self._publish()
        self.refresh()
        log("%s: pi started (pid %s, session %s, model %s)" % (self.role, getattr(self.child, "pid", "?"),
                                                              pi.session_id(self.role), self.model or "?"))

    def step(self) -> None:
        """One turn of the loop: records, control request, inbox. Raises ChildDead when pi is gone."""
        self.pump()
        if not self.child.alive() and self.child.q.empty():
            raise ChildDead("pi exited")
        if self._refresh_stats:
            self._refresh_stats = False
            self.refresh()
        self.control()
        if self.clock() >= self.next_poll:
            self.next_poll = self.clock() + pi.poll_seconds(self.cfg)
            self.deliver()

    def on_dead(self, why: str) -> None:
        up = self.clock() - self.child_started if self.child_started else 0.0
        self.pause = 0 if up >= STABLE else min(self.pause + 1, len(BACKOFF))
        wait = BACKOFF[max(0, self.pause - 1)] if self.pause else BACKOFF[0]
        self.restarts += 1
        self.status = "restarting"
        self.pending.clear()
        self._publish()
        log("%s: pi is gone (%s) — restart in %d s (restart %d)" % (self.role, why, wait, self.restarts))
        if self.child is not None:
            self.child.stop(1.0)
        self.child = None
        self.sleep(wait)

    def run(self, ticks: Optional[int] = None) -> int:
        self._install_signals()
        n = 0
        while not self.stop and (ticks is None or n < ticks):
            n += 1
            try:
                if self.child is None:
                    self.start_child()
                self.step()
                self.sleep(0.2)
            except ChildDead as e:
                if self.stop:
                    break
                self.on_dead(str(e))
            except OSError as e:
                if self.stop:
                    break
                self.on_dead("os error: %s" % e)
        self.shutdown()
        return 0

    def _install_signals(self) -> None:
        def term(_s, _f):
            self.stop = True
        try:
            signal.signal(signal.SIGTERM, term)
            signal.signal(signal.SIGINT, term)
        except ValueError:      # not the main thread (tests)
            pass

    def shutdown(self) -> None:
        if self.child is not None:
            try:
                self.call({"type": "abort"}, timeout=10)
            except (ChildDead, OSError):
                pass
            self.child.stop()
        self.status = "stopped"
        self._publish()
        log("%s: supervisor stopped" % self.role)


def serve(cfg: dict, role: str) -> int:
    if not pi.role(cfg, role):
        print("aia pi serve: %r is not a pi role (no wake-list entry with adapter = \"pi\" in %s)" % (role, pi.wake_list_path(cfg)),
              file=sys.stderr)
        return 2
    if not os.path.isfile(pi.command(cfg)) and not os.environ.get("AIA_PI_BIN"):
        print("aia pi serve: pi is not installed at %s (docs/pi.md, Install)" % pi.command(cfg), file=sys.stderr)
        return 2
    return Supervisor(cfg, role).run()


def request_compact(cfg: dict, role: str, focus: str = "", timeout: float = 900.0) -> tuple:
    """(ok, text): ask the role's supervisor to run RPC `compact` when pi is idle and wait for its answer."""
    if not pi.serving(role):
        return False, "pi: no supervisor running for %s" % role
    ctl = pi.ctl_path(role)
    for p in (ctl + ".done",):
        try:
            os.unlink(p)
        except OSError:
            pass
    with open(ctl, "w", encoding="utf-8") as f:
        json.dump({"cmd": "compact", "focus": focus or "", "at": int(time.time())}, f)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            with open(ctl + ".done", encoding="utf-8") as f:
                res = json.load(f)
            os.unlink(ctl + ".done")
            if res.get("ok"):
                d = res.get("data") or {}
                return True, "compacted: %s -> ~%s tokens" % (d.get("tokensBefore", "?"), d.get("estimatedTokensAfter", "?"))
            return False, "compact failed: %s" % res.get("error")
        except (OSError, ValueError):
            time.sleep(0.5)
    return False, "compact: no answer from the supervisor in %d s" % timeout
