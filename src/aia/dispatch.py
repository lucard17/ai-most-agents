"""aia dispatch — the session dispatcher's one scheduled pass; the same pass is `aia agent reconcile`.

  aia dispatch once [--dry-run] [--json]   one pass: limits sample, idle compaction, nightly sleep, desired state

The pass runs the same jobs the separate timers did, with the same rules and thresholds:
  limits  `aia limits --refresh`  — poll the subscriptions, append the history, notify thresholds/resets;
  idle    `aia idle once`         — compact idle sessions (cache window / token threshold);
  sleep   `aia sleep once`        — inside `sleep.window`, nudge the roles with a persistent home to /sleep;
  ask     `aia ask once`            — only with `ask_answer.dispatch`: type answers given in chat into open dialogs.
  fallback a session whose provider fails or fills up moves along its chain, and back (`fallback.once`, docs/fallback.md);
  desired the agents' manifests     — `agent.reconcile_pass`: raise an agent whose manifest says `running` (docs/agent.md);
  ready   `readiness.pass_once`     — every Claude role of the wake list: launcher/provider/key/model/window (docs/agent.md);
  tasks   `tasks.pass_once`         — a switched-on session's open obligations digest when its facts changed (docs/tasks.md);
One user timer, `contrib/systemd/aia-dispatch.timer` (every 5 minutes), runs `aia dispatch once`. A failing step is
logged and never hides the others. Every pass writes one summary line to `dispatch.log`; the steps keep their own
detailed logs (`limits.log`, `idle.log`, `sleep.log`). `--dry-run` passes dry to idle and sleep and skips the limits
poll (nothing written, nothing delivered).
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import time
from typing import Optional

from . import config, idle, limits, locks, sleep, state

C = "dispatch"
STEPS = ("limits", "idle", "sleep", "ask", "fallback", "desired", "ready", "tasks")


def _log(msg: str) -> None:
    state.log(C, msg)


def once(cfg: Optional[dict] = None, dry: bool = False, now: Optional[float] = None, capture: bool = False) -> dict:
    """One pass of the dispatcher. Returns {"at", "dry", "steps": {limits|idle|sleep: {"count", "error"?,
    "skipped"?, "output"?}}, "duration_ms"}. With `capture` what a step prints goes
    into its `output` (list of lines) instead of stdout. Never raises: a step's exception is its `error`, the other steps still run."""
    cfg = config.load() if cfg is None else cfg
    t0 = time.time()
    out = {"at": int(state.now() if now is None else now), "dry": bool(dry), "steps": {}}

    def step(name, fn):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf) if capture else contextlib.nullcontext():
                out["steps"][name] = fn()
        except Exception as e:  # one step's surprise never hides the other two
            msg = "%s: %s" % (type(e).__name__, e)
            out["steps"][name] = {"count": 0, "error": msg}
            _log("%s: error %s" % (name, msg))
        if capture and buf.getvalue().strip():
            out["steps"][name]["output"] = buf.getvalue().splitlines()

    def _limits():
        if dry:
            return {"count": 0, "skipped": "dry-run"}
        rows = limits.collect(cfg, refresh=True, now=now)
        return {"count": len(rows)}

    def _idle():
        return {"count": idle._pass(cfg, dry, None)}

    def _sleep():
        n = sleep._pass(cfg, dry)
        if n < 0:
            return {"count": 0, "error": "bad sleep.window"}
        return {"count": n}

    def _ask():
        conf = cfg.get("ask_answer") or {}
        if not (conf.get("enabled", True) and conf.get("dispatch")):
            return {"count": 0, "skipped": "off"}
        from . import ask_answer
        verdicts = ask_answer.once(cfg, dry, now)
        for q, verdict in verdicts:
            print("ask %s %s" % (q, verdict))
        return {"count": sum(v == ("would type" if dry else "typed") for _, v in verdicts)}

    step("limits", _limits)
    step("idle", _idle)
    def _desired():
        from . import agent
        return agent.reconcile_pass(cfg, dry, now)

    def _fallback():
        from . import fallback
        return fallback.once(cfg, dry, now)

    def _ready():
        from . import readiness
        return readiness.pass_once(cfg, dry)

    def _tasks():
        from . import tasks
        return tasks.pass_once(cfg, dry, now)

    step("sleep", _sleep)
    step("ask", _ask)
    step("fallback", _fallback)
    step("desired", _desired)
    step("ready", _ready)
    step("tasks", _tasks)
    out["duration_ms"] = int((time.time() - t0) * 1000)
    _log("pass%s: %s (%.1fs)" % (" dry" if dry else "", ", ".join(summary_line(out["steps"], name) for name in STEPS),
                                 (time.time() - t0)))
    return out


def summary_line(steps: dict, name: str) -> str:
    """One step's part of the pass line: `idle 2`, `limits error (…: …)`, `limits skipped (dry-run)`."""
    s = steps.get(name) or {}
    if s.get("error"):
        return "%s error (%s)" % (name, s["error"])
    if s.get("skipped"):
        return "%s skipped (%s)" % (name, s["skipped"])
    return "%s %d" % (name, int(s.get("count") or 0))


USAGE = "aia dispatch once [--dry-run] [--json]"


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd in ("-h", "--help", "help") and not rest:
        print(__doc__.strip())
        return 0
    if cmd != "once":
        print(__doc__.strip(), file=sys.stderr)
        return 2
    dry = as_json = False
    for a in rest:
        if a == "--dry-run":
            dry = True
        elif a == "--json":
            as_json = True
        else:
            print(USAGE, file=sys.stderr)
            return 2
    try:
        with locks.held("dispatch", 0, "aia dispatch once"):
            res = once(dry=dry, capture=as_json)
    except locks.Busy as e:
        _log("pass skipped: another pass is running (%s)" % e)
        if as_json:
            print(json.dumps({"skipped": True, "reason": "another pass is running", "holder": e.holder}))
        else:
            print("another pass is running (%s)" % e)
        return 0
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        for name in STEPS:
            print("%s: %s" % (name, summary_line(res["steps"], name).split(" ", 1)[1]))
    return 1 if any((res["steps"].get(n) or {}).get("error") for n in STEPS) else 0
